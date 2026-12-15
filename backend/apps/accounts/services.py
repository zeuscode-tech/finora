"""Transactions/authorization first; observed and opening stocks are never postings."""

from datetime import date, datetime, timedelta, timezone as dt_tz
import uuid
import hashlib
import json
import re
from zoneinfo import ZoneInfo

from django.db import transaction
from django.db.models import Q, F, OuterRef, Subquery, Sum
from django.utils import timezone
from rest_framework.exceptions import (
    APIException,
    NotFound,
    PermissionDenied,
    ValidationError,
)

from apps.audit.services import append
from apps.fx.models import Currency
from apps.organizations.services import locked_org, membership
from .models import (
    FinancialAccount as Account,
    OpeningBalance,
    AccountBalanceSnapshot as Snapshot,
    WriteReceipt,
    TYPES,
    SOURCES,
    STATES,
)
from .money import amount_string, parse_amount


class Conflict(APIException):
    status_code, default_code = 409, "conflict"


class Stale(APIException):
    status_code, default_code = 412, "stale_revision"


def fields(data, allowed, required=()):
    if (
        not isinstance(data, dict)
        or set(data) - set(allowed)
        or set(required) - set(data)
    ):
        raise ValidationError("Missing or unsupported field.")


def choice(data, key, options):
    value = data.get(key)
    if value not in options:
        raise ValidationError({key: "Unsupported value."})
    return value


def localdate(raw, key):
    if not isinstance(raw, str) or not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", raw):
        raise ValidationError({key: "Expected YYYY-MM-DD."})
    try:
        return date.fromisoformat(raw)
    except ValueError:
        raise ValidationError({key: "Invalid date."})


def timestamp(raw):
    # Explicit offset and <= microsecond precision, no truncation or ambiguous local time.
    if not isinstance(raw, str) or not re.fullmatch(
        r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]{1,6})?(?:Z|[+-][0-9]{2}:[0-9]{2})",
        raw,
    ):
        raise ValidationError({"as_of": "Expected RFC3339 timestamp with timezone."})
    try:
        return datetime.fromisoformat(raw).astimezone(dt_tz.utc)
    except (ValueError, OverflowError):
        raise ValidationError({"as_of": "Invalid timestamp."})


def name_for(raw):
    if (
        not isinstance(raw, str)
        or not 1 <= len(raw.strip()) <= 160
        or any(ord(c) < 32 for c in raw)
    ):
        raise ValidationError({"name": "Use 1–160 visible characters."})
    return raw.strip()


def currency_for(code):
    if not isinstance(code, str) or not re.fullmatch(r"[A-Z]{3}", code):
        raise ValidationError({"currency": "Invalid ISO currency code."})
    currency = (
        Currency.objects.select_for_update().filter(pk=code, enabled=True).first()
    )
    if currency is None:
        raise ValidationError({"currency": "Currency not enabled."})
    return currency


def amount_for(value, currency, account_type, key):
    try:
        return parse_amount(
            value, currency.minor_units, allow_negative=account_type != "cash"
        )
    except ValueError as exc:
        raise ValidationError({key: str(exc)})


def writer(user, org_id):
    org = locked_org(org_id)
    m = membership(user, org.id)
    if not user.verified_at or m.role not in ("owner", "editor"):
        raise PermissionDenied("Verified Owner or Editor required.")
    return org


def evidence(row):
    return {
        "id": str(row.id),
        "account_id": str(row.account_id),
        "as_of": row.as_of.isoformat(),
        "amount": amount_string(row.amount, row.currency.minor_units),
        "currency": row.currency_id,
        "source_kind": row.source_kind,
        "version": row.version,
    }


def account_query(org_id):
    latest = Snapshot.objects.filter(
        organization_id=org_id, account_id=OuterRef("pk")
    ).order_by("-as_of", "-version", "-id")
    return (
        Account.objects.filter(organization_id=org_id)
        .select_related("currency", "opening", "organization")
        .annotate(
            observed_on=Subquery(latest.values("as_of")[:1]),
            observed_amount=Subquery(latest.values("amount")[:1]),
        )
    )


