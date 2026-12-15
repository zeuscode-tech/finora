"""Internal cash-basis reads. No posting, repricing or adjustment is made here."""

import hashlib
import json
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal, localcontext
from uuid import UUID

from django.core import signing
from django.db.models import Count, Q, Sum
from django.utils import timezone
from rest_framework.exceptions import NotFound, PermissionDenied, ValidationError

from apps.accounts.models import FinancialAccount
from apps.accounts.money import amount_string
from apps.accounts.services import Conflict, Stale
from apps.ingestion.models import Transaction

from .financial_engine_facts import batches, settlements, trace_posting
from .financial_engine_metrics import Flows

POLICY = "cash-basis-frozen-flows-v1"
CURRENCY_MODE = "native_and_base_flows"
SALT = "finora.engine.evidence.v1"
NATIVE_REASONS = {"OBSERVATION_MISSING", "VARIANCE", "REVIEW_REQUIRED", "SOURCE_GAP", "STALE_EVIDENCE"}


@dataclass(frozen=True)
class NativeTotals:
    opening: Decimal
    inflows: Decimal
    outflows: Decimal  # positive magnitude; NOT the legacy ledger's signed outflows
    net: Decimal
    expected_closing: Decimal
    count: int  # movements within [start, end)


def native_totals(account, start, end, *, known_at=None):
    """Stock plus signed posted facts. The caller validates opening range and locks scope.

    A later void does not remove the original; its independently dated reversal
    is just another movement. A creation-time filter alone does not constitute
    reproducible historical evidence; only pinned checks support that read.
    """
    if timezone.is_naive(start) or timezone.is_naive(end) or start >= end:
        raise ValueError("Expected an aware, increasing [start, end) interval.")
    movements = Transaction.objects.filter(
        organization_id=account.organization_id,
        account=account,
        status__in=("posted", "voided"),
        effective_at__lt=end,
    )
    if known_at is not None:
        if timezone.is_naive(known_at) or known_at < end or account.opening.created_at > known_at:
            raise ValueError("The cutoff and opening stock must be known.")
        movements = movements.filter(created_at__lte=known_at)
    period = Q(effective_at__gte=start)
    amounts = movements.aggregate(
        prior=Sum("amount", filter=Q(effective_at__lt=start)),
        receipts=Sum("amount", filter=period & Q(amount__gt=0)),
        payments=Sum("amount", filter=period & Q(amount__lt=0)),
        count=Count("pk", filter=period),
    )
    # NUMERIC(24,8) limits individual cells, not SQL sums. A PostgreSQL
    # bigint row count adds at most 19 integer places to an aggregate.
    with localcontext() as ctx:
        ctx.prec = 90
        opening = account.opening.amount + (amounts["prior"] or Decimal(0))
        income = amounts["receipts"] or Decimal(0)
        paid = -(amounts["payments"] or Decimal(0))
        net = income - paid
        return NativeTotals(opening, income, paid, net, opening + net, amounts["count"])


def _instant(value):
    if not isinstance(value, datetime) or timezone.is_naive(value):
        raise ValidationError("Supply an aware economic or knowledge instant.")
    return value.astimezone(UTC)


def _ids(items):
    if not isinstance(items, (set, tuple, list)) or not 1 <= len(items) <= 50:
        raise ValidationError("Select 1–50 distinct IDs.")
    try:
        ids = {UUID(str(item)) for item in items}
    except ValueError:
        raise ValidationError("Invalid scope ID.") from None
    if len(ids) != len(items):
        raise ValidationError("Duplicate scope ID.")
    return ids


def _canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode() + b"\n"


class Trace:
    """Digest the whole ordered stream. Keep only one signed, revision-bound page."""

    def __init__(self, cursor, limit, user_id):
        self.salt = SALT + ":" + str(user_id)
        if type(limit) is not int or not 1 <= limit <= 50:
            raise ValidationError("Use a page size of 1–50.")
        self.offset = self.count = 0
        self.items = []
        self.limit = limit
        self.expected = None
        self.digest = hashlib.sha256()
        if cursor is not None:
            try:
                if not isinstance(cursor, str) or len(cursor) > 1000:
                    raise ValueError
                page = signing.loads(cursor, salt=self.salt)
                self.offset, self.expected = page["offset"], page["fingerprint"]
            except (TypeError, KeyError, ValueError, signing.BadSignature):
                raise ValidationError("Invalid flow evidence cursor.") from None

    def add(self, event):
        self.digest.update(_canonical(event))
        if self.offset <= self.count < self.offset + self.limit:
            self.items.append(event)
        self.count += 1

    def finish(self, summary):
        self.digest.update(_canonical(summary))
        fingerprint = self.digest.hexdigest()
        if self.expected and fingerprint != self.expected:
            raise Stale("Scope or financial evidence changed; restart from the first page.")
        after = self.offset + len(self.items)
        cursor = (
            signing.dumps({"fingerprint": fingerprint, "offset": after}, salt=self.salt)
            if after < self.count
            else None
        )
        return {
            "fingerprint": fingerprint,
            "trace": self.items,
            "trace_count": self.count,
            "next_cursor": cursor,
        }


