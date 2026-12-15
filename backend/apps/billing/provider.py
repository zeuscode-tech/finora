"""Payment provider boundary. No network provider is enabled by default.

The local provider creates deterministic synthetic evidence. It never charges a card
or touches the organization's financial ledger.
"""

import hashlib
import hmac
import json
import os
import time
from dataclasses import dataclass


class ProviderError(Exception):
    """A provider request cannot be safely completed."""


@dataclass(frozen=True)
class ProviderEvidence:
    event_id: str
    intent_id: str
    outcome: str
    occurred_at: int
    period_start: int
    period_end: int
    environment: str = "local_test"


def canonical_payload(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode()


class LocalTestProvider:
    """Repeatable provider with an explicit operator-controlled outcome."""

    outcomes = frozenset({"paid", "failed", "canceled"})

    def __init__(self, secret):
        if not isinstance(secret, (bytes, str)) or not secret:
            raise ProviderError("Local provider secret is required")
        self.secret = secret.encode() if isinstance(secret, str) else secret

    def event(self, *, intent_id, outcome, occurred_at, period_start=None, period_end=None):
        if outcome not in self.outcomes or not intent_id:
            raise ProviderError("Invalid synthetic provider event")
        start = int(period_start if period_start is not None else occurred_at)
        end = int(period_end if period_end is not None else start + 30 * 86400)
        if end <= start or end - start > 32 * 86400:
            raise ProviderError("Invalid covered period")
        identity = hmac.new(self.secret, canonical_payload([intent_id, outcome, start, end]), hashlib.sha256).hexdigest()
        return ProviderEvidence(f"local_{identity[:40]}", str(intent_id), outcome, int(occurred_at), start, end)

    def sign(self, payload, timestamp):
        body = canonical_payload(payload)
        return hmac.new(self.secret, str(timestamp).encode() + b"." + body, hashlib.sha256).hexdigest()

    def verify(self, payload, timestamp, signature, *, now=None, tolerance=300):
        try:
            timestamp = int(timestamp)
        except (TypeError, ValueError):
            raise ProviderError("Invalid event timestamp") from None
        current = int(time.time()) if now is None else int(now)
        if abs(current - timestamp) > tolerance:
            raise ProviderError("Stale provider event")
        if not isinstance(signature, str) or not hmac.compare_digest(self.sign(payload, timestamp), signature):
            raise ProviderError("Invalid provider signature")
        return True


class StripeSandboxProvider:
    """Isolated transport boundary; construction alone never makes a request."""

    def __init__(self, *, enabled=False, secret_key=None, endpoint="https://api.stripe.com"):
        if not enabled or os.environ.get("FINORA_STRIPE_SANDBOX_NETWORK") != "enabled":
            raise ProviderError("Stripe Sandbox network is disabled")
        if not secret_key or not secret_key.startswith("sk_test_"):
            raise ProviderError("A test-mode key is required")
        if endpoint != "https://api.stripe.com":
            raise ProviderError("Unapproved provider endpoint")
        self.secret_key = secret_key
        self.endpoint = endpoint

    def checkout(self, *args, **kwargs):
        raise ProviderError("Live Sandbox checkout requires separate authorization")
