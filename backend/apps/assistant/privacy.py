"""Purpose-separated bounded assistant data encryption; no persisted plaintext errors."""
import base64
import hashlib
import hmac
import json
import os
import re
import secrets

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from rest_framework.exceptions import APIException


class VaultError(APIException):
    status_code = 503
    default_code = "assistant_vault_unavailable"
    default_detail = "Private conversation storage is unavailable."


def canonical(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":"), sort_keys=True).encode("utf-8")


def _ring():
    try:
        with open(os.environ["FINORA_ASSISTANT_KEYRING_FILE"], "rb") as f:
            raw = f.read(8193)
        if len(raw) > 8192: raise ValueError
        ring = json.loads(raw)
        active, keys = ring["active"], ring["keys"]
        if type(keys) is not dict or not 1 <= len(keys) <= 8 or active not in keys or not all(
            re.fullmatch(r"[A-Za-z0-9_-]{1,32}", v) for v in keys
        ): raise ValueError
        keys = {k: base64.b64decode(v, validate=True) for k,v in keys.items()}
        lookup = base64.b64decode(ring["lookup"], validate=True)
        material = {*keys.values(), lookup}
        if len(material) != len(keys)+1 or any(len(x) != 32 for x in material): raise ValueError
        return active, keys, lookup
    except (KeyError, ValueError, TypeError, OSError, UnicodeError):
        raise VaultError() from None


def context(org,actor,thread,turn,purpose):
    return ["finora.assistant.v1", str(org), str(actor), str(thread), str(turn or ""), purpose]


def blind(value, ctx):
    return hmac.new(_ring()[2], canonical([ctx,value]), hashlib.sha256).hexdigest()


MAX_DATA = 512 * 1024


def seal(value, ctx):
    data = canonical(value)
    if len(data) > MAX_DATA: raise VaultError()
    kid, keys, _ = _ring()
    # Fresh random 256-bit DEK and independent 96-bit nonces per envelope.
    wk, dn = secrets.token_bytes(12), secrets.token_bytes(12)
    aad = canonical([ctx, kid])
    dek = AESGCM.generate_key(bit_length=256)
    header = b"A8\x01" + bytes([len(kid)]) + kid.encode("ascii")
    return header + wk + AESGCM(keys[kid]).encrypt(wk, dek, b"wrap:"+aad) + dn + AESGCM(dek).encrypt(dn, data, b"body:"+aad)


def unseal(blob, ctx):
    try:
        blob=bytes(blob)
        if not 92 < len(blob) <= MAX_DATA+125 or blob[:3] != b"A8\x01" or not 1<=blob[3]<=32: raise ValueError
        p=4+blob[3]
        kid=blob[4:p].decode("ascii")
        aad=canonical([ctx,kid])
        key=_ring()[1][kid]
        dek=AESGCM(key).decrypt(blob[p:p+12],blob[p+12:p+60],b"wrap:"+aad)
        raw=AESGCM(dek).decrypt(blob[p+60:p+72],blob[p+72:],b"body:"+aad)
        return json.loads(raw)
    except (ValueError, TypeError, KeyError, IndexError, UnicodeError, InvalidTag):
        raise VaultError() from None
