"""Private provider boundary. No model, ledger, request or logging dependency."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Protocol, TypedDict


class ProviderError(Exception):
    """Only an allowlisted application code may cross this boundary."""

    def __init__(self, kind: str, code: str, retry_after: int | None = None):
        super().__init__(code)
        self.kind, self.code, self.retry_after = kind, code, retry_after


class Event(TypedDict):
    # Opaque provider IDs are transient. The caller scopes/key-digests them.
    external_account_id: str
    external_transaction_id: str
    pending_transaction_id: str | None
    change: str
    pending: bool | None
    source_amount: str | None
    signed_amount: str | None
    currency: str | None
    effective_date: str | None
    effective_timestamp: str | None
    description: str
    provider_revision: str | None
    digest: str


@dataclass(frozen=True, repr=False)
class Consent:
    link_token: str
    expires_at: datetime


@dataclass(frozen=True, repr=False)
class Grant:
    item_id: str
    access_token: str


@dataclass(frozen=True, repr=False)
class Account:
    external_id: str
    label: str
    mask: str | None
    kind: str
    currency: str | None
    supported: bool
    # The Item-level provider consent expiry, not Link session expiry.
    consent_expires_at: str | None = None


@dataclass(frozen=True, repr=False)
class Page:
    events: tuple[Event, ...]
    next_cursor: str
    has_more: bool
    update_status: str
    provider_updated_at: str | None = None
    # No inferred interval: finishing the cursor protocol proves no statement coverage.
    coverage_from: str | None = None
    coverage_to_exclusive: str | None = None


@dataclass(frozen=True, repr=False)
class Hint:
    item_id: str
    code: str
    digest: str


@dataclass(frozen=True)
class Capabilities:
    mode: str
    data_kind: str
    account_types: tuple[str, ...] = ("depository",)
    scopes: tuple[str, ...] = ("transactions",)
    money_movement: bool = False
    live_banking: bool = False


class Adapter(Protocol):
    def capabilities(self) -> Capabilities: ...
    def health(self) -> str: ...
    def start_consent(self, subject: str) -> Consent: ...
    def complete_consent(self, link_token: str, public_token: str) -> Grant: ...
    def list_accounts(self, access_token: str) -> tuple[Account, ...]: ...
    def fetch_changes(
        self, access_token: str, cursor: str | None, *, count: int = 100
    ) -> Page: ...
    def verify_webhook(self, raw_body: bytes, signature: str) -> Hint: ...
    def revoke(self, access_token: str) -> None: ...


class ExistingItemUpdate(Protocol):
    """Optional real-provider capability. The durable caller owns session binding and fencing."""

    def start_update(self, subject: str, access_token: str) -> Consent: ...
    def complete_update(
        self,
        link_token: str,
        link_session_id: str,
        access_token: str,
        expected_item_id: str,
    ) -> tuple[Account, ...]: ...
    def verify_initial(self, link_token: str, public_token: str) -> None: ...
    def exchange_verified(self, public_token: str) -> Grant: ...
