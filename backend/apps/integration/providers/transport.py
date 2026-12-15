"""A fixed Sandbox host; no redirects, request URLs, ambient proxy, retry or raw error body."""

import email.utils
import http.client
import json
import math
import re
import socket
import ssl
import threading
import time
from datetime import datetime, timezone

from .contract import ProviderError
from .format import MAX_BODY, strict_json
from .vault import read_file

HOST = "sandbox.plaid.com"
PATHS = frozenset(
    (
        "/link/token/create",
        "/link/token/get",
        "/item/public_token/exchange",
        "/accounts/get",
        "/transactions/sync",
        "/item/remove",
        "/webhook_verification_key/get",
        "/sandbox/public_token/create",
    )
)
SLOTS = threading.BoundedSemaphore(3)


def retry_delay(s, now=None):
    """Ignore invalid dates and cap both accepted forms at five minutes."""
    if not isinstance(s, str) or len(s) > 64:
        return None
    try:
        s = s.strip()
        if re.fullmatch(r"[0-9]{1,10}", s):
            return min(300, int(s))
        stamp = email.utils.parsedate_to_datetime(s)
        if not stamp or stamp.tzinfo is None:
            return None
        return min(
            300,
            max(
                0,
                math.ceil(
                    (stamp - (now or datetime.now(timezone.utc))).total_seconds()
                ),
            ),
        )
    except (OverflowError, ValueError, TypeError, OSError):
        return None


def status_error(status, data, retry_after):
    code = data.get("error_code")
    if code == "TRANSACTIONS_SYNC_MUTATION_DURING_PAGINATION":
        return ProviderError("mutation", "provider_page_mutated")
    if status in (401, 403) or code in (
        "INVALID_ACCESS_TOKEN",
        "ITEM_LOGIN_REQUIRED",
        "ITEM_NOT_FOUND",
        "USER_PERMISSION_REVOKED",
        "ACCESS_NOT_GRANTED",
        "OAUTH_CONSENT_EXPIRED",
        "OAUTH_USER_REVOKED",
        "SANDBOX_ITEM_EXPIRED",
    ):
        return ProviderError("revoked", "provider_reauthorization_required")
    if status == 429 or data.get("error_type") == "RATE_LIMIT_EXCEEDED":
        return ProviderError(
            "transient", "provider_rate_limited", retry_delay(retry_after)
        )
    if status >= 500 or code == "PRODUCT_NOT_READY":
        return ProviderError(
            "transient", "provider_temporarily_unavailable", retry_delay(retry_after)
        )
    if code == "TRANSACTIONS_SYNC_ITEM_LIMIT_EXCEEDED":
        return ProviderError("unsupported", "provider_round_limit")
    if 300 <= status <= 399:
        return ProviderError("unsupported", "provider_redirect_refused")
    return ProviderError("invalid", "provider_request_refused")


class SandboxTransport:
    def __init__(self):
        try:
            self._id = (
                read_file("FINORA_PLAID_CLIENT_ID_FILE", 512).decode("ascii").strip()
            )
            self._secret = (
                read_file("FINORA_PLAID_SANDBOX_SECRET_FILE", 512)
                .decode("ascii")
                .strip()
            )
            if not all(
                re.fullmatch(r"[A-Za-z0-9_-]{8,256}", v)
                for v in (self._id, self._secret)
            ):
                raise ValueError
        except (ProviderError, ValueError):
            raise ProviderError(
                "unavailable", "sandbox_credentials_unavailable"
            ) from None

    def post(self, path, data):
        from . import check_mode

        check_mode("plaid_sandbox")
        if path not in PATHS:
            raise ProviderError("unsupported", "provider_endpoint_refused")
        raw = json.dumps(data, separators=(",", ":"), allow_nan=False).encode()
        if len(raw) > 8192:
            raise ProviderError("invalid", "provider_request_too_large")
        if not SLOTS.acquire(timeout=1):
            raise ProviderError("transient", "provider_busy")
        conn = None
        try:
            # http.client does not follow redirects or read HTTP(S)_PROXY.
            deadline = time.monotonic() + 12
            conn = http.client.HTTPSConnection(
                HOST, 443, timeout=4, context=ssl.create_default_context()
            )
            conn.connect()
            sock = conn.sock
            conn.request(
                "POST",
                path,
                raw,
                {
                    "Content-Type": "application/json",
                    "Accept": "application/json",
                    "Accept-Encoding": "identity",
                    "Plaid-Version": "2020-09-14",
                    "PLAID-CLIENT-ID": self._id,
                    "PLAID-SECRET": self._secret,
                },
            )
            res = conn.getresponse()
            if 300 <= res.status <= 399:
                raise status_error(res.status, {}, None)
            width = res.getheader("Content-Length")
            if width is not None and (
                not width.isascii() or not width.isdigit() or int(width) > MAX_BODY
            ):
                raise ProviderError("invalid", "provider_body_limit")
            if res.getheader("Content-Encoding", "identity").lower() != "identity":
                raise ProviderError("invalid", "provider_encoding_refused")
            out = bytearray()
            while True:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise TimeoutError
                # A connection-close response can detach conn.sock; response retains its own socket.
                if sock is not None and sock.fileno() >= 0:
                    sock.settimeout(min(4, remaining))
                chunk = res.read1(min(65536, MAX_BODY + 1 - len(out)))
                if not chunk:
                    break
                out.extend(chunk)
                if len(out) > MAX_BODY:
                    raise ProviderError("invalid", "provider_body_limit")
            if width is not None and len(out) != int(width):
                raise ProviderError("invalid", "provider_body_length_mismatch")
            if not 200 <= res.status < 300:
                try:
                    err = strict_json(bytes(out), numbers=True)
                except ProviderError:
                    err = {}
                raise status_error(res.status, err, res.getheader("Retry-After"))
            return strict_json(bytes(out), numbers=True)
        except (ssl.SSLError, ssl.CertificateError):
            raise ProviderError("unavailable", "provider_tls_failed") from None
        except (socket.timeout, OSError, http.client.HTTPException):
            raise ProviderError("transient", "provider_transport_failure") from None
        except ValueError:
            raise ProviderError("invalid", "invalid_provider_response") from None
        finally:
            if conn is not None:
                conn.close()
            SLOTS.release()
