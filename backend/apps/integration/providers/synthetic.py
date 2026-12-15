"""Isolated test provider. Its disposable state is NOT the Finora DB or Celery broker.

Consent and revocation really affect the next provider call from another process.
No provider credentials are stored in the Redis simulator, even for test Items.
"""

import hashlib
import hmac
import json
import os
import re
import secrets
import time
from datetime import datetime, timedelta, timezone
from functools import wraps
from urllib.parse import urlsplit, urlunsplit

from .contract import Account, Capabilities, Consent, Grant, Page, ProviderError
from .format import canonical, identifier, normalize
from .plaid import _subject, bounded_count
from .vault import lookup
from .webhooks import MAX_WEBHOOK, hint, refused

PREFIX = "finora:synth:v1:"
TTL = 7 * 24 * 3600
MAX_FIXTURE = 25000
RUN = re.compile(r"syn-(link|access)-[A-Za-z0-9_-]{32,64}\Z", re.ASCII)


def _digest(s):
    return hashlib.sha256(s.encode("ascii")).hexdigest()


def _ready(method):
    @wraps(method)
    def call(*args, **kwargs):
        from redis.exceptions import RedisError

        try:
            return method(*args, **kwargs)
        except RedisError:
            raise ProviderError("transient", "synthetic_provider_unavailable") from None

    return call


def _key(kind, value):
    return PREFIX + kind + ":" + _digest(value)


