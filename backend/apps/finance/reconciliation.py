"""Exact half-open reconciliation. There is deliberately no posting/adjustment path.

Writer order: organization, verified membership, account, latest observation,
latest decision, immutable source reads, decision and sealed pins, audit, revision.
Public reads share the organization anchor; historical verification never relies
on querying current classifications, valuations or links.
"""

from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal, localcontext
import hashlib
from zoneinfo import ZoneInfo

from django.db import connection, transaction
from django.db.models import Count, Q, Sum
from django.utils import timezone
from rest_framework.exceptions import NotFound, PermissionDenied, ValidationError

from apps.accounts import services as base
from apps.accounts.models import AccountBalanceSnapshot as Snapshot, FinancialAccount
from apps.accounts.money import amount_string
from apps.organizations.services import membership
from . import rec_coverage, reconciliation_pins as pins
from .financial_engine import NativeTotals, native_totals
from .obligation_reads import authorized_org
from .reconciliation_models import Reconciliation as Check
from .reconciliation_time import period, cutoff
from .services import active, digest, string, uid

POLICY = "native-half-open-v1"
SCOPE = {"account_id", "period_start", "period_end"}
TOTALS = ("opening", "inflows", "outflows", "net", "expected_closing")
CLAIM = "before_exclusive_end"
ZERO = Decimal(0)


def _text(value):
    return str(value) if value is not None else None


def _money(amount, units):
    if amount is None:
        return None
    if not amount.is_finite() or amount.copy_abs() >= Decimal("1e40"):
        raise ValidationError(
            {"aggregate": "Native total exceeds the supported exact range."}
        )
    return amount_string(amount, units)


def _account(org, pk, *, lock=False):
    rows = FinancialAccount.objects.filter(organization=org, pk=uid(pk)).select_related(
        "opening", "currency", "organization"
    )
    if lock:
        rows = rows.select_for_update(of=("self",))
    row = rows.first()
    if row is None:
        raise NotFound("Account not found.")
    return row


def _check(org, pk):
    row = Check.objects.filter(organization=org, pk=uid(pk)).first()
    if row is None:
        raise NotFound("Reconciliation not found.")
    return row


def _candidates(snapshot, units):
    if snapshot is None:
        return []
    return [
        {
            "id": str(snapshot.pk),
            "as_of": snapshot.as_of.isoformat(),
            "amount": _money(snapshot.amount, units),
            "version": snapshot.version,
        }
    ]


def _summary(account, start, end, zone, totals):
    tz = ZoneInfo(zone)
    units = account.currency.minor_units
    return {
        "account_id": str(account.pk),
        "currency": account.currency_id,
        "minor_units": units,
        "period_start": start.isoformat(),
        "period_end": end.isoformat(),
        "timezone": zone,
        "local_start": start.astimezone(tz).date().isoformat(),
        "local_end": end.astimezone(tz).date().isoformat(),
        "observation_cutoff": cutoff(end).isoformat(),
        "posting_count": totals.count,
        **{k: _money(getattr(totals, k), units) for k in TOTALS},
    }


@dataclass
class _Basis:
    account: FinancialAccount
    start: datetime
    end: datetime
    latest: Check | None
    candidate: Snapshot | None
    totals: NativeTotals
    population: pins.Population
    coverage: dict
    evidence: list

    def candidates(self):
        return _candidates(self.candidate, self.account.currency.minor_units)

    def preview(self):
        body = _summary(
            self.account,
            self.start,
            self.end,
            self.account.organization.timezone,
            self.totals,
        )
        body.update(
            snapshot_candidates=self.candidates(),
            coverage=self.coverage["state"],
            coverage_summary=self.coverage,
            report_reasons=sorted(
                set(self.population.reasons) | set(self.coverage["reason_codes"])
            ),
        )
        # Bind all reviewed facts including latest decision and source availability.
        # An unrelated workspace revision does not change this fingerprint.
        body["fingerprint"] = digest(
            [
                POLICY,
                str(self.account.organization_id),
                str(self.account.opening.id),
                self.account.state,
                self.account.currency.enabled,
                self.latest.fingerprint if self.latest else None,
                self.population.native_digest,
                self.population.report_digest,
                body,
            ]
        )
        return body

    def stale(self, row):
        changed = (
            row.policy_version != POLICY
            or self.latest is None
            or self.latest.id != row.id
            or self.account.organization.timezone != row.timezone_name
            or self.account.state != "active"
            or not self.account.currency.enabled
            or self.candidates() != row.snapshot_candidates
            or self.coverage["fingerprint"] != row.coverage_pin_digest
            or self.population.native_digest != row.native_pin_digest
        )
        return (
            changed,
            changed or self.population.report_digest != row.report_pin_digest,
        )