def _opinion(check, pinned):
    if check is None:
        return None, {"SOURCE_GAP", "OBSERVATION_MISSING", "REVIEW_REQUIRED"}
    from . import reconciliation

    result = (
        reconciliation.historical_projection(check)
        if pinned
        else reconciliation.projection(check, current=True)
    )
    flags = set()
    if result["coverage"] != "attested":
        flags.add("SOURCE_GAP")
    if result["variance"] is None:
        flags.add("OBSERVATION_MISSING")
    elif Decimal(result["variance"]):
        flags.add("VARIANCE")
    if not result["reviewed"] or result["status"] != "reconciled":
        flags.add("REVIEW_REQUIRED")
    if result["stale"]:
        # A past difference is not a fresh comparison with today's facts.
        flags.discard("VARIANCE")
        flags.add("STALE_EVIDENCE")
    if result["report_stale"]:
        flags.add("REPORT_EVIDENCE_CHANGED")
    opinion = {
        key: result[key]
        for key in (
            "id",
            "fingerprint",
            "status",
            "coverage",
            "observed_closing",
            "variance",
            "reviewed",
            "stale",
            "report_stale",
        )
    }
    return opinion, flags


def _account(
    account, begin, end, check, pinned, known, scope_ids, report_start, base, native, flows, trace
):
    pin = check if pinned else None
    if pin:
        from .reconciliation import verify

        if not verify(pin):
            raise Conflict("Saved evidence cannot be verified.")
    totals = pin or native_totals(account, begin, end)
    opinion, flags = _opinion(check, pinned)
    if not pinned:
        from apps.integration.provider_coverage import evidence
        provider = evidence(account, begin, end)
        if provider and (provider["blocking"] or not opinion or opinion["coverage"]!="attested" or opinion["stale"]):
            flags.update(provider["reason_codes"])
            flags.update(("PROVIDER_GAP","SOURCE_GAP"))
    issues = Counter()
    received = paid = Decimal(0)
    count = 0
    # Preserve the v1 trace/fingerprint exactly for legacy and historical reads.
    # The current-report collector additionally freezes reviewed category labels.
    add_posting = getattr(trace, "add_report_posting", None) if not pinned else None
    for facts, parts, valuations, transfers, refunds in batches(
        account, begin, end, pin, category_context=bool(add_posting)
    ):
        for fact in facts:
            tx = fact.posting
            if fact.snapshot_id and fact.snapshot_id not in valuations:
                raise Conflict("Pinned valuation unavailable.")
            result = trace_posting(
                fact,
                parts[tx.id],
                valuations.get(fact.snapshot_id),
                transfers.get(tx.id),
                refunds.get(tx.id),
                account,
                scope_ids,
                report_start,
                end,
                base,
                native,
                flows,
            )
            if add_posting is not None:
                add_posting(result, parts[tx.id])
            else:
                trace.add(result)
            count += 1
            if tx.amount > 0:
                received += tx.amount
            else:
                paid -= tx.amount
            issues.update(result["issues"])
        for allocation in settlements(
            account, [f.posting.id for f in facts], known, report_context=bool(add_posting)
        ):
            trace.add(allocation)
    if (
        received != totals.inflows
        or paid != totals.outflows
        or totals.net != received - paid
        or totals.expected_closing != totals.opening + totals.net
        or count != (pin.posting_count if pin else totals.count)
    ):
        raise Conflict("Cannot reconstruct this account period from its evidence.")
    flags.update(issues)
    units = account.currency.minor_units
    return {
        "account_id": str(account.pk),
        "currency": account.currency_id,
        "opening_id": str(account.opening.pk),
        "applicable_from": begin.isoformat(),
        "opening_timezone": account.opening_timezone,
        "opening": amount_string(totals.opening, units),
        "inflows": amount_string(received, units),
        "outflows": amount_string(paid, units),
        "net": amount_string(totals.net, units),
        "closing": amount_string(totals.expected_closing, units),
        "count": count,
        "check": opinion,
        "issues": sorted(flags),
        "affected_postings": dict(issues),
        "reconciliation_complete": not bool(flags & NATIVE_REASONS),
    }


def _prepare_pins(org, account_ids, check_ids, known_at):
    if check_ids is None:
        if known_at is not None:
            raise ValidationError("Historical knowledge requires explicit saved checks.")
        return {}, timezone.now(), org.timezone, org.data_revision
    from .models import Reconciliation

    ids = _ids(check_ids)
    rows = list(Reconciliation.objects.filter(organization=org, account_id__in=account_ids, pk__in=ids))
    if len(rows) != len(ids):
        raise NotFound("Saved checks unavailable.")
    pins = {row.account_id: row for row in rows}
    anchor = rows[0]
    if (
        len(pins) != len(rows)
        or set(pins) != account_ids
        or len({(r.known_at, r.timezone_name, r.data_revision) for r in rows}) != 1
        or (known_at is not None and _instant(known_at) != anchor.known_at)
    ):
        raise Conflict("Historical scope unavailable: require one coherent saved knowledge instant.")
    return pins, anchor.known_at, anchor.timezone_name, anchor.data_revision


