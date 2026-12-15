"""Bank-only AES-256-GCM envelope. Key material is mounted, never an environment value."""

import base64
import hashlib
import hmac
import os
import re
from pathlib import Path

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from .contract import ProviderError
from .format import canonical, strict_json

V = re.compile(r"[A-Za-z0-9_-]{1,32}\Z", re.ASCII)
MAX_PLAIN = 2 << 20  # bounded staged page, or much smaller token/identity field


def bad():
    return ProviderError("unavailable", "bank_vault_unavailable")


def _decode(s, size=None):
    if type(s) is not str:
        raise ValueError
    value = base64.b64decode(s, validate=True)
    if size is not None and len(value) != size:
        raise ValueError
    return value


def read_file(name, max_bytes, fallback=None):
    path = os.environ.get(name, fallback)
    if not path:
        raise bad()
    try:
        with Path(path).open("rb") as f:
            value = f.read(max_bytes + 1)
        if not 1 <= len(value) <= max_bytes:
            raise ValueError
        return value
    except (OSError, ValueError):
        raise bad() from None


def _ring():
    try:
        raw = strict_json(read_file("FINORA_BANK_KEYRING_FILE", 16384), limit=16384)
        active, keys = raw["active"], raw["keys"]
        if (
            type(active) is not str
            or type(keys) is not dict
            or not 1 <= len(keys) <= 8
            or active not in keys
        ):
            raise ValueError
        if not all(V.fullmatch(k) for k in keys):
            raise ValueError
        keys = {k: _decode(value, 32) for k, value in keys.items()}
        index = _decode(raw["lookup"], 32)
        if len(set([*keys.values(), index])) != len(keys) + 1:
            raise ValueError
        return active, keys, index
    except (ValueError, TypeError, KeyError, ProviderError):
        raise bad() from None


def _ctx(context):
    if (
        type(context) is not dict
        or not 1 <= len(context) <= 12
        or any(
            type(k) is not str
            or not V.fullmatch(k)
            or type(v) is not str
            or not 1 <= len(v) <= 256
            for k, v in context.items()
        )
    ):
        raise bad()
    return context


def lookup(value: str, context: dict[str, str]) -> str:
    if type(value) is not str or not 1 <= len(value) <= 8192:
        raise bad()
    return hmac.new(
        _ring()[2],
        canonical(["finora.bank.lookup.v1", _ctx(context), value]),
        hashlib.sha256,
    ).hexdigest()


def seal(value: str, context: dict[str, str]) -> dict:
    if type(value) is not str or len(value.encode()) > MAX_PLAIN:
        raise bad()
    active, keys, _ = _ring()
    aad = canonical(["finora.bank.envelope.v1", active, _ctx(context)])
    dek = AESGCM.generate_key(256)
    wn, dn = os.urandom(12), os.urandom(12)
    return {
        "v": 1,
        "kid": active,
        "wrapped": base64.b64encode(
            wn + AESGCM(keys[active]).encrypt(wn, dek, b"wrap:" + aad)
        ).decode(),
        "data": base64.b64encode(
            dn + AESGCM(dek).encrypt(dn, value.encode(), b"data:" + aad)
        ).decode(),
    }


def unseal(envelope: dict, context: dict[str, str]) -> str:
    try:
        if (
            type(envelope) is not dict
            or set(envelope) != {"v", "kid", "wrapped", "data"}
            or type(envelope["v"]) is not int
            or envelope["v"] != 1
            or type(envelope["data"]) is not str
            or len(envelope["data"]) > 4 * ((MAX_PLAIN + 30) // 3)
        ):
            raise ValueError
        kid = envelope["kid"]
        key = _ring()[1][kid]
        aad = canonical(["finora.bank.envelope.v1", kid, _ctx(context)])
        wrap = _decode(envelope["wrapped"], 60)
        blob = _decode(envelope["data"])
        if not 28 <= len(blob) <= MAX_PLAIN + 28:
            raise ValueError
        dek = AESGCM(key).decrypt(wrap[:12], wrap[12:], b"wrap:" + aad)
        return AESGCM(dek).decrypt(blob[:12], blob[12:], b"data:" + aad).decode()
    except (KeyError, TypeError, ValueError, UnicodeError, InvalidTag, ProviderError):
        raise bad() from None


def lookup_many(values, context: dict[str, str]) -> list[str]:
    """One bounded page/tenant scope, no process-wide cache of raw keys."""
    import itertools

    batch = list(itertools.islice(values, 501))
    if len(batch) > 500 or any(
        type(s) is not str or not 1 <= len(s) <= 8192 for s in batch
    ):
        raise bad()
    ctx, key = _ctx(context), _ring()[2]
    return [
        hmac.new(
            key, canonical(["finora.bank.lookup.v1", ctx, s]), hashlib.sha256
        ).hexdigest()
        for s in batch
    ]