class Synthetic:
    def __init__(self, *, _db=None):
        if _db is None:
            from redis import Redis

            try:
                url = urlsplit(os.environ["REDIS_URL"])
                if (
                    url.scheme not in ("redis", "rediss")
                    or not url.hostname
                    or url.query
                    or url.fragment
                    or url.path.strip("/") == "14"
                ):
                    raise ValueError
                # A distinct logical test-provider database; do not put provider state in the broker.
                dsn = urlunsplit((url.scheme, url.netloc, "/14", "", ""))
                _db = Redis.from_url(
                    dsn,
                    decode_responses=True,
                    socket_connect_timeout=2,
                    socket_timeout=3,
                )
            except (KeyError, ValueError):
                raise ProviderError(
                    "unavailable", "synthetic_provider_unavailable"
                ) from None
        self.db = _db

    def capabilities(self):
        return Capabilities("synthetic_test", "synthetic")

    def health(self):
        return "synthetic_configured"

    @_ready
    def start_consent(self, subject):
        s = _subject(subject)
        item = "syn-item-" + lookup(s, {"purpose": "synthetic_item_subject"})[:40]
        token = "syn-link-" + secrets.token_urlsafe(32)
        self.db.set(
            _key("attempt", token),
            json.dumps([item, s.startswith("fixture-empty:")]),
            ex=300,
            nx=True,
        )
        return Consent(token, datetime.now(timezone.utc) + timedelta(minutes=5))

    @_ready
    def complete_consent(self, link_token, public_token):
        if (
            not self._valid(link_token, "link")
            or not self._valid(public_token, "link")
            or not hmac.compare_digest(link_token, public_token)
        ):
            raise ProviderError("invalid", "unverified_link_session")
        attempt_key = _key("attempt", link_token)
        intent = self.db.get(attempt_key)
        if not intent:
            raise ProviderError("revoked", "consent_session_expired")
        item, empty = json.loads(intent)
        accounts = self._accounts(item)
        aid = accounts[0].external_id
        common = {"date": "2025-01-15", "account_id": aid, "currency": "USD"}
        defaults = (
            []
            if empty
            else [
                {
                    **common,
                    "change": "added",
                    "transaction_id": "syn-pending-100",
                    "pending": True,
                    "amount": "-100.00",
                    "description": "Synthetic authorization",
                },
                {
                    **common,
                    "change": "added",
                    "transaction_id": "syn-final-100",
                    "pending": False,
                    "amount": "-100.00",
                    "pending_transaction_id": "syn-pending-100",
                    "description": "Synthetic receipt",
                },
                {
                    "account_id": aid,
                    "change": "removed",
                    "transaction_id": "syn-pending-100",
                },
                {
                    **common,
                    "change": "added",
                    "transaction_id": "syn-payment-30",
                    "pending": False,
                    "amount": "30.00",
                    "description": "Synthetic payment",
                },
            ]
        )
        access = "syn-access-" + secrets.token_urlsafe(32)
        # Only random credential DIGEST keys, never credential values. Atomically consumes the
        # original attempt and rotates any previous credential for the same synthetic Item.
        ok = self.db.eval(
            """
            if redis.call('GET',KEYS[1])~=ARGV[1] then return 0 end
            redis.call('DEL',KEYS[1])
            local old=redis.call('GET',KEYS[3]); if old then redis.call('DEL',old) end
            redis.call('SET',KEYS[2],ARGV[2],'EX',ARGV[3])
            redis.call('SET',KEYS[3],KEYS[2],'EX',ARGV[3])
            if not redis.call('GET',KEYS[4]) then
              for n=4,#ARGV do redis.call('RPUSH',KEYS[5],ARGV[n]) end
            end
            redis.call('SET',KEYS[4], '1','EX',ARGV[3]); redis.call('EXPIRE',KEYS[5],ARGV[3])
            return 1""",
            5,
            attempt_key,
            _key("grant", access),
            _key("latest", item),
            _key("item", item),
            _key("changes", item),
            intent,
            item,
            TTL,
            *(canonical(row).decode() for row in defaults),
        )
        if not ok:
            raise ProviderError("revoked", "consent_session_expired")
        return Grant(item, access)

    @staticmethod
    def _valid(t, kind):
        return type(t) is str and RUN.fullmatch(t) and t.startswith("syn-" + kind + "-")

    def _item(self, access):
        if self._valid(access, "access"):
            value = self.db.get(_key("grant", access))
            if value:
                return value
        raise ProviderError("revoked", "provider_reauthorization_required")

    @staticmethod
    def _accounts(item):
        suffix = item.removeprefix("syn-item-")
        return (
            Account(
                "syn-usd-" + suffix,
                "Synthetic USD checking",
                "0001",
                "depository",
                "USD",
                True,
            ),
            Account(
                "syn-eur-" + suffix,
                "Synthetic EUR savings",
                "0002",
                "depository",
                "EUR",
                True,
            ),
            Account(
                "syn-card-" + suffix,
                "Synthetic unsupported credit",
                "0003",
                "credit",
                "USD",
                False,
            ),
        )

    @_ready
    def list_accounts(self, access_token):
        return self._accounts(self._item(access_token))

    @staticmethod
    def _cursor(item, offset, pin):
        clear = str(offset) + ":" + str(pin)
        return (
            clear
            + ":"
            + lookup(clear, {"purpose": "synthetic_cursor", "item": item})[:24]
        )

    @_ready
    def fetch_changes(self, access_token, cursor, *, count=100):
        item = self._item(access_token)
        n = bounded_count(count)
        offset, pin = 0, 0
        if cursor not in (None, ""):
            if type(cursor) is not str or not re.fullmatch(
                r"[0-9]{1,6}:[0-9]{1,6}:[a-f0-9]{24}", cursor
            ):
                raise ProviderError("invalid", "invalid_provider_cursor")
            off, ver, _ = cursor.split(":")
            offset, pin = int(off), int(ver)
            if not hmac.compare_digest(cursor, self._cursor(item, offset, pin)):
                raise ProviderError("invalid", "invalid_provider_cursor")
        key = _key("changes", item)
        with self.db.pipeline(transaction=True) as p:
            p.llen(key)
            p.lrange(key, offset, offset + n - 1)
            p.get(_key("grant", access_token))
            total, rows, authorized = p.execute()
        if authorized != item:
            raise ProviderError("revoked", "provider_reauthorization_required")
        if pin and total != pin:
            raise ProviderError("mutation", "provider_page_mutated")
        if offset > total:
            raise ProviderError("invalid", "invalid_provider_cursor")
        events = []
        for packed in rows:
            raw = json.loads(packed)
            events.append(normalize(raw, raw["change"], fixture=True))
        stop = offset + len(rows)
        more = stop < total
        nxt = self._cursor(item, stop, total if more else 0)
        return Page(tuple(events), nxt, more, "SYNTHETIC_NO_COVERAGE")

    @_ready
    def append_fixture(self, item_id, changes):
        """Private deterministic fixture harness ONLY. Not exported via any HTTP/task interface."""
        if (
            type(item_id) is not str
            or not re.fullmatch(r"syn-item-[a-f0-9]{40}", item_id)
            or type(changes) is not list
            or not 1 <= len(changes) <= 250
        ):
            raise ProviderError("invalid", "invalid_synthetic_fixture")
        ids = {a.external_id for a in self._accounts(item_id)}
        for r in changes:
            if (
                type(r) is not dict
                or set(r)
                - {
                    "change",
                    "account_id",
                    "transaction_id",
                    "pending",
                    "pending_transaction_id",
                    "amount",
                    "currency",
                    "date",
                    "effective_timestamp",
                    "description",
                }
                or r.get("account_id") not in ids
                or len(canonical(r)) > 4096
            ):
                raise ProviderError("invalid", "invalid_synthetic_fixture")
            # Permit a bounded invalid amount/currency to exercise atomic, fail-closed intake.
            identifier(r.get("transaction_id"))
        total = self.db.eval(
            """
          if redis.call('EXISTS',KEYS[1])==0 then return -1 end
          if redis.call('LLEN',KEYS[2])+#ARGV-2>tonumber(ARGV[2]) then return -1 end
          for n=3,#ARGV do redis.call('RPUSH',KEYS[2],ARGV[n]) end
          redis.call('EXPIRE',KEYS[2],ARGV[1]);return redis.call('LLEN',KEYS[2])
          """,
            2,
            _key("item", item_id),
            _key("changes", item_id),
            TTL,
            MAX_FIXTURE,
            *(canonical(r).decode() for r in changes),
        )
        if total < 0:
            raise ProviderError("unsupported", "synthetic_fixture_limit")
        return total

    @_ready
    def revoke(self, access_token):
        if not self._valid(access_token, "access"):
            raise ProviderError("invalid", "invalid_synthetic_token")
        key = _key("grant", access_token)
        # Same remote operation twice is safe. An unknown token cannot fabricate evidence.
        result = self.db.eval(
            """
            if redis.call('GET',KEYS[1]) then
              redis.call('DEL',KEYS[1]);redis.call('SET',KEYS[2],'1','EX',ARGV[1]);return 1
            end
            return redis.call('EXISTS',KEYS[2])""",
            2,
            key,
            _key("revoked", access_token),
            TTL,
        )
        if not result:
            raise ProviderError("revoked", "provider_reauthorization_required")

    def sign_fixture_hint(self, raw_body, *, issued_at=None):
        """Only for the isolated provider/harness. Distinct protocol, never accepted by Plaid."""
        if type(raw_body) is not bytes or not 1 <= len(raw_body) <= MAX_WEBHOOK:
            raise refused()
        at = str(int(time.time()) if issued_at is None else int(issued_at))
        data = at + ":" + hashlib.sha256(raw_body).hexdigest()
        mac = lookup(data, {"purpose": "synthetic_webhook_v1"})
        return "s1:" + at + ":" + mac

    def verify_webhook(self, raw_body, signature):
        if type(signature) is not str or not re.fullmatch(
            r"s1:[0-9]{1,12}:[a-f0-9]{64}", signature
        ):
            raise refused()
        at = int(signature.split(":")[1])
        now = int(time.time())
        if not now - 300 <= at <= now or not hmac.compare_digest(
            self.sign_fixture_hint(raw_body, issued_at=at), signature
        ):
            raise refused()
        return hint(raw_body, "synthetic_test")