def read(
    user,
    org_id,
    *,
    account_ids,
    start,
    end,
    check_ids=None,
    known_at=None,
    currency_mode=CURRENCY_MODE,
    policy=POLICY,
    cursor=None,
    limit=50,
):
    """Private v1 read; no dashboard, no consolidated stocks and no revaluation.

    Current: one MVCC view. Pinned: use only explicitly captured check revisions.
    A free-form prior timestamp cannot identify the facts visible at commit time.
    Only captured history with a common knowledge instant is supported.
    """
    if policy != POLICY or currency_mode != CURRENCY_MODE:
        raise ValidationError("Unknown policy or currency mode.")
    ids = _ids(account_ids)
    start, end = _instant(start), _instant(end)
    if start >= end or end > timezone.now():
        raise ValidationError("Use an increasing, nonfuture [start, end) interval.")
    if not user.verified_at:
        raise PermissionDenied("A verified account is required.")
    trace = Trace(cursor, limit, user.pk)
    # Reconciliation itself uses native_totals for saved and verified checks.
    from .reconciliation import read_scope

    with read_scope(user, org_id) as org, localcontext() as ctx:
        ctx.prec = 90
        accounts = list(
            FinancialAccount.objects.filter(
                organization=org,
                id__in=ids,
            )
            .select_related("currency", "opening")
            .order_by("pk")
        )
        if len(accounts) != len(ids):
            raise NotFound("Account unavailable.")
        pins, known, zone, revision = _prepare_pins(org, ids, check_ids, known_at)
        result = _compute(org, accounts, ids, start, end, known, pins, trace)
        result["scope"] = {
            "organization_id": str(org.pk),
            "account_ids": sorted(map(str, ids)),
            "start": start.isoformat(),
            "end_exclusive": end.isoformat(),
            "timezone": zone,
            "policy": policy,
            "currency_mode": currency_mode,
            "data_revision": revision,
            "mode": "pinned" if pins else "current",
        }
        # Current observation time is not an input to the algorithm. The digest
        # binds the exact facts/version instead of expiring every microsecond.
        if pins:
            result["scope"]["known_at"] = known.isoformat()
        result.update(trace.finish(result))
        result["scope"]["known_at"] = known.isoformat()
        return result


def _compute(org, accounts, ids, start, end, known, pins, trace):
    from .models import Reconciliation
    from .reconciliation_time import boundary

    base = org.base_currency
    flows = Flows(base.minor_units)
    rows, native = [], {}
    issues = defaultdict(set)
    stocks = defaultdict(Decimal)
    entered = defaultdict(Decimal)
    for account in accounts:
        code = account.currency_id
        opened = boundary(account.opened_at.isoformat(), account.opening_timezone, "opening_on")
        if opened >= end:
            if pins:
                raise Conflict("Account not yet open in saved scope.")
            rows.append({"account_id": str(account.pk), "currency": code, "applicable_from": None})
            continue
        begin = max(start, opened)
        checks = Reconciliation.objects.filter(
            organization=org, account=account, period_start=begin, period_end=end
        )
        check = pins.get(account.pk) if pins else checks.order_by("-revision").first()
        if pins and (check.period_start != begin or check.period_end != end):
            raise Conflict("Saved check belongs to a different economic interval.")
        native.setdefault(code, Flows(account.currency.minor_units))
        row = _account(
            account, begin, end, check, bool(pins), known, ids, start, base, native[code], flows, trace
        )
        row["opened_during_period"] = opened > start
        rows.append(row)
        issues[code].update(row["issues"])
        if opened > start:
            entered[code] += Decimal(row["opening"])
        else:
            stocks[code] += Decimal(row["opening"])

    native_groups = {}
    for code, group in native.items():
        summary = group.summary(complete=not issues[code])
        native_groups[code] = summary | {
            "opening": amount_string(stocks[code], group.units),
            "stock_entered": amount_string(entered[code], group.units),
            "closing": amount_string(
                stocks[code] + entered[code] + Decimal(summary["net"]), group.units
            ),
            "reconciliation_complete": not bool(issues[code] & NATIVE_REASONS),
        }

    if not native:
        return {
            "accounts": rows,
            "native": {},
            "base_flow": None,
            "status": "incomplete",
            "issues": ["NO_APPLICABLE_ACCOUNT"],
        }
    flags = set().union(*issues.values())
    base_flow = flows.summary(complete=not flags)
    base_flow["currency"] = base.pk
    base_flow["translation_effect"] = (
        None if flags & {"TRANSFER_UNMATCHED", "TRANSFER_FX_UNAVAILABLE"} else base_flow["internal_net"]
    )
    return {
        "accounts": rows,
        "native": native_groups,
        "base_flow": base_flow,
        "status": "unreconciled" if "VARIANCE" in flags else ("incomplete" if flags else "complete"),
        "issues": sorted(flags),
    }
