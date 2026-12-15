"""Stage 06: one current consistent financial view, with optional evidence streaming.

The sole public Python entry point is project(user, ...). project_in_scope is
an integration boundary for a backend caller *already* authorized for a tenant
inside a repeatable transaction; a date or org UUID alone grants no such access.
"""

from datetime import UTC, datetime
from decimal import Decimal, localcontext
from zoneinfo import ZoneInfo

from django.db import connection
from django.utils import timezone
from rest_framework.exceptions import NotFound, ValidationError

from apps.accounts.models import FinancialAccount
from apps.accounts.money import amount_string, round_for_reporting
from apps.ingestion.models import Transaction
from apps.organizations.services import membership
from . import financial_engine as engine, report_commitments
from .report_facts import Evidence, Trace
from .report_period import DAY, Window, midnight, normalize

VERSION = "reporting-v1"
MAX_PROJECTION_BYTES = 4 * 1024 * 1024


def _accounts(org, selected, kind):
    if kind == "obligations":
        return [], [], False, "organization"
    rows = (
        FinancialAccount.objects.filter(organization=org)
        .select_related("currency", "organization", "opening")
        .order_by("pk")
    )
    options = list(rows[:51])
    more = len(options) > 50
    options = options[:50]
    if selected:
        accounts = list(rows.filter(pk__in=selected))
        if len(accounts) != len(selected):
            raise NotFound("Account not found in the current workspace.")
        mode = "selected"
        # Keep selected accounts available even if the full picker needs pagination.
        lookup = {a.pk: a for a in [*accounts, *options]}
        options = list(lookup.values())[:50]
    elif more:
        accounts, mode = [], "selection_required"
    else:
        accounts, mode = options, "all"
    return (
        accounts,
        [
            {"id": str(a.pk), "name": a.name, "currency": a.currency_id, "state": a.state}
            for a in options
        ],
        more,
        mode,
    )


def _stocks(accounts, start, end, trace):
    opened = []
    for a in accounts:
        when = midnight(a.opened_at, a.opening_timezone)
        if when >= end:
            continue
        opened.append((a.currency_id, when))
        trace.add(
            {
                "type": "opening_stock",
                "account_id": str(a.pk),
                "opening_id": str(a.opening.pk),
                "currency": a.currency_id,
                "native_amount": amount_string(a.opening.amount, a.currency.minor_units),
                "effective_at": when.isoformat(),
                "timezone": a.opening_timezone,
                "metric_ids": ["stock_entered" if when > start else "opening", "closing"],
            }
        )
        rows = (
            Transaction.objects.filter(
                organization_id=a.organization_id,
                account=a,
                status__in=("posted", "voided"),
                effective_at__lt=start,
            )
            .order_by("pk")
            .values_list(
                "pk", "source_id", "source__source_type", "effective_at", "amount", "reverses_id",
                "source__provider_event_id", "source__provider_event__connection_id",
                "source__provider_event__version", "source__provider_event__effective_date",
                "source__provider_event__effective_timestamp", "source__provider_event__source_utc_offset",
                "source__provider_event__native_minor_units",
            )
        )
        for (pk, source_id, source_type, effective_at, amount, reverses, event_id,
             conn_id, version, day, instant, source_offset, native_units) in rows.iterator(chunk_size=256):
            prior = {"provider_lineage": {
                "event_id": str(event_id), "connection_id": str(conn_id), "version": version,
                "date": day.isoformat() if day else None,
                "source_utc_offset": source_offset or None, "native_minor_units": native_units,
                "precision": "timestamp" if instant else "date_only" if day else "unknown",
            }} if event_id else {}
            trace.add(
                {
                    "type": "prior_posting",
                    **prior,
                    "account_id": str(a.pk),
                    "transaction_id": str(pk),
                    "source_id": str(source_id),
                    "source_type": source_type,
                    "effective_at": effective_at.isoformat(),
                    "currency": a.currency_id,
                    "native_amount": amount_string(amount, a.currency.minor_units),
                    "reverses_id": str(reverses) if reverses else None,
                    "metric_ids": ["opening", "closing"],
                }
            )
    return opened


