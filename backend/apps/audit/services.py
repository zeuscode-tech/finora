import hashlib
import json
import uuid
from django.db import transaction
from .models import AuditLog


def append(*, organization, actor, action, subject_type, subject_id, request_id, before=None, after=None):
    # Caller must own an atomic transaction and hold the organization row lock.
    if not transaction.get_connection().in_atomic_block:
        raise RuntimeError("Audit must share the business transaction")
    previous = AuditLog.objects.filter(organization=organization).order_by("-occurred_at", "-id").first()
    prev_hash = previous.event_hash if previous else ""
    digest = lambda value: hashlib.sha256(json.dumps(value, sort_keys=True, default=str).encode()).hexdigest() if value is not None else ""
    before_hash, after_hash = digest(before), digest(after)
    event_id = uuid.uuid4()
    payload = "|".join([str(event_id), str(organization.id if organization else "global"), str(actor.id if actor else "system"), action, subject_type, str(subject_id), str(request_id), before_hash, after_hash, prev_hash])
    return AuditLog.objects.create(id=event_id, organization=organization, actor=actor, action=action, subject_type=subject_type, subject_id=subject_id, request_id=request_id, before_hash=before_hash, after_hash=after_hash, prev_hash=prev_hash, event_hash=hashlib.sha256(payload.encode()).hexdigest())