def _basis(account, start, end, *, lock=False):
    snapshots = Snapshot.objects.filter(
        organization_id=account.organization_id,
        account=account,
        as_of=cutoff(end),
        source_kind="manual",
    ).order_by("-version")
    versions = Check.objects.filter(
        organization_id=account.organization_id,
        account=account,
        period_start=start,
        period_end=end,
    ).order_by("-revision")
    if lock:
        snapshots = snapshots.select_for_update()
        versions = versions.select_for_update()
    candidate = snapshots.first()
    latest = versions.first()
    totals = native_totals(account, start, end)
    population = pins.population(account, start, end, stage=lock)
    coverage = rec_coverage.assess(account=account, period_start=start, period_end=end)
    evidence = coverage.pop("evidence")
    return _Basis(
        account, start, end, latest, candidate, totals, population, coverage, evidence
    )


def _saved(row, *, compact=False):
    # Do not recalculate old local dates with today's time-zone database.
    body = {
        "id": str(row.id),
        "revision": row.revision,
        "previous_id": _text(row.previous_id),
        "account_id": str(row.account_id),
        "opening_id": str(row.opening_stock_id),
        "currency": row.currency_id,
        "minor_units": row.minor_units,
        "period_start": row.period_start.isoformat(),
        "period_end": row.period_end.isoformat(),
        "local_start": row.local_start.isoformat(),
        "local_end": row.local_end.isoformat(),
        "timezone": row.timezone_name,
        "observation_cutoff": cutoff(row.period_end).isoformat(),
        **{
            k: _money(getattr(row, k), row.minor_units)
            for k in (*TOTALS, "observed_closing", "variance")
        },
        "posting_count": row.posting_count,
        "evidence_count": row.evidence_count,
        "snapshot_id": _text(row.snapshot_id),
        "arithmetic": row.arithmetic,
        "coverage": row.coverage,
        "status": row.status,
        "state": row.status,
        "reviewed": row.operation == "review",
        "reason": row.reason,
        "reason_codes": row.reason_codes,
        "report_reasons": row.report_reasons,
        "actor_id": str(row.actor_id),
        "known_at": row.known_at.isoformat(),
        "policy_version": row.policy_version,
        "data_revision": row.data_revision,
        "account_revision": row.account_revision,
    }
    body["opening_amount"] = body["opening"]
    if not compact:
        body.update(
            snapshot_candidates=row.snapshot_candidates,
            coverage_summary=row.coverage_summary,
        )
    return body


def _fingerprint(row):
    return digest(
        [
            str(row.organization_id),
            row.operation,
            row.boundary_claim,
            row.key_hash,
            row.payload_digest,
            row.native_pin_digest,
            row.report_pin_digest,
            row.coverage_pin_digest,
            _saved(row),
        ]
    )


