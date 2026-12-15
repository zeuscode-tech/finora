"""An owner-reviewed local intent; never a payment or entitlement grant."""

import hashlib
import uuid
from datetime import timedelta

from django.conf import settings
from django.core.signing import BadSignature, Signer
from django.db import transaction
from django.utils import timezone
from rest_framework.exceptions import APIException, NotFound, PermissionDenied, ValidationError
from rest_framework.response import Response
from rest_framework.throttling import UserRateThrottle
from rest_framework.views import APIView

from apps.audit.services import append
from apps.organizations.services import locked_org, membership

from .models import CheckoutIntent, Subscription
from .service import renewal_plan

_QUOTE_LIFETIME = 300
_INTENT_LIFETIME = timedelta(minutes=15)


class Conflict(APIException):
    status_code = 409
    default_code = "billing_conflict"


class StaleQuote(APIException):
    status_code = 412
    default_code = "billing_review_stale"


class _ConfirmationThrottle(UserRateThrottle):
    scope = "billing_checkout_confirm"
    rate = "6/min"


def _response(data, status=200, revision=None):
    response = Response(data, status=status)
    response["Cache-Control"] = "private, no-store"
    if revision is not None:
        response["ETag"] = f'"{revision}"'
    return response


def _owner(request, org_id):
    member = membership(request.user, org_id, owner=True)
    if not request.user.verified_at:
        raise PermissionDenied("Email verification required.")
    if settings.BILLING_MODE != "local_test" or not settings.BILLING_ENFORCEMENT_ENABLED:
        raise NotFound("Synthetic billing is disabled.")
    return member


def _signer():
    return Signer(salt="finora.billing.local-checkout.v1")


def _terms(sub, org_id, user_id, now):
    plan = renewal_plan(sub, now)
    return {
        "organization": str(org_id), "actor": str(user_id),
        "plan_id": str(plan.pk), "plan": plan.code, "plan_version": plan.version,
        "monthly_price_cents": plan.monthly_price_cents, "currency": plan.currency,
        "interval": plan.interval, "limits": plan.limits, "revision": sub.revision,
        "mode": "local_test",
    }


def _subscription(org_id, now):
    sub = Subscription.objects.select_related("plan", "scheduled_plan").filter(organization_id=org_id, source_mode="local_test").first()
    plan = renewal_plan(sub, now) if sub else None
    if (plan is None or not plan.active or not plan.catalog_digest
            or plan.interval != "month" or plan.currency != "USD"
            or plan.monthly_price_cents <= 0):
        raise Conflict("No eligible synthetic plan is pinned to this organization.")
    if sub.paid_through_at and now < sub.paid_through_at:
        raise Conflict("An existing verified period is still covered.")
    if sub.scheduled_cancel:
        raise Conflict("An explicitly scheduled cancellation blocks checkout.")
    return sub


def _intent_data(intent, now):
    status = "expired" if intent.status == "pending" and now >= intent.expires_at else intent.status
    return {
        "id": str(intent.pk), "status": status, "expires_at": intent.expires_at,
        "plan": intent.plan.code, "plan_version": intent.plan.version,
        "quoted_cents": intent.quoted_cents, "currency": intent.currency,
        "mode": "local_test", "simulated": True,
    }


class CheckoutPreview(APIView):
    def post(self, request, org_id):
        _owner(request, org_id)
        if not isinstance(request.data, dict) or request.data:
            raise ValidationError("Do not supply prices or other checkout fields.")
        now = timezone.now()
        sub = _subscription(org_id, now)
        terms = _terms(sub, org_id, request.user.pk, now)
        quote = _signer().sign_object({**terms, "expires": int(now.timestamp()) + _QUOTE_LIFETIME,
                                       "review_id": uuid.uuid4().hex})
        return _response({**{k: v for k, v in terms.items() if k not in {"organization", "actor", "plan_id"}},
                          "review": quote, "expires_in_seconds": _QUOTE_LIFETIME,
                          "notice": "Simulated only; no card collection or charge."}, revision=sub.revision)


class CheckoutConfirm(APIView):
    throttle_classes = [_ConfirmationThrottle]

    def post(self, request, org_id):
        _owner(request, org_id)
        body = request.data
        if not isinstance(body, dict) or set(body) != {"review", "password"}:
            raise ValidationError("Expected review and password only.")
        if not isinstance(body["review"], str) or len(body["review"]) > 8192:
            raise ValidationError("Invalid review.")
        if not isinstance(body["password"], str) or not 1 <= len(body["password"]) <= 1024:
            raise ValidationError("Invalid password input.")
        try:
            key = str(uuid.UUID(request.headers.get("Idempotency-Key", "")))
            review = _signer().unsign_object(body["review"])
        except (ValueError, BadSignature):
            raise ValidationError("Invalid review or idempotency key.") from None
        if review.get("organization") != str(org_id) or review.get("actor") != str(request.user.pk):
            raise NotFound("Review not found.")
        if request.headers.get("If-Match") != f'"{review["revision"]}"':
            raise StaleQuote("Review the current subscription again.")
        if not request.user.check_password(body["password"]):
            raise PermissionDenied("Password verification failed.")
        nonce = hashlib.sha256(body["review"].encode()).hexdigest()
        with transaction.atomic():
            org = locked_org(org_id)
            _owner(request, org_id)
            now = timezone.now()
            intents = CheckoutIntent.objects.filter(organization=org)
            existing = intents.filter(idempotency_key=key).select_related("plan").first()
            if existing:
                if existing.actor_id != request.user.pk or existing.nonce != nonce:
                    raise Conflict("This request key has already been used.")
                return _response(_intent_data(existing, now))
            if int(now.timestamp()) >= review["expires"]:
                raise StaleQuote("Review expired; request a new preview.")
            sub = _subscription(org_id, now)
            if any(review.get(k) != v for k, v in _terms(sub, org_id, request.user.pk, now).items()):
                raise StaleQuote("Subscription or price changed; review again.")
            if intents.filter(nonce=nonce).exists():
                raise Conflict("This review has already been used.")
            if intents.filter(status="pending", expires_at__gt=now).exists():
                raise Conflict("This organization already has an open synthetic checkout.")
            # Keep expired rows unchanged: signed evidence may already be durably queued.
            plan = renewal_plan(sub, now)
            intent = CheckoutIntent.objects.create(
                organization=org, actor=request.user, plan=plan,
                nonce=nonce, idempotency_key=key,
                quoted_cents=plan.monthly_price_cents, currency=plan.currency,
                expires_at=now + _INTENT_LIFETIME,
            )
            append(organization=org, actor=request.user, action="billing.local_checkout_prepared",
                   subject_type="checkout_intent", subject_id=intent.pk,
                   request_id=getattr(request, "request_id", key),
                   after={"mode": "local_test", "plan_version": plan.version, "state": "pending"})
        return _response(_intent_data(intent, now), status=201)


class CheckoutStatus(APIView):
    def get(self, request, org_id, intent_id):
        _owner(request, org_id)
        obj = CheckoutIntent.objects.select_related("plan").filter(
            organization_id=org_id, actor=request.user, pk=intent_id,
        ).first()
        if obj is None:
            raise NotFound("Checkout not found.")
        return _response(_intent_data(obj, timezone.now()))
