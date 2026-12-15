"""Transactional queue for authenticated synthetic provider evidence."""
import hashlib
import hmac
import json
import re
import uuid
from datetime import timedelta

from django.conf import settings
from django.db import OperationalError, transaction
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


def process_one(*, secret, now=None):
    """Lock is held through application; death releases lock and rolls back all changes."""
    now = now or timezone.now()
    try:
        with transaction.atomic():
            job = BillingDelivery.objects.select_for_update(skip_locked=True).filter(
                status="pending", available_at__lte=now,
            ).order_by("available_at", "id").first()
            if job is None:
                return False
            job.attempts += 1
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
                job.status = "dead_letter" if job.attempts >= 6 else "pending"
                job.available_at = now + timedelta(seconds=30 * 2 ** (job.attempts - 1))
            else:
                job.status = "processed"
            job.save(update_fields=("status", "attempts", "available_at"))
            return True
    except OperationalError:
        # Outer transaction died; database rollback keeps the original delivery eligible.
        raise