def verify(row):
    """Independent historical verification: recompute from sealed pins plus immutable stock.

    No current ledger/classification, FX lookup or mutable relationship joins.
    The SHA is a consistency witness, not a signature against a privileged DB owner.
    """
    if (
        row.policy_version != POLICY
        or row.fingerprint != _fingerprint(row)
        or row.coverage_summary.get("fingerprint") != row.coverage_pin_digest
        or not pins.verify_pins(row)
    ):
        return False
    inside = Q(effective_at__gte=row.period_start)
    values = row.evidence.filter(kind="posting").aggregate(
        prior=Sum("amount", filter=Q(effective_at__lt=row.period_start)),
        receipts=Sum("amount", filter=inside & Q(amount__gt=0)),
        payments=Sum("amount", filter=inside & Q(amount__lt=0)),
        count=Count("id", filter=inside),
    )
    with localcontext() as ctx:
        ctx.prec = 90
        opening = row.opening_stock.amount + (values["prior"] or ZERO)
        inflows, outflows = values["receipts"] or ZERO, -(values["payments"] or ZERO)
        closing = opening + inflows - outflows
        observed = row.snapshot.amount if row.snapshot_id else None
        return (
            row.opening == opening
            and row.posting_count == values["count"]
            and row.inflows == inflows
            and row.outflows == outflows
            and row.net == inflows - outflows
            and row.expected_closing == closing
            and row.observed_closing == observed
            and row.variance == (None if observed is None else observed - closing)
        )


def _result(row, stale, report_stale, *, compact=False):
    return dict(
        _saved(row, compact=compact),
        created_at=row.created_at.isoformat(),
        fingerprint=row.fingerprint,
        stale=stale,
        report_stale=report_stale,
    )


def historical_projection(row):
    """As recorded, without asserting the check still represents today's evidence."""
    return _result(row, False, False)


def projection(row, *, current=True):
    """Caller has authorized and pinned the read; compact register is conservative."""
    if not current:
        changed = (
            # Original-file expiry can pass without a write or revision bump.
            # Register reads with source files must open detail to re-evaluate.
            bool(getattr(row, "rec_source_count", True))
            or row.data_revision != row.organization.data_revision
            or row.timezone_name != row.organization.timezone
            or row.policy_version != POLICY
        )
        return _result(row, changed, changed, compact=True)
    account = _account(row.organization_id, row.account_id)
    basis = _basis(account, row.period_start, row.period_end)
    return _result(row, *basis.stale(row))


def evidence_data(pin):
    return {
        "position": pin.position,
        "kind": pin.kind,
        "transaction_id": _text(pin.transaction_id),
        "source_id": _text(pin.source_id),
        "fx_snapshot_id": _text(pin.fx_snapshot_id),
        "classification_revision": pin.classification_revision,
        "effective_at": pin.effective_at.isoformat() if pin.effective_at else None,
        "amount": _money(pin.amount, pin.reconciliation.minor_units),
        "details": pin.details,
    }


@contextmanager
def read_scope(user, org_id):
    # No tenant write lock while scanning a large period. Nested services may
    # already have read under READ COMMITTED: take the usual shared anchor there.
    nested = connection.in_atomic_block
    with transaction.atomic():
        if nested:
            org = authorized_org(user, org_id)
        else:
            with connection.cursor() as db:
                db.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
            org = membership(user, org_id).organization
        _identity(user)
        yield org


def detail(user, org_id, pk):
    with read_scope(user, org_id) as org:
        return projection(_check(org, pk))


def preview(user, org_id, query):
    with read_scope(user, org_id) as org:
        if hasattr(query, "getlist") and any(len(query.getlist(k)) != 1 for k in query):
            raise ValidationError("Repeated period argument.")
        base.fields(query, SCOPE, SCOPE)
        account = _account(org, query["account_id"])
        start, end = period(account, query["period_start"], query["period_end"])
        return _basis(account, start, end).preview()


def _identity(user):
    if not user._meta.model.objects.filter(
        pk=user.pk, is_active=True, verified_at__isnull=False
    ).exists():
        raise PermissionDenied("An active verified identity is required.")