def _cash(org, accounts, window, known, period, bucket, ev, mode, *, collect):
    ws = list(window.partition(bucket, org.timezone))
    units = {a.currency_id: a.currency.minor_units for a in accounts}
    trace = Trace(ev, period, ws, units, org.base_currency, collect)
    opened = _stocks(accounts, window.start, window.end, trace)
    result = engine._compute(
        org, accounts, {a.pk for a in accounts}, window.start, window.end, known, {}, trace
    )
    if not accounts:
        result["issues"] = [
            "ACCOUNT_SELECTION_REQUIRED" if mode == "selection_required" else "NO_ACCOUNTS"
        ]
    by_id = {str(a.pk): a for a in accounts}
    checks = []
    for row in result["accounts"]:
        a = by_id[row["account_id"]]
        row.update(name=a.name, state=a.state, minor_units=a.currency.minor_units)
        if row["applicable_from"] is None:
            row.update(
                {
                    k: None
                    for k in (
                        "opening",
                        "stock_entered",
                        "inflows",
                        "outflows",
                        "net",
                        "closing",
                        "count",
                        "check",
                        "coverage_detail",
                    )
                }
            )
            continue
        zero = amount_string(Decimal(0), a.currency.minor_units)
        if row["opened_during_period"]:
            row["stock_entered"], row["opening"] = row["opening"], zero
        else:
            row["stock_entered"] = zero
        from .report_coverage import describe

        row["coverage_detail"] = describe(
            a, datetime.fromisoformat(row["applicable_from"]), window.end, row["check"]
        )
        if row["check"]:
            checks.append(row["check"]["id"])
            trace.add(
                {
                    "type": "reconciliation_check",
                    "metric_ids": ["coverage", "reconciliation"],
                    "account_id": str(a.pk),
                    "currency": a.currency_id,
                    "check": row["check"],
                    "coverage_detail": row["coverage_detail"],
                }
            )
    for code, f in result["native"].items():
        f["minor_units"] = units[code]
    if result["base_flow"] is not None:
        result["base_flow"]["minor_units"] = org.base_currency.minor_units
    buckets, categories, activity = trace.breakdown(result, opened) if collect else ([], [], [])
    return result, buckets, categories, activity, checks


def _deltas(current, before, units):
    result = {}
    for key in ("net", "revenue", "expense", "surplus"):

        def val(report):
            flow = report["base_flow"]
            return (
                None
                if flow is None
                else (flow["net"] if key == "net" else flow["operating_known"][key])
            )

        v, p = val(current), val(before)
        reason = None
        if current["status"] != "complete" or before["status"] != "complete":
            reason = "INCOMPLETE_COMPARISON"
        elif v is None or p is None:
            reason = "UNKNOWN_COMPARISON"
        change = None if reason else Decimal(v) - Decimal(p)
        percent = None
        if change is not None:
            if Decimal(p) <= 0:
                reason = "NONPOSITIVE_DENOMINATOR"
            else:
                percent = amount_string(round_for_reporting(change * 100 / Decimal(p), 2), 2)
        result[key] = {
            "amount": None if change is None else amount_string(change, units),
            "percent": percent,
            "reason": reason,
        }
    return result