def account_data(a, at=None):
    from apps.finance.services import ledger

    units = a.currency.minor_units
    observed = (
        None
        if a.observed_on is None
        else {
            "as_of": a.observed_on.isoformat(),
            "amount": amount_string(a.observed_amount, units),
            "currency": a.currency_id,
        }
    )
    return {
        "id": str(a.id),
        "name": a.name,
        "type": a.type,
        "currency": a.currency_id,
        "state": a.state,
        "opening_balance": {
            "amount": amount_string(a.opening.amount, units),
            "currency": a.currency_id,
        },
        "opening_on": a.opened_at.isoformat(),
        "source_kind": a.source_kind,
        "revision": a.revision,
        "observed_balance": observed,
        "ledger_balance": ledger(a, at),
        "reconciliation_status": "not_assessed",
    }


def get_account(org_id, pk):
    a = account_query(org_id).filter(pk=pk).first()
    if a is None:
        raise NotFound("Account not found.")
    return a


def detail(user, org_id, pk, query=None):
    membership(user, org_id)
    if query and set(query) - {"as_of"}:
        raise ValidationError("Unknown account filter.")
    data = account_data(
        get_account(org_id, pk),
        timestamp(query["as_of"]) if query and "as_of" in query else None,
    )
    # Current redacted lineage, separate from the requested ledger cutoff.
    from apps.integration.models import ExternalAccount

    mapping = ExternalAccount.objects.filter(
        organization_id=org_id, connection__organization_id=org_id,
        financial_account_id=pk, active=True, supported=True,
    ).values("pk", "connection_id").first()
    data["provider_mapping"] = (
        {"connection_id": str(mapping["connection_id"]), "external_account_id": str(mapping["pk"])}
        if mapping else None
    )
    return data


def account_list(user, org_id, query):
    org = membership(user, org_id).organization
    if set(query) - {"q", "type", "currency", "state", "cursor", "limit"}:
        raise ValidationError("Unknown filter.")
    q = account_query(org_id)
    for k, options in (("type", TYPES), ("state", STATES)):
        if k in query:
            q = q.filter(**{k: choice(query, k, options)})
    if "currency" in query:
        if not Currency.objects.filter(pk=query["currency"]).exists():
            raise ValidationError({"currency": "Unknown currency."})
        q = q.filter(currency_id=query["currency"])
    if "q" in query:
        if len(query["q"]) > 160:
            raise ValidationError({"q": "Search is too long."})
        q = q.filter(name__icontains=query["q"])
    totals = [
        {
            "currency": v["currency_id"],
            "amount": amount_string(v["total"], v["currency__minor_units"]),
        }
        for v in q.order_by()
        .values("currency_id", "currency__minor_units")
        .annotate(total=Sum("opening__amount"))
        .order_by("currency_id")
    ]
    from apps.ingestion.models import Transaction
    from .money import add_native
    from decimal import Decimal

    # Aggregate movements independently of opening rows to avoid join multiplication.
    flows = {
        r["currency_id"]: r["total"]
        for r in Transaction.objects.filter(
            organization_id=org_id,
            account_id__in=q.values("pk"),
            status__in=["posted", "voided"],
            effective_at__lte=timezone.now(),
        )
        .order_by()
        .values("currency_id")
        .annotate(total=Sum("amount"))
    }
    units = {
        r["code"]: r["minor_units"]
        for r in Currency.objects.values("code", "minor_units")
    }
    native = [
        {
            "currency": v["currency"],
            "amount": amount_string(
                add_native(
                    (v["currency"], Decimal(v["amount"])),
                    (v["currency"], flows.get(v["currency"], Decimal(0))),
                )[1],
                units[v["currency"]],
            ),
        }
        for v in totals
    ]
    currencies = list(
        Currency.objects.filter(enabled=True)
        .order_by("code")
        .values("code", "minor_units")
    )
    return q, {
        "opening_totals": totals,
        "ledger_totals": native,
        "currencies": currencies,
        "data_revision": org.data_revision,
    }


def log(org, user, request_id, action, row, before=None, after=None):
    append(
        organization=org,
        actor=user,
        request_id=request_id,
        action=action,
        subject_type=row._meta.model_name,
        subject_id=row.id,
        before=before,
        after=after,
    )


def bump(org):
    type(org).objects.filter(pk=org.pk).update(data_revision=F("data_revision") + 1)


