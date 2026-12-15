"""Payment provider boundary. No network provider is enabled by default.

The local provider creates deterministic synthetic evidence. It never charges a card
or touches the organization's financial ledger.
"""

import hashlib
import hmac
import json
import os
import re
import time
from dataclasses import dataclass
from urllib.parse import urlencode, urlsplit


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


@dataclass(frozen=True)
class SandboxCheckout:
    session_id: str
    url: str


class StripeSandboxProvider:
    """Pinned REST boundary; no default transport or application route.

    Transport must return (HTTP status, bytes), enforce TLS verification and
    the supplied limits before buffering, and refuse redirects/retries.
    """

    API_VERSION = "2025-08-27.basil"
    ENDPOINT = "https://api.stripe.com"
    MAX_BODY = 128 * 1024

    def __init__(self, *, enabled=False, secret_key=None, endpoint=ENDPOINT,
                 transport=None, account_id=None, price_ids=None, return_urls=None):
        if not enabled or os.environ.get("FINORA_STRIPE_SANDBOX_NETWORK") != "enabled":
            raise ProviderError("Stripe Sandbox network is disabled")
        if not isinstance(secret_key, str) or not re.fullmatch(r"(?:sk|rk)_test_[A-Za-z0-9_]{1,255}", secret_key):
            raise ProviderError("A test-mode key is required")
        if endpoint != self.ENDPOINT:
            raise ProviderError("Unapproved provider endpoint")
        self._key = secret_key
        self._transport = transport
        self._account = account_id
        self._prices = dict(price_ids or {})
        self._returns = tuple(return_urls or ())

    @staticmethod
    def _https(url, host=None):
        try:
            p = urlsplit(url)
            return (p.scheme == "https" and bool(p.hostname) and
                    p.username is None and p.password is None and
                    p.port in (None, 443) and not p.fragment and chr(92) not in url and
                    (host is None or p.hostname == host) and
                    not any(ord(c) <= 32 or ord(c) == 127 for c in url))
        except (TypeError, ValueError, AttributeError):
            return False

    def _request(self, method, path, *, body=None, idem=None):
        if not callable(self._transport) or not isinstance(self._account, str) or not re.fullmatch(r"acct_[A-Za-z0-9]{1,120}", self._account):
            raise ProviderError("Sandbox transport or test account is unavailable")
        if os.environ.get("FINORA_STRIPE_SANDBOX_NETWORK") != "enabled":
            raise ProviderError("Stripe Sandbox network is disabled")
        headers = {"Authorization": "Bearer " + self._key,
                   "Stripe-Version": self.API_VERSION,
                   "Stripe-Account": self._account}
        if idem:
            headers["Idempotency-Key"] = idem
            headers["Content-Type"] = "application/x-www-form-urlencoded"
        try:
            status, raw = self._transport(
                method=method, url=self.ENDPOINT + path, headers=headers, body=body,
                timeout=5, max_body=self.MAX_BODY, follow_redirects=False)
            if type(status) is not int or not 200 <= status < 300 or not isinstance(raw, bytes) or len(raw) > self.MAX_BODY:
                raise ValueError
            result = json.loads(raw)
            if not isinstance(result, dict) or result.get("livemode") is not False:
                raise ValueError
            return result
        except Exception:
            raise ProviderError("Stripe Sandbox response unavailable or invalid") from None

    def checkout(self, *, intent_id=None, plan_version=None, customer_id=None):
        if not callable(self._transport):
            raise ProviderError("Sandbox checkout requires an explicitly configured transport")
        if not isinstance(intent_id, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,100}", intent_id):
            raise ProviderError("Invalid checkout intent")
        if not isinstance(plan_version, str):
            raise ProviderError("Invalid checkout plan")
        price = self._prices.get(plan_version)
        if not isinstance(price, str) or not re.fullmatch(r"price_[A-Za-z0-9]{1,120}", price):
            raise ProviderError("Unconfigured Sandbox price")
        if not isinstance(customer_id, str) or not re.fullmatch(r"cus_[A-Za-z0-9]{1,120}", customer_id):
            raise ProviderError("Invalid Sandbox customer")
        if len(self._returns) != 2 or not all(self._https(x) for x in self._returns) or len({urlsplit(x).hostname for x in self._returns}) != 1:
            raise ProviderError("Return origin is not configured")
        body = urlencode({
            "mode": "subscription", "customer": customer_id,
            "line_items[0][price]": price, "line_items[0][quantity]": 1,
            "client_reference_id": intent_id,
            "metadata[finora_intent_id]": intent_id,
            "subscription_data[metadata][finora_intent_id]": intent_id,
            "success_url": self._returns[0], "cancel_url": self._returns[1],
        }).encode("ascii")
        result = self._request("POST", "/v1/checkout/sessions", body=body, idem="finora-checkout-" + intent_id)
        sid, url = result.get("id"), result.get("url")
        if (result.get("mode") != "subscription" or result.get("object") != "checkout.session"
                or result.get("customer") != customer_id or result.get("client_reference_id") != intent_id
                or not isinstance(sid, str) or not re.fullmatch(r"cs_test_[A-Za-z0-9]{1,200}", sid)
                or not isinstance(url, str) or not self._https(url, "checkout.stripe.com")):
            raise ProviderError("Invalid Sandbox checkout evidence")
        return SandboxCheckout(sid, url)