def _request(user, org_id, operation, pk, data, key, etag):
    org = base.writer(user, org_id)
    _identity(user)
    if (
        not isinstance(key, str)
        or not 16 <= len(key) <= 128
        or not key.isascii()
        or not key.isprintable()
    ):
        raise ValidationError(
            {"Idempotency-Key": "Provide a 16–128 character ASCII key."}
        )
    identity = dict(
        organization=org,
        actor=user,
        operation=operation,
        key_hash=hashlib.sha256(key.encode()).hexdigest(),
    )
    payload = digest([_text(pk), data, etag])
    old = Check.objects.filter(**identity).first()
    if old and old.payload_digest != payload:
        raise base.Conflict("Key already used for a different reconciliation decision.")
    return identity | {"payload_digest": payload}, old


def _match(etag, fingerprint):
    if etag != f'"{fingerprint}"':
        raise base.Stale(
            "Evidence changed. Refresh and explicitly review it before confirming."
        )


def _provenance(data, account):
    selected, correction = data.get("snapshot_id"), data.get("corrects_snapshot_id")
    if "snapshot_id" in data and "corrects_snapshot_id" in data:
        raise ValidationError("Choose a saved observation or correct it, not both.")
    for field in ("snapshot_id", "corrects_snapshot_id"):
        if field in data:
            pk = uid(data[field])
            if not Snapshot.objects.filter(
                pk=pk, organization_id=account.organization_id, account=account
            ).exists():
                raise NotFound("Observation not found.")
    if data["observed_closing"] is None and not selected:
        if set(data) & {"boundary_claim", "reason", "corrects_snapshot_id"}:
            raise ValidationError(
                "Missing observations carry neither amount nor source assertion."
            )
        return None, ""
    if data.get("boundary_claim") != CLAIM:
        raise ValidationError(
            {
                "boundary_claim": "Confirm the independently observed balance immediately before the exclusive end."
            }
        )
    reason = string(data.get("reason"), "reason")
    amount = data["observed_closing"]
    if amount is not None:
        amount = base.amount_for(
            amount, account.currency, account.type, "observed_closing"
        )
    return amount, reason


def _observe(basis, user, org, data, amount, reason, request_id):
    if not reason:
        return None
    current = basis.candidate
    if "snapshot_id" in data:
        if current is None or uid(data["snapshot_id"]) != current.id:
            raise ValidationError(
                {
                    "snapshot_id": "Select the current observation at the precise closing cutoff."
                }
            )
        if amount is not None and current.amount != amount:
            raise ValidationError(
                {"observed_closing": "Observation amount does not match its evidence."}
            )
        return current
    if "corrects_snapshot_id" in data:
        if not current or current.id != uid(data["corrects_snapshot_id"]):
            raise base.Stale(
                "The observation to correct is not current at this cutoff."
            )
        if current.amount == amount:
            raise ValidationError(
                "The amount is unchanged. Select the existing observation."
            )
    elif current:
        raise base.Conflict(
            "An observation exists. Select it or explicitly correct the current version."
        )
    with connection.cursor() as cursor:
        cursor.execute("SET CONSTRAINTS fin57_obs_decision DEFERRED")
    basis.candidate = base.append_observation(
        org,
        user,
        basis.account,
        cutoff(basis.end),
        amount,
        request_id,
        version=current.version + 1 if current else 1,
    )
    basis.account.revision += 1
    return basis.candidate


