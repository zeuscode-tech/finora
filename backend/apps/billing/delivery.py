"""Transactional queue for authenticated synthetic provider evidence."""
import hashlib
import hmac
import json
import re
import uuid
from datetime import timedelta

from django.conf import settings
from django.db import OperationalError, connection, transaction
from django.db.models import Q
from django.utils import timezone

from .models import BillingDelivery, CheckoutIntent
from .provider import LocalTestProvider, ProviderError, canonical_payload
from .webhook import MAX_EVENT_BYTES, accept_local_event


def local_secret():
    if settings.BILLING_MODE != "local_test":
        return None
    return getattr(settings, "BILLING_LOCAL_WEBHOOK_SECRET", "") or None


def enqueue(raw, *, timestamp, signature, secret, now=None):
    now = now or timezone.now()
    if not 0 < len(raw) <= MAX_EVENT_BYTES or not re.fullmatch(r"[0-9]{1,12}", timestamp or ""):
        raise ProviderError("Invalid delivery")
    if abs(int(now.timestamp()) - int(timestamp)) > 300 or not re.fullmatch(r"[a-f0-9]{64}", signature or ""):
        raise ProviderError("Invalid delivery")
    provider = LocalTestProvider(secret)
    expected = hmac.new(provider.secret, timestamp.encode() + b"." + raw, hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected, signature):
        raise ProviderError("Invalid delivery")

    def unique_fields(pairs):
        out = dict(pairs)
        if len(out) != len(pairs):
            raise ValueError()
        return out

    try:
        data = json.loads(raw, object_pairs_hook=unique_fields)
        fields = {"event_id", "intent_id", "outcome", "occurred_at", "period_start", "period_end"}
        if not isinstance(data, dict) or set(data) != fields:
            raise ValueError()
        if not isinstance(data["intent_id"], str) or str(uuid.UUID(data["intent_id"])) != data["intent_id"]:
            raise ValueError()
        if not isinstance(data["outcome"], str) or data["outcome"] not in provider.outcomes:
            raise ValueError()
        for key in ("occurred_at", "period_start", "period_end"):
            if type(data[key]) is not int or not 0 <= data[key] <= 4_102_444_800:
                raise ValueError()
        evidence = provider.event(**{k: v for k, v in data.items() if k != "event_id"})
        if evidence.event_id != data["event_id"]:
            raise ValueError()
    except (ValueError, TypeError, UnicodeError, RecursionError):
        raise ProviderError("Invalid delivery") from None
    if not CheckoutIntent.objects.filter(pk=evidence.intent_id).exists():
        raise ProviderError("Invalid delivery")
    digest = hashlib.sha256(canonical_payload(data)).hexdigest()
    delivery, _ = BillingDelivery.objects.get_or_create(
        event_id=evidence.event_id,
        defaults={"digest": digest, "payload": data, "available_at": now},
    )
    if not hmac.compare_digest(delivery.digest, digest):
        raise ProviderError("Conflicting delivery")
    return delivery


LEASE_DURATION = timedelta(seconds=30)
MAX_ATTEMPTS = 6


def claim_one(*, now):
    """Commit a fenced claim before entering the application transaction."""
    with transaction.atomic():
        job = BillingDelivery.objects.select_for_update(skip_locked=True).filter(
            Q(status="pending", available_at__lte=now)
            | Q(status="leased", lease_until__lte=now)
        ).order_by("available_at", "id").first()
        if job is None:
            return None, None
        if job.attempts >= MAX_ATTEMPTS:
            job.status = "dead_letter"
            job.lease_token = job.lease_until = None
        else:
            job.status = "leased"
            job.lease_token = uuid.uuid4()
            job.lease_until = now + LEASE_DURATION
            job.attempts += 1
        job.save(update_fields=("status", "lease_token", "lease_until", "attempts"))
        return job.pk, job.lease_token


class ExpiredDeliveryLease(Exception):
    """A stale worker cannot finalize a projection after its deadline."""


def apply_claim(job_id, token, *, secret, now=None, _clock=None):
    clock = _clock or timezone.now
    now = now or clock()
    try:
        with transaction.atomic():
            if connection.vendor == "postgresql":
                with connection.cursor() as cursor:
                    cursor.execute("SET LOCAL statement_timeout TO '10s'")
                    cursor.execute("SET LOCAL idle_in_transaction_session_timeout TO '20s'")
            job = BillingDelivery.objects.select_for_update().filter(
                pk=job_id, status="leased", lease_token=token, lease_until__gt=now,
            ).first()
            if job is None:
                return False
            try:
                with transaction.atomic():
                    stamp = int(now.timestamp())
                    signature = LocalTestProvider(secret).sign(job.payload, stamp)
                    accept_local_event(
                        canonical_payload(job.payload), timestamp=stamp,
                        signature=signature, secret=secret, now=stamp,
                    )
            except ProviderError:
                job.status = "rejected"
            except OperationalError:
                job.status = "dead_letter" if job.attempts >= MAX_ATTEMPTS else "pending"
                # Stable per-delivery jitter avoids synchronized retries and is reproducible.
                jitter = (job.pk % 5) * .1
                job.available_at = now + timedelta(seconds=30 * 2 ** (job.attempts - 1) + jitter)
            else:
                job.status = "processed"
            if clock() >= job.lease_until:
                raise ExpiredDeliveryLease
            job.lease_token = job.lease_until = None
            job.save(update_fields=("status", "available_at", "lease_token", "lease_until"))
            return True
    except ExpiredDeliveryLease:
        return False


def process_one(*, secret, now=None):
    clock = timezone.now if now is None else lambda: now
    now = clock()
    job_id, token = claim_one(now=now)
    if job_id is None:
        return False
    # Dead-lettering an expired final claim is itself queue progress.
    if token is not None:
        apply_claim(job_id, token, secret=secret, now=now, _clock=clock)
    return True