def receipt(org, user, endpoint, key, payload, perform):
    if (
        not isinstance(key, str)
        or not 16 <= len(key) <= 128
        or not key.isascii()
        or not key.isprintable()
    ):
        raise ValidationError(
            {"Idempotency-Key": "Provide a 16–128 character ASCII key."}
        )
    scope = dict(
        organization=org,
        actor=user,
        endpoint=endpoint,
        key_hash=hashlib.sha256(key.encode()).hexdigest(),
    )
    digest = hashlib.sha256(
        json.dumps(
            payload, sort_keys=True, separators=(",", ":"), allow_nan=False
        ).encode()
    ).hexdigest()
    old = WriteReceipt.objects.filter(**scope).first()
    now = timezone.now()
    if old is not None and old.expires_at > now:
        if old.payload_hash != digest:
            raise Conflict("Key already used for different input.")
        return old.response
    if old is not None:
        old.delete()
    result = perform()
    WriteReceipt.objects.create(
        **scope,
        payload_hash=digest,
        response=result,
        expires_at=now + timedelta(hours=24),
    )
    return result


@transaction.atomic
def create(user, org_id, data, key, request_id):
    org = writer(user, org_id)
    fields(
        data,
        {"name", "type", "currency", "opening_balance", "opening_on", "source_kind"},
        {"name", "type", "currency", "opening_balance", "opening_on"},
    )
    name = name_for(data["name"])
    typ = choice(data, "type", TYPES)
    currency = currency_for(data["currency"])
    source = choice(
        {"source_kind": data.get("source_kind", "manual")}, "source_kind", SOURCES
    )
    opening_day = localdate(data["opening_on"], "opening_on")
    if opening_day > timezone.now().astimezone(ZoneInfo(org.timezone)).date():
        raise ValidationError({"opening_on": "Opening date cannot be in the future."})
    amount = amount_for(data["opening_balance"], currency, typ, "opening_balance")
    payload = {
        "name": name,
        "type": typ,
        "currency": currency.code,
        "source_kind": source,
        "opening_on": opening_day.isoformat(),
        "opening_balance": amount_string(amount, currency.minor_units),
    }

    def perform():
        from apps.billing.quota import check_growth
        check_growth(org, "active_accounts", Account.objects.filter(organization=org, state="active").count())
        acc = Account.objects.create(
            organization=org,
            name=name,
            type=typ,
            currency=currency,
            source_kind=source,
            opened_at=opening_day,
        )
        row = OpeningBalance.objects.create(
            organization=org,
            account=acc,
            effective_on=opening_day,
            currency=currency,
            amount=amount,
            recorded_by=user,
        )
        log(
            org,
            user,
            request_id,
            "account.created",
            acc,
            after={
                "id": str(acc.id),
                "name": name,
                "type": typ,
                "currency": currency.code,
                "source_kind": source,
            },
        )
        log(org, user, request_id, "opening_balance.created", row, after=payload)
        bump(org)
        return account_data(get_account(org_id, acc.id))

    result = receipt(org, user, "accounts", key, payload, perform)
    if result.get("ledger_balance") is None:
        return account_data(get_account(org_id, result["id"]))
    return result


@transaction.atomic
def edit(user, org_id, pk, data, etag, request_id):
    org = writer(user, org_id)
    acc = get_account(org_id, pk)
    if etag != f'"{acc.revision}"':
        raise Stale("Refresh the account and retry with its current ETag.")
    fields(data, {"name", "state"})
    if not data:
        raise ValidationError("Include a name or state.")
    if acc.state == "archived":
        raise Conflict("Archived accounts are read-only.")
    before = {"name": acc.name, "state": acc.state}
    if "name" in data:
        acc.name = name_for(data["name"])
    if "state" in data:
        acc.state = choice(data, "state", STATES)
    after = {"name": acc.name, "state": acc.state}
    if before != after:
        acc.revision += 1
        acc.save(update_fields=["name", "state", "revision", "updated_at"])
        if before["name"] != acc.name:
            log(
                org,
                user,
                request_id,
                "account.updated",
                acc,
                before=before,
                after=after,
            )
        if before["state"] != acc.state:
            log(
                org,
                user,
                request_id,
                "account.archived",
                acc,
                before=before,
                after=after,
            )
        bump(org)
    return account_data(acc)