def _projection(org, kind, query, emit, known):
    q = normalize(kind, query)
    accounts, options, more, mode = _accounts(org, q.get("account_id"), kind)
    as_of = None
    if "as_of" in q:
        from datetime import date

        as_of = date.fromisoformat(q["as_of"])
        if as_of > known.astimezone(ZoneInfo(org.timezone)).date():
            raise ValidationError({"as_of": "As-of date must have begun."})
    dates = q
    if kind == "obligations" and as_of and "from" not in q:
        dates = {"from": as_of.isoformat(), "to_exclusive": (as_of + DAY).isoformat()}
    window = Window.current(dates, known, org.timezone)
    as_of = as_of or (window.right - DAY)
    days = (window.right - window.left).days
    bucket = q.get("bucket", "day" if days <= 31 else "week" if days <= 92 else "month")
    comparison = q.get("comparison", "none")
    ev = Evidence(emit)
    result, buckets, categories, activity, checks = (
        _cash(org, accounts, window, known, "current", bucket, ev, mode, collect=True)
        if kind != "obligations"
        else (
            {"accounts": [], "native": {}, "base_flow": None, "status": "complete", "issues": []},
            [],
            [],
            [],
            [],
        )
    )
    commitments = None
    if kind in ("obligations", "dashboard"):
        commitments = report_commitments.project(
            org, as_of, known, lambda row: ev.write({**row, "period": "current"})
        )
        if kind == "obligations" and commitments["count"] == 0:
            result.update(status="incomplete", issues=["NO_OBLIGATIONS"])
    previous = None
    if comparison == "previous":
        try:
            before = window.previous(org.timezone)
        except (OverflowError, ValidationError):
            previous = {
                "from": None,
                "to_exclusive": None,
                "start": None,
                "end_exclusive": None,
                "status": "incomplete",
                "issues": ["COMPARISON_BOUNDARY_UNAVAILABLE"],
                "native": {},
                "base_flow": None,
                "delta": {},
            }
        else:
            past, _, _, _, _ = _cash(
                org, accounts, before, known, "previous", bucket, ev, mode, collect=False
            )
            previous = {
                **before.wire(),
                "status": past["status"],
                "issues": past["issues"],
                "native": past["native"],
                "base_flow": past["base_flow"],
                "delta": _deltas(result, past, org.base_currency.minor_units),
            }
    scope = {
        "organization_id": str(org.pk),
        "organization_name": org.name,
        "account_ids": sorted(str(a.pk) for a in accounts),
        "account_scope": mode,
        "account_options": options,
        "account_options_truncated": more,
        "timezone": org.timezone,
        **window.wire(),
        "partial_day": window.partial,
        "known_at": known.isoformat(),
        "data_revision": org.data_revision,
        "base_currency": org.base_currency_id,
        "base_minor_units": org.base_currency.minor_units,
        "display": q.get("display", "native"),
        "bucket": bucket,
        "comparison": comparison,
        "as_of": as_of.isoformat(),
        "policy": engine.POLICY,
        "currency_mode": engine.CURRENCY_MODE,
        "algorithm": VERSION,
        "check_ids": sorted(checks),
    }
    projection = {
        **result,
        "report_type": kind,
        "scope": scope,
        "buckets": buckets,
        "categories": categories,
        "obligations": commitments,
        "comparison": previous,
        "activity": activity,
        "evidence_count": ev.count,
    }
    if len(engine._canonical(projection)) > MAX_PROJECTION_BYTES:
        raise ValidationError(
            "Report summary exceeds the response limit. Narrow the period or selected accounts."
        )
    projection["fingerprint"] = ev.finish(projection)
    return projection


def _consistent(org, kind, params, emit, anchor):
    now = timezone.now()
    if anchor is not None and (
        not isinstance(anchor, datetime) or timezone.is_naive(anchor) or anchor > now
    ):
        raise ValidationError("Invalid reviewed knowledge anchor.")
    with localcontext() as ctx:
        ctx.prec = 90
        return _projection(org, kind, params, emit, (anchor or now).astimezone(UTC))


def _isolation():
    with connection.cursor() as cur:
        cur.execute("SHOW transaction_isolation")
        return cur.fetchone()[0]


def project_in_scope(org, report_type, params, *, emit=None, anchor=None):
    """Caller must authorize the actor IN this repeatable transaction before calling.

    Never silently assemble money using multiple READ COMMITTED views. For callers
    without a preauthorized stable transaction use project() instead.
    """
    if not connection.in_atomic_block or _isolation() not in ("repeatable read", "serializable"):
        raise RuntimeError("Reporting requires a preauthorized consistent transaction.")
    return _consistent(org, report_type, params, emit, anchor)


def project(user, org_id, report_type, params, *, emit=None, anchor=None):
    """Read only. A signed, actor-bound review token is verified before passing anchor."""
    from .reconciliation import _identity, read_scope

    # Public views normally start one read-only MVCC transaction. Django TestCase
    # and existing READ COMMITTED write services use the established shared org
    # lock. Within an existing RR transaction, never request a write/SHARE lock.
    nested_repeatable = connection.in_atomic_block and _isolation() in (
        "repeatable read",
        "serializable",
    )
    if nested_repeatable:
        org = membership(user, org_id).organization
        _identity(user)
        return _consistent(org, report_type, params, emit, anchor)
    was_nested = connection.in_atomic_block
    with read_scope(user, org_id) as org:
        result = _consistent(org, report_type, params, emit, anchor)
    if not was_nested:
        # The scan needn't make a concurrent revoke wait for a long read.
        membership(user, org_id)
        _identity(user)
    return result
