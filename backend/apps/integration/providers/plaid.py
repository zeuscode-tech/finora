"""Read-only Plaid Sandbox adapter. Only the transport below can issue provider I/O."""

import hmac
import re
from datetime import datetime, timezone

from . import webhooks
from .contract import Capabilities, Consent, Grant, Page, ProviderError
from .format import MAX_PAGE, fail, identifier, normalize, read_accounts, timestamp
from .transport import SandboxTransport

CURSOR = re.compile(r"[A-Za-z0-9+/=_-]{1,256}\Z", re.ASCII)
STATES = {
    "TRANSACTIONS_UPDATE_STATUS_UNKNOWN",
    "NOT_READY",
    "INITIAL_UPDATE_COMPLETE",
    "HISTORICAL_UPDATE_COMPLETE",
}
TOKEN = re.compile(r"[A-Za-z0-9_-]{1,256}\Z", re.ASCII)


def _token(value, kind):
    if (
        type(value) is not str
        or not TOKEN.fullmatch(value)
        or not value.startswith(kind + "-sandbox-")
        or len(value) <= len(kind) + 9
    ):
        raise ProviderError("invalid", "invalid_sandbox_token")
    return value


def _subject(value):
    if type(value) is not str or not re.fullmatch(
        r"[A-Za-z0-9_.:-]{1,128}", value, re.ASCII
    ):
        raise ProviderError("invalid", "invalid_consent_subject")
    return value


def bounded_count(count):
    if type(count) is not int or not 1 <= count <= MAX_PAGE:
        raise ProviderError("invalid", "invalid_provider_page_size")
    return count


