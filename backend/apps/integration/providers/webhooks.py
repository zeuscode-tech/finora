"""Verify Plaid's documented ES256/raw-body protocol; return only a routing hint."""

import base64
import hashlib
import hmac
import re
import threading
import time
from collections import OrderedDict, deque

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import encode_dss_signature

from .contract import Hint, ProviderError
from .format import Number, identifier, strict_json

MAX_WEBHOOK = 65536
KEY_ID = re.compile(r"[A-Za-z0-9_-]{1,100}\Z", re.ASCII)
DIGEST = re.compile(r"[a-f0-9]{64}\Z", re.ASCII)
HINTS = frozenset(
    (
        ("TRANSACTIONS", "SYNC_UPDATES_AVAILABLE"),
        ("ITEM", "PENDING_EXPIRATION"),
        ("ITEM", "PENDING_DISCONNECT"),
        ("ITEM", "USER_PERMISSION_REVOKED"),
        ("ITEM", "USER_ACCOUNT_REVOKED"),
        ("ITEM", "ERROR"),
    )
)


def refused():
    return ProviderError("invalid", "invalid_webhook")


def decode64(s, size=None):
    if type(s) is not str or not re.fullmatch(r"[A-Za-z0-9_-]+", s, re.ASCII):
        raise ValueError
    out = base64.b64decode(s + "=" * (-len(s) % 4), altchars=b"-_", validate=True)
    if base64.urlsafe_b64encode(out).rstrip(b"=").decode() != s or (
        size is not None and len(out) != size
    ):
        raise ValueError
    return out


def hint(raw, expected_environment):
    data = strict_json(raw, limit=MAX_WEBHOOK, numbers=True)
    if data.get("environment") != expected_environment:
        raise refused()
    typ, code = data.get("webhook_type"), data.get("webhook_code")
    if type(typ) is not str or type(code) is not str or (typ, code) not in HINTS:
        raise ProviderError("unsupported", "unsupported_webhook_hint")
    return Hint(identifier(data.get("item_id")), code, hashlib.sha256(raw).hexdigest())


def _int(v):
    if type(v) is int:
        return v
    if type(v) is Number and re.fullmatch(r"[0-9]{1,12}", v):
        return int(v)
    raise ValueError


class KeyCache:
    """Bound network on novel keys independently of caller-controlled JWT headers."""

    def __init__(self):
        self.lock = threading.Lock()
        self.keys = OrderedDict()
        self.misses = deque()

    def get(self, kid, now, post):
        with self.lock:
            entry = self.keys.get(kid)
            if entry and now < entry[0]:
                return entry[1:]
            while self.misses and self.misses[0] <= now - 60:
                self.misses.popleft()
            if len(self.misses) >= 8:
                raise ProviderError("transient", "webhook_key_rate_limited", 60)
            self.misses.append(now)
        response = post("/webhook_verification_key/get", {"key_id": kid})
        obj = response["key"]
        if (
            not isinstance(obj, dict)
            or obj.get("kid") != kid
            or obj.get("alg") != "ES256"
            or obj.get("kty") != "EC"
            or obj.get("crv") != "P-256"
            or obj.get("use") != "sig"
            or "d" in obj
            or "expired_at" not in obj
        ):
            raise ValueError
        created = _int(obj["created_at"])
        expired = None if obj["expired_at"] is None else _int(obj["expired_at"])
        if created > now or created <= 0 or (expired is not None and expired <= now):
            raise ValueError
        x, y = (int.from_bytes(decode64(obj[n], 32), "big") for n in ("x", "y"))
        key = ec.EllipticCurvePublicNumbers(x, y, ec.SECP256R1()).public_key()
        with self.lock:
            self.keys[kid] = (min(now + 60, expired or now + 60), key, created)
            self.keys.move_to_end(kid)
            while len(self.keys) > 16:
                self.keys.popitem(last=False)
        return key, created


KEYS = KeyCache()


def verify(raw, token, post, *, cache=None, clock=time.time):
    if (
        type(raw) is not bytes
        or not 1 <= len(raw) <= MAX_WEBHOOK
        or type(token) is not str
        or not 1 <= len(token) <= 4096
    ):
        raise refused()
    try:
        h, p, s = token.split(".")
        header = strict_json(decode64(h), limit=1024)
        if (
            set(header) - {"alg", "kid", "typ"}
            or header.get("alg") != "ES256"
            or header.get("typ", "JWT") != "JWT"
        ):
            raise ValueError
        kid = header["kid"]
        if type(kid) is not str or not KEY_ID.fullmatch(kid):
            raise ValueError
        claims = strict_json(decode64(p), limit=2048)
        now, iat, digest = int(clock()), claims["iat"], claims["request_body_sha256"]
        if (
            type(iat) is not int
            or not now - 300 <= iat <= now
            or type(digest) is not str
            or not DIGEST.fullmatch(digest)
            or not hmac.compare_digest(digest, hashlib.sha256(raw).hexdigest())
        ):
            raise ValueError
        binary = decode64(s, 64)
        sig = encode_dss_signature(
            int.from_bytes(binary[:32], "big"), int.from_bytes(binary[32:], "big")
        )
        key, created = (cache or KEYS).get(kid, now, post)
        if iat < created:
            raise ValueError
        key.verify(sig, (h + "." + p).encode("ascii"), ec.ECDSA(hashes.SHA256()))
    except ProviderError as e:
        if e.kind in ("transient", "unavailable"):
            raise
        raise refused() from None
    except (ValueError, KeyError, TypeError, UnicodeError, InvalidSignature):
        raise refused() from None
    return hint(raw, "sandbox")
