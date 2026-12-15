"""Bounded wire parsing and amount normalization shared by both providers."""

import hashlib
import json
import re
import unicodedata
from datetime import date, datetime

from apps.accounts.money import amount_string, parse_amount
from apps.fx.reference import CURRENCIES

from .contract import Account, Event, ProviderError

MAX_PAGE = 250
MAX_BODY = 1 << 20
ID = re.compile(r"[A-Za-z0-9._:+/=\-]{1,256}\Z", re.ASCII)
STAMP = re.compile(
    r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d{1,6})?(?:Z|[+-]\d\d:\d\d)\Z", re.ASCII
)


class Number(str):
    """A JSON *number*, not an arbitrary numeric-looking JSON string or a float."""


def fail():
    return ProviderError("invalid", "invalid_provider_data")


def strict_json(raw, *, limit=MAX_BODY, numbers=False):
    if not isinstance(raw, bytes) or not 1 <= len(raw) <= limit:
        raise fail()

    def pairs(items):
        result = {}
        for k, v in items:
            if k in result:
                raise ValueError
            result[k] = v
        return result

    def numeric(s):
        if len(s) > 80:
            raise ValueError
        if numbers:
            return Number(s)
        if "." in s or "e" in s.lower():
            raise ValueError
        return int(s)

    def reject(_):
        raise ValueError

    try:
        value = json.loads(
            raw.decode("utf-8"),
            object_pairs_hook=pairs,
            parse_float=numeric,
            parse_int=numeric,
            parse_constant=reject,
        )
        if type(value) is not dict:
            raise ValueError
        return value
    except (ValueError, UnicodeError, RecursionError):
        raise fail() from None


def identifier(s):
    if type(s) is not str or not ID.fullmatch(s):
        raise fail()
    return s


def date_only(s):
    try:
        if type(s) is str and len(s) == 10 and date.fromisoformat(s).isoformat() == s:
            return s
    except ValueError:
        pass
    raise fail()


def timestamp(s):
    try:
        if type(s) is str and STAMP.fullmatch(s):
            return datetime.fromisoformat(s.replace("Z", "+00:00"))
    except ValueError:
        pass
    raise fail()


def label(s, n=160):
    # Only inert, bounded descriptions. Never copy account numbers or arbitrary provider objects.
    if s is None:
        return ""
    if type(s) is not str or len(s) > 4096:
        raise fail()
    value = " ".join(
        "".join(
            c if not unicodedata.category(c).startswith("C") else " "
            for c in unicodedata.normalize("NFKC", s)
        ).split()
    )
    # Normalize textual hints before any local storage. Hints never carry a provider account
    # number, email, raw token, or source locator into review labels or report exports.
    value = re.sub(
        r"(?i)\b(?:link|access|public)-(?:sandbox|production|development)-[A-Za-z0-9_-]+",
        "[redacted]",
        value,
    )
    value = re.sub(
        r"(?i)\b[A-Z]{2}[0-9]{2}(?:[ ]?[A-Z0-9]){10,30}\b", "[redacted]", value
    )
    value = re.sub(r"(?<!\d)(?:\d[ -]?){5,}\d(?!\d)", "[redacted]", value)
    value = re.sub(r"[^\s@]+@[^\s@]+", "[redacted]", value)
    return value[:n]


def canonical(value):
    return json.dumps(
        value, sort_keys=True, ensure_ascii=True, separators=(",", ":")
    ).encode()


def normalize(raw, change, *, fixture=False) -> Event:
    """No classification, bank timestamp inference, or derived revision."""
    if type(raw) is not dict or change not in ("added", "modified", "removed"):
        raise fail()
    result = dict(
        external_account_id=identifier(raw.get("account_id")),
        external_transaction_id=identifier(raw.get("transaction_id")),
        change=change,
        pending=None,
        pending_transaction_id=None,
        source_amount=None,
        signed_amount=None,
        currency=None,
        effective_date=None,
        effective_timestamp=None,
        description="",
        provider_revision=None,
    )
    digest_fields = {}
    if change != "removed":
        currency = raw.get("currency" if fixture else "iso_currency_code")
        if (
            type(currency) is not str
            or currency not in CURRENCIES
            or raw.get("unofficial_currency_code") is not None
        ):
            raise ProviderError("unsupported", "unsupported_provider_currency")
        amount = raw.get("amount")
        if type(amount) is not (str if fixture else Number):
            raise fail()
        units = CURRENCIES[currency][1]
        try:
            # Reuse the exact ledger input policy; no exponent, rounding or float round-trip.
            native = parse_amount(str(amount), units)
            signed = amount_string(native.copy_negate(), units)
        except ValueError:
            raise fail() from None
        pending = raw.get("pending")
        related = raw.get("pending_transaction_id")
        instant = raw.get("effective_timestamp" if fixture else "datetime")
        if type(pending) is not bool:
            raise fail()
        if instant is not None:
            timestamp(instant)
        result.update(
            pending=pending,
            pending_transaction_id=None if related is None else identifier(related),
            source_amount=str(amount),
            signed_amount=signed,
            currency=currency,
            effective_date=date_only(raw.get("date")),
            effective_timestamp=instant,
            description=label(raw.get("description" if fixture else "name")),
        )
        # Formatting 20 vs 20.00 is not a provider revision.
        digest_fields["source_amount"] = amount_string(native, units)
    result["digest"] = hashlib.sha256(
        canonical({**result, **digest_fields})
    ).hexdigest()
    return result


def read_accounts(data, expires):
    if type(data) is not list or len(data) > 100:
        raise fail()
    ids, accounts = set(), []
    if expires is not None:
        timestamp(expires)
    for row in data:
        if not isinstance(row, dict) or type(row.get("balances")) is not dict:
            raise fail()
        external = identifier(row.get("account_id"))
        if external in ids:
            raise ProviderError("ambiguous", "ambiguous_provider_accounts")
        ids.add(external)
        kind = identifier(row.get("type"))
        currency = row["balances"].get("iso_currency_code")
        if (
            type(currency) is not str
            or currency not in CURRENCIES
            or row["balances"].get("unofficial_currency_code") is not None
        ):
            currency = None
        mask = row.get("mask")
        if mask is not None and (
            type(mask) is not str
            or not re.fullmatch(r"[A-Za-z0-9]{2,4}", mask, re.ASCII)
        ):
            mask = None
        # Do NOT return the arbitrary institution-supplied freeform name; it can contain a number.
        subtype = row.get("subtype")
        safe = (
            subtype if subtype in ("checking", "savings", "cash management") else None
        )
        name = (
            ("Depository " + (safe or "account"))
            if kind == "depository"
            else "Unsupported account"
        )
        accounts.append(
            Account(
                external,
                name,
                mask,
                kind,
                currency,
                kind == "depository" and safe is not None and currency is not None,
                expires,
            )
        )
    return tuple(accounts)
