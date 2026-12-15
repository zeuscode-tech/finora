"""Bounded, signed synthetic event ingestion with durable replay protection."""

import hashlib
import json
from datetime import datetime, timezone as dt_timezone
from datetime import timedelta

from django.db import transaction
from django.utils import timezone

from apps.organizations.models import Organization, OrganizationMembership

from .models import BillingProviderEvent, CheckoutIntent, Subscription, SubscriptionEvent, BillingInvoice
from .provider import LocalTestProvider, ProviderError, canonical_payload
from .service import renewal_plan


MAX_EVENT_BYTES = 16 * 1024


def accept_local_event(raw_body, *, timestamp, signature, secret, now=None):
    """Apply bounded synthetic evidence under one serialized tenant transaction."""
    if len(raw_body) > MAX_EVENT_BYTES:
        raise ProviderError("Provider event exceeds limit")
    try:
        payload = json.loads(raw_body)
    except (ValueError, UnicodeDecodeError):
        raise ProviderError("Invalid provider event") from None
    if not isinstance(payload, dict) or set(payload) != {"event_id", "intent_id", "outcome", "occurred_at", "period_start", "period_end"}:
        raise ProviderError("Invalid provider event fields")
    provider = LocalTestProvider(secret)
    provider.verify(payload, timestamp, signature, now=now)
    evidence = provider.event(intent_id=payload["intent_id"], outcome=payload["outcome"], occurred_at=payload["occurred_at"], period_start=payload["period_start"], period_end=payload["period_end"])
    if payload["event_id"] != evidence.event_id:
        raise ProviderError("Provider event identity mismatch")
    digest = hashlib.sha256(canonical_payload(payload)).hexdigest()
    with transaction.atomic():
        try:
            org_id = CheckoutIntent.objects.values_list("organization_id", flat=True).get(pk=evidence.intent_id)
            Organization.objects.select_for_update().get(pk=org_id)
            intent = CheckoutIntent.objects.select_for_update(of=("self",)).get(pk=evidence.intent_id, organization_id=org_id)
        except (CheckoutIntent.DoesNotExist, Organization.DoesNotExist, ValueError):
            raise ProviderError("Unknown provider intent") from None
        existing = BillingProviderEvent.objects.select_for_update().filter(
            provider="local_test", environment="local_test", merchant_namespace="local",
            event_id=evidence.event_id,
        ).first()
        if existing:
            if existing.payload_digest != digest or existing.organization_id != intent.organization_id:
                raise ProviderError("Conflicting provider event replay")
            return existing, False
        current = timezone.now() if now is None else datetime.fromtimestamp(now, tz=dt_timezone.utc)
        if not int(intent.created_at.timestamp()) <= evidence.occurred_at < intent.expires_at.timestamp():
            raise ProviderError("Event outside checkout intent lifetime")
        if evidence.occurred_at > int(current.timestamp()):
            raise ProviderError("Future event evidence")
        start = datetime.fromtimestamp(evidence.period_start, tz=dt_timezone.utc)
        end = datetime.fromtimestamp(evidence.period_end, tz=dt_timezone.utc)
        sub = Subscription.objects.select_for_update().filter(organization=intent.organization).first()
        if (sub is None or sub.source_mode != "local_test"
                or (intent.status == "pending" and intent.plan_id != renewal_plan(sub, start).pk)):
            raise ProviderError("Subscription or quoted plan mismatch")
        if intent.currency != intent.plan.currency or intent.quoted_cents != intent.plan.monthly_price_cents:
            raise ProviderError("Quoted plan mismatch")
        if evidence.outcome == "paid" and intent.status == "pending" and (sub.scheduled_cancel or start > current or end <= current
                or (sub.paid_through_at and start < sub.paid_through_at)):
            raise ProviderError("Expired or stale coverage")
        unresolved = ""
        terminal = intent.status != "pending"
        coverage = sub.paid_through_at
        older_failure = evidence.outcome == "failed" and coverage and start < coverage
        if terminal:
            unresolved = "intent_already_terminal"
        elif evidence.outcome == "paid" and not OrganizationMembership.objects.filter(
            organization=intent.organization, user_id=intent.actor_id, role="owner", state="active",
            user__verified_at__isnull=False,
        ).exists():
            unresolved = "checkout_owner_not_current"
        elif evidence.outcome == "failed" and (not coverage or start > coverage):
            unresolved = "no_verified_renewal_boundary"
        elif evidence.outcome == "canceled":
            unresolved = "checkout_cancellation_not_contract_cancellation"
        event = BillingProviderEvent.objects.create(
            provider="local_test", environment="local_test", merchant_namespace="local",
            event_id=evidence.event_id, payload_digest=digest,
            event_type=evidence.outcome, organization=intent.organization,
            occurred_at=datetime.fromtimestamp(evidence.occurred_at, tz=dt_timezone.utc),
            status="unresolved" if unresolved else "stale" if older_failure else "processed",
            safe_reason=unresolved or ("older_than_verified_coverage" if older_failure else ""),
            external_customer_id="", external_subscription_id="",
        )
        if terminal or older_failure or unresolved:
            if not terminal:
                if older_failure or evidence.outcome != "paid":
                    intent.status = evidence.outcome
                    intent.save(update_fields=["status"])
            return event, True
        before = hashlib.sha256(canonical_payload([sub.revision, sub.status, str(sub.paid_through_at)])).hexdigest()
        if evidence.outcome == "paid":
            if sub.plan_id != intent.plan_id:
                sub.plan_id = intent.plan_id
                sub.scheduled_plan = None
            sub.status = "active"
            sub.provider_state = "verified"
            sub.period_start = start
            sub.period_end = end
            sub.paid_through_at = end
            sub.grace_ends_at = None
            BillingInvoice.objects.create(organization=intent.organization, subscription=sub,
                provider="local_test", external_invoice_id=evidence.event_id,
                currency=intent.currency, subtotal_cents=intent.quoted_cents,
                tax_cents=None, total_cents=intent.quoted_cents,
                paid_cents=intent.quoted_cents, status="simulated_paid",
                period_start=start, period_end=end)
        elif evidence.outcome == "failed" and sub.paid_through_at:
            sub.provider_state = "renewal_failed"
            sub.grace_ends_at = sub.paid_through_at + timedelta(days=7)
        sub.revision += 1
        sub.save(update_fields=["status", "provider_state", "period_start", "period_end",
                                "paid_through_at", "grace_ends_at", "revision", "plan", "scheduled_plan"])
        after = hashlib.sha256(canonical_payload([sub.revision, sub.status, str(sub.paid_through_at)])).hexdigest()
        SubscriptionEvent.objects.create(organization=intent.organization, subscription=sub,
            request_identity=evidence.event_id, revision=sub.revision, before_digest=before,
            after_digest=after, source_evidence=evidence.event_id,
            reason="synthetic_" + evidence.outcome, effective_at=start, actor=None)
        intent.status = evidence.outcome
        intent.save(update_fields=["status"])
        return event, True