def _save(identity, basis, selected, reason, request_id):
    org, account = identity["organization"], basis.account
    previous = basis.latest
    totals = basis.totals
    is_review = identity["operation"] == "review"
    amount = selected.amount if selected else None
    with localcontext() as ctx:
        ctx.prec = 90
        variance = None if amount is None else amount - totals.expected_closing
    arithmetic = (
        "unknown" if variance is None else ("variance" if variance else "matched")
    )
    status = (
        "unreconciled" if variance else ("reconciled" if is_review else "incomplete")
    )
    reasons = set(basis.coverage["reason_codes"])
    if amount is None:
        reasons.add("OBSERVATION_MISSING")
    elif variance:
        reasons.add("VARIANCE")
    elif not is_review:
        reasons.add("REVIEW_REQUIRED")
    tz = ZoneInfo(org.timezone)
    row = Check(
        **identity,
        account=account,
        currency_id=account.currency_id,
        opening_stock_id=account.opening.id,
        minor_units=account.currency.minor_units,
        period_start=basis.start,
        period_end=basis.end,
        timezone_name=org.timezone,
        local_start=basis.start.astimezone(tz).date(),
        local_end=basis.end.astimezone(tz).date(),
        **{k: getattr(totals, k) for k in TOTALS},
        snapshot=selected,
        boundary_claim=CLAIM if selected else "",
        snapshot_candidates=basis.candidates(),
        observed_closing=amount,
        variance=variance,
        arithmetic=arithmetic,
        coverage=basis.coverage["state"],
        coverage_summary=basis.coverage,
        status=status,
        reason_codes=sorted(reasons),
        reason=reason,
        report_reasons=sorted(set(basis.population.reasons) | reasons),
        posting_count=totals.count,
        evidence_count=basis.population.count + len(basis.evidence),
        previous=previous,
        revision=previous.revision + 1 if previous else 1,
        account_revision=account.revision,
        data_revision=org.data_revision + 1,
        known_at=timezone.now(),
        policy_version=POLICY,
        native_pin_digest=basis.population.native_digest,
        report_pin_digest=basis.population.report_digest,
        coverage_pin_digest=basis.coverage["fingerprint"],
    )
    row.fingerprint = _fingerprint(row)
    with connection.cursor() as cursor:
        cursor.execute(
            "SET CONSTRAINTS fin57_evidence_seal, cov57_evidence_seal DEFERRED"
        )
        row.save(force_insert=True)
        pins.capture(row, basis.population.count, basis.evidence)
        # Seal before a later service call in the same request can change facts.
        cursor.execute(
            "SET CONSTRAINTS fin57_evidence_seal, cov57_evidence_seal, fin57_obs_decision IMMEDIATE"
        )
        cursor.execute(
            "SET CONSTRAINTS fin57_evidence_seal, cov57_evidence_seal, fin57_obs_decision DEFERRED"
        )
    base.log(
        org,
        row.actor,
        request_id,
        "reconciliation." + row.operation,
        row,
        after={
            "id": str(row.id),
            "revision": row.revision,
            "fingerprint": row.fingerprint,
        },
    )
    base.bump(org)
    return historical_projection(row)


@transaction.atomic
def create(user, org_id, data, key, request_id, etag=None):
    required = SCOPE | {"observed_closing"}
    base.fields(
        data,
        required | {"snapshot_id", "corrects_snapshot_id", "boundary_claim", "reason"},
        required,
    )
    identity, old = _request(user, org_id, "create", None, data, key, etag)
    if old:
        return projection(old)
    org = identity["organization"]
    account = _account(org, data["account_id"], lock=True)
    active(account)
    if not account.currency.enabled:
        raise base.Conflict("Currency is disabled.")
    amount, reason = _provenance(data, account)
    start, end = period(account, data["period_start"], data["period_end"])
    basis = _basis(account, start, end, lock=True)
    _match(etag, basis.preview()["fingerprint"])
    observed = _observe(basis, user, org, data, amount, reason, request_id)
    return _save(identity, basis, observed, reason, request_id)


@transaction.atomic
def review(user, org_id, pk, data, key, request_id, etag):
    base.fields(data, {"reason"}, {"reason"})
    identity, old = _request(user, org_id, "review", pk, data, key, etag)
    if old:
        return projection(old)
    reason = string(data["reason"], "reason")
    org = identity["organization"]
    row = _check(org, pk)
    _match(etag, row.fingerprint)
    account = _account(org, row.account_id, lock=True)
    active(account)
    basis = _basis(account, row.period_start, row.period_end, lock=True)
    if any(basis.stale(row)):
        raise base.Stale("This check is no longer current. Recheck before reviewing.")
    if (
        row.operation != "create"
        or row.arithmetic != "matched"
        or row.coverage != "attested"
    ):
        raise base.Conflict(
            "Review requires a new, matched check with full operator-attested source coverage."
        )
    return _save(identity, basis, basis.candidate, reason, request_id)
