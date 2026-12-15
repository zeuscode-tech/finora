"""Bind review to one exact scope and cutoff; not a bearer authorization grant."""
from datetime import datetime
from hashlib import sha256
import json
import re

from django.core import signing
from rest_framework.exceptions import ValidationError

from apps.accounts.services import Stale

SALT = "finora.reporting.review.v1"
MAX_AGE = 86400
DIGEST = re.compile("[0-9a-f]{64}")


def _scope(user, org_id, report_type, query):
    encoded = json.dumps(query, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
    return {"actor": str(user.pk), "org": str(org_id), "type": report_type, "query": sha256(encoded).hexdigest()}


def issue(user, org_id, report_type, query, result):
    return signing.dumps({
        **_scope(user, org_id, report_type, query),
        "anchor": result["scope"]["known_at"],
        "revision": result["scope"]["data_revision"],
        "fingerprint": result["fingerprint"],
    }, salt=SALT)


def review(user, org_id, report_type, query, token, expected_revision, expected_fingerprint):
    if (
        not isinstance(token, str) or not 1 <= len(token) <= 2048
        or type(expected_revision) is not int or expected_revision < 0
        or not isinstance(expected_fingerprint, str) or not DIGEST.fullmatch(expected_fingerprint)
    ):
        raise ValidationError("Invalid report review reference.")
    try:
        payload = signing.loads(token, salt=SALT, max_age=MAX_AGE)
        anchor = datetime.fromisoformat(payload["anchor"])
        if anchor.utcoffset() is None:
            raise ValueError
    except signing.SignatureExpired:
        raise Stale("Refresh and review the current report before capture.") from None
    except (signing.BadSignature, KeyError, ValueError, TypeError):
        raise ValidationError("Invalid report review reference.") from None
    if any(payload.get(k) != v for k, v in _scope(user, org_id, report_type, query).items()):
        raise ValidationError("Invalid report review reference.")
    if payload["revision"] != expected_revision or payload["fingerprint"] != expected_fingerprint:
        raise Stale("Refresh and review the current report before capture.")
    return anchor