def snapshot_list(user, org_id, pk, query):
    org = membership(user, org_id).organization
    get_account(org_id, pk)
    if set(query) - {"from", "to_exclusive", "cursor", "limit"}:
        raise ValidationError("Unknown filter.")
    q = Snapshot.objects.filter(organization=org, account_id=pk).select_related(
        "currency"
    )
    tz = ZoneInfo(org.timezone)
    limits = {}
    for k, op in (("from", "gte"), ("to_exclusive", "lt")):
        if k in query:
            day = localdate(query[k], k)
            limits[k] = day
            q = q.filter(
                **{
                    f"as_of__{op}": datetime.combine(
                        day, datetime.min.time(), tzinfo=tz
                    )
                }
            )
    if len(limits) == 2 and limits["from"] >= limits["to_exclusive"]:
        raise ValidationError("End must follow start.")
    try:
        limit = int(query.get("limit", 50))
        if not 1 <= limit <= 100:
            raise ValueError
        if query.get("cursor"):
            raw, pk = query["cursor"].rsplit("|", 1)
            instant = timestamp(raw)
            pk = uuid.UUID(pk)
            q = q.filter(Q(as_of__lt=instant) | Q(as_of=instant, pk__lt=pk))
    except (ValueError, TypeError, ValidationError):
        raise ValidationError({"cursor": "Invalid observation cursor or limit."})
    rows = list(q.order_by("-as_of", "-id")[: limit + 1])
    meta = (
        {
            "next_cursor": rows[limit - 1].as_of.isoformat()
            + "|"
            + str(rows[limit - 1].pk)
        }
        if len(rows) > limit
        else {}
    )
    return {"items": [evidence(x) for x in rows[:limit]], "meta": meta}


def append_observation(org, user, acc, instant, amount, request_id, *, version=1):
    """Caller holds the organization lock, has validated time, scope and native money.

    A later version also requires the reconciliation decision in this transaction.
    The ordinary observation endpoint remains insert-only at an unoccupied time.
    """
    if acc.state != "active":
        raise Conflict("Archived accounts are read-only.")
    if not acc.currency.enabled:
        raise ValidationError({"currency": "Currency not enabled."})
    payload = {
        "amount": amount_string(amount, acc.currency.minor_units),
        "source_kind": "manual",
        "as_of": instant.isoformat(),
        "version": version,
    }
    row = Snapshot.objects.create(
        organization=org,
        account=acc,
        currency=acc.currency,
        amount=amount,
        as_of=instant,
        version=version,
    )
    log(org, user, request_id, "balance_snapshot.created", row, after=payload)
    Account.objects.filter(pk=acc.pk).update(
        revision=F("revision") + 1, updated_at=timezone.now()
    )
    return row


@transaction.atomic
def record(user, org_id, pk, data, key, request_id):
    org = writer(user, org_id)
    acc = get_account(org_id, pk)
    fields(data, {"amount", "source_kind", "as_of"}, {"amount", "source_kind", "as_of"})
    choice(data, "source_kind", ("manual",))
    amount = amount_for(data["amount"], acc.currency, acc.type, "amount")
    instant = timestamp(data["as_of"])
    if (
        instant.astimezone(ZoneInfo(org.timezone)).date() < acc.opened_at
        or instant > timezone.now()
    ):
        raise ValidationError(
            {"as_of": "Must be on/after opening and not in the future."}
        )
    payload = {
        "amount": amount_string(amount, acc.currency.minor_units),
        "source_kind": "manual",
        "as_of": instant.isoformat(),
    }

    def perform():
        if acc.state != "active":
            raise Conflict("Archived accounts are read-only.")
        if not acc.currency.enabled:
            raise ValidationError({"currency": "Currency not enabled."})
        if Snapshot.objects.filter(
            organization=org, account=acc, as_of=instant, source_kind="manual"
        ).exists():
            raise Conflict("Observation already exists at this instant.")
        row = append_observation(org, user, acc, instant, amount, request_id)
        bump(org)
        return {"id": str(row.id), "status": "recorded"}

    return receipt(org, user, f"snapshot:{pk}", key, payload, perform)