class PlaidSandbox:
    def __init__(self, *, _test_transport=None):
        self._http = (
            _test_transport if _test_transport is not None else SandboxTransport()
        )
        self._key_cache = webhooks.KeyCache() if _test_transport is not None else None

    def capabilities(self):
        return Capabilities("plaid_sandbox", "sandbox")

    def health(self):
        return "configured_not_verified"

    def start_consent(self, subject):
        cfg = {
            "client_name": "Finora Sandbox",
            "user": {"client_user_id": _subject(subject)},
            "language": "en",
            "country_codes": ["US", "CA"],
            "products": ["transactions"],
            "account_filters": {
                "depository": {
                    "account_subtypes": ["checking", "savings", "cash management"]
                }
            },
        }
        return self._start(cfg)

    def start_update(self, subject: str, access_token: str) -> Consent:
        """Existing Item only. Never expand products, account selection, or use cases."""
        return self._start(
            {
                "client_name": "Finora Sandbox",
                "user": {"client_user_id": _subject(subject)},
                "language": "en",
                "country_codes": ["US", "CA"],
                "access_token": _token(access_token, "access"),
            }
        )

    def _start(self, cfg):
        r = self._http.post("/link/token/create", cfg)
        token = _token(r.get("link_token"), "link")
        expires = timestamp(r.get("expiration"))
        if expires <= datetime.now(timezone.utc):
            raise ProviderError("revoked", "consent_session_expired")
        return Consent(token, expires)

    def exchange_verified(self, public_token: str) -> Grant:
        """Only after the durable service has claimed an already verified create attempt.
        Uncertain outcome is intentionally not retried.
        """
        try:
            r = self._http.post(
                "/item/public_token/exchange",
                {"public_token": _token(public_token, "public")},
            )
        except ProviderError as e:
            if e.kind == "transient":
                # Never automatically perform a second one-time exchange after ambiguous transport.
                raise ProviderError("ambiguous", "consent_exchange_uncertain") from None
            raise
        access = _token(r.get("access_token"), "access")
        try:
            item = identifier(r.get("item_id"))
        except ProviderError:
            try:
                self.revoke(access)
            except ProviderError:
                err = ProviderError("ambiguous", "consent_cleanup_required")
                err.cleanup_token = access
                raise err from None
            raise fail() from None
        return Grant(item, access)

    def _sessions(self, link_token):
        link = _token(link_token, "link")
        try:
            data = self._http.post("/link/token/get", {"link_token": link})
        except ProviderError as e:
            if e.kind == "transient":
                # Read-only pre-exchange check: safe to retry exact same pending attempt.
                raise ProviderError(
                    "transient", "link_session_evidence_pending", e.retry_after or 3
                ) from None
            raise
        if (
            data.get("link_token") != link
            or type(data.get("link_sessions")) is not list
            or len(data["link_sessions"]) > 8
        ):
            raise ProviderError("invalid", "unverified_link_session")
        if any(type(s) is not dict for s in data["link_sessions"]):
            raise fail()
        return data["link_sessions"]

    def verify_initial(self, link_token: str, public_token: str) -> None:
        public = _token(public_token, "public")
        evidenced, saw_exit = set(), False
        for session in self._sessions(link_token):
            if not session.get("finished_at"):
                continue
            if session.get("exit") is not None or session.get("on_exit") is not None:
                saw_exit = True
                continue
            timestamp(session["finished_at"])
            results = session.get("results") or {}
            if not isinstance(results, dict):
                raise fail()
            items = results.get("item_add_results") or []
            if (
                not isinstance(items, list)
                or len(items) > 8
                or any(not isinstance(i, dict) for i in items)
            ):
                raise fail()
            evidenced.update(_token(i.get("public_token"), "public") for i in items)
            legacy = session.get("on_success")
            if legacy is not None:
                if not isinstance(legacy, dict):
                    raise fail()
                evidenced.add(_token(legacy.get("public_token"), "public"))
        # A callback by itself never identifies which client session a token belonged to.
        if not evidenced and not saw_exit:
            raise ProviderError("transient", "link_session_evidence_pending", 3)
        if len(evidenced) != 1 or not hmac.compare_digest(evidenced.pop(), public):
            raise ProviderError("invalid", "unverified_link_session")

    def complete_consent(self, link_token: str, public_token: str) -> Grant:
        self.verify_initial(link_token, public_token)
        return self.exchange_verified(public_token)

    def complete_update(
        self,
        link_token: str,
        link_session_id: str,
        access_token: str,
        expected_item_id: str,
    ):
        """Read-only verification: never exchange, invalidate or remove an existing credential."""
        session_id, item_id = identifier(link_session_id), identifier(expected_item_id)
        access = _token(access_token, "access")
        rows = self._sessions(link_token)
        matched = [row for row in rows if row.get("link_session_id") == session_id]
        if len(matched) > 1 or (rows and not matched):
            raise ProviderError("invalid", "unverified_link_session")
        if not matched or not matched[0].get("finished_at"):
            raise ProviderError("transient", "link_session_evidence_pending", 3)
        entry = matched[0]
        end = timestamp(entry["finished_at"])
        if entry.get("exit") is not None or entry.get("on_exit") is not None:
            raise ProviderError("invalid", "unverified_link_session")
        events = entry.get("events")
        if events is None or events == []:
            raise ProviderError("transient", "link_session_evidence_pending", 3)
        if (
            type(events) is not list
            or len(events) > 500
            or any(type(e) is not dict for e in events)
        ):
            raise fail()
        # HANDOFF, unlike TRANSITION_VIEW / a non-null finished_at, means the user
        # successfully completed Link. These are provider session records; never client events.
        if any(e.get("event_name") == "EXIT" for e in events):
            raise ProviderError("invalid", "unverified_link_session")
        handoffs = [e for e in events if e.get("event_name") == "HANDOFF"]
        if not handoffs:
            raise ProviderError("transient", "link_session_evidence_pending", 3)
        if any(timestamp(e.get("timestamp")) > end for e in handoffs):
            raise ProviderError("invalid", "unverified_link_session")
        return self._accounts(access, expected_item_id=item_id)

    def list_accounts(self, access_token):
        return self._accounts(access_token)

    def _accounts(self, access_token, *, expected_item_id=None):
        r = self._http.post(
            "/accounts/get", {"access_token": _token(access_token, "access")}
        )
        item = r.get("item")
        if not isinstance(item, dict):
            raise fail()
        if expected_item_id is not None:
            if identifier(item.get("item_id")) != expected_item_id:
                raise ProviderError("invalid", "incompatible_provider_item")
            if "error" not in item or item["error"] is not None:
                raise ProviderError("revoked", "provider_reauthorization_required")
        return read_accounts(r.get("accounts"), item.get("consent_expiration_time"))

    def fetch_changes(self, access_token, cursor, *, count=100):
        n = bounded_count(count)
        data = {"access_token": _token(access_token, "access"), "count": n}
        if cursor not in (None, ""):
            if (
                type(cursor) is not str
                or not CURSOR.fullmatch(cursor)
                or cursor == "now"
            ):
                raise ProviderError("invalid", "invalid_provider_cursor")
            data["cursor"] = cursor
        r = self._http.post("/transactions/sync", data)
        more, nxt = r.get("has_more"), r.get("next_cursor")
        if (
            type(more) is not bool
            or type(nxt) is not str
            or (nxt and (not CURSOR.fullmatch(nxt) or nxt == "now"))
        ):
            raise fail()
        events = []
        for change in ("added", "modified", "removed"):
            rows = r.get(change)
            if not isinstance(rows, list) or len(rows) + len(events) > n:
                raise ProviderError("invalid", "provider_page_limit")
            events.extend(normalize(row, change) for row in rows)
        if (not nxt and (events or more or cursor)) or (more and nxt == cursor):
            raise fail()
        state = r.get(
            "transactions_update_status", "TRANSACTIONS_UPDATE_STATUS_UNKNOWN"
        )
        if type(state) is not str:
            raise fail()
        return Page(
            tuple(events),
            nxt,
            more,
            state if state in STATES else "TRANSACTIONS_UPDATE_STATUS_UNKNOWN",
        )

    def verify_webhook(self, raw_body, signature):
        return webhooks.verify(
            raw_body, signature, self._http.post, cache=self._key_cache
        )

    def revoke(self, access_token):
        r = self._http.post(
            "/item/remove", {"access_token": _token(access_token, "access")}
        )
        identifier(r.get("request_id"))
