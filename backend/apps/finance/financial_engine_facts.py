"""Select one version of every flow input. No raw documents or free text leave this layer."""

from collections import defaultdict
from dataclasses import dataclass
from itertools import batched

from django.db.models import F, OuterRef, Q, Subquery

from apps.accounts.money import amount_string
from apps.accounts.services import Conflict
from apps.fx.models import ExchangeRateSnapshot as Snapshot
from apps.ingestion.models import Transaction

from .models import (
    ObligationEvent,
    ObligationSettlement,
    Refund,
    TransactionClassification,
    Transfer,
)


# A logical evidence block is part of the v1 digest. Physical lookup size isn't.
EVIDENCE_BLOCK = 256
REPORT_LOOKUP_BLOCK = 512


@dataclass(frozen=True)
class Fact:
    posting: Transaction
    revision: int
    snapshot_id: object
    links: tuple = ()


def _population(account, start, end, pin, *, report_context=False):
    """Scan posting IDs in bounded chunks. The historical path NEVER selects current revisions."""
    source = "source__import_record__preview"
    if pin:
        from .models import ReconciliationEvidence

        rows = (
            ReconciliationEvidence.objects.filter(
                reconciliation=pin, kind="posting", effective_at__gte=start, effective_at__lt=end
            )
            .select_related("transaction__" + source, "transaction__source__provider_event")
            .order_by("transaction_id")
        )
        for row in rows.iterator(chunk_size=256):
            if (
                row.transaction.account_id != account.pk
                or row.source_id != row.transaction.source_id
                or row.amount != row.transaction.amount
                or row.effective_at != row.transaction.effective_at
            ):
                raise Conflict("Pinned posting evidence unavailable.")
            yield Fact(
                row.transaction,
                row.classification_revision,
                row.fx_snapshot_id,
                tuple(row.details["relationships"]),
            )
    else:
        latest = Snapshot.objects.filter(
            organization_id=account.organization_id, transaction_id=OuterRef("pk")
        ).order_by("-revision")
        rows = (
            Transaction.objects.filter(
                organization_id=account.organization_id,
                account=account,
                status__in=("posted", "voided"),
                effective_at__gte=start,
                effective_at__lt=end,
            )
            .annotate(snapshot_id=Subquery(latest.values("id")[:1]))
            .select_related(source, "source__provider_event")
            .order_by("id")
        )
        if report_context:
            # These are immutable source pins, not the free text of a posting,
            # source document or full import preview. Read only the required JSON
            # key instead of materializing arbitrary normalized import metadata.
            rows = rows.annotate(
                report_precision=F("source__import_record__evidence__precision"),
            ).only(
                "account", "currency", "current_revision", "effective_at", "amount", "reverses",
                "source__event_id", "source__source_type", "source__import_record__batch",
                "source__provider_event__connection_id", "source__provider_event__version",
                "source__provider_event__effective_date", "source__provider_event__effective_timestamp",
                "source__provider_event__native_minor_units", "source__provider_event__source_utc_offset",
                "source__import_record__preview__mapping",
            )
        for row in rows.iterator(chunk_size=256):
            yield Fact(row, row.current_revision, row.snapshot_id)


def _links(org_id, ids, facts, pinned, *, report_context=False):
    transfer = Transfer.objects.filter(organization_id=org_id)
    refund = Refund.objects.filter(organization_id=org_id)
    if pinned:
        # Only the immutable side/identity of a matched relationship is used.
        # Its present state may have changed since it was captured.
        links = [link for fact in facts for link in fact.links if link["state"] == "matched"]
        transfer = transfer.filter(pk__in=[item["id"] for item in links if item["kind"] == "transfer"])
        refund = refund.filter(
            pk__in=[
                item["id"] for item in links if item["kind"] == "refund" and item["side"] == "refund"
            ]
        )
    else:
        transfer = transfer.filter(
            Q(from_transaction_id__in=ids) | Q(to_transaction_id__in=ids), state="matched"
        )
        refund = refund.filter(refund_transaction_id__in=ids, state="matched")
    if report_context:
        transfer = transfer.only(
            "from_transaction__account__type", "from_transaction__currency",
            "from_transaction__effective_at", "to_transaction__account__type",
            "to_transaction__currency", "to_transaction__effective_at",
        )
        refund = refund.only("refund_transaction", "original_transaction", "original_allocation", "kind")
    transfers = {}
    for link in transfer.select_related("from_transaction__account", "to_transaction__account"):
        transfers[link.from_transaction_id] = transfers[link.to_transaction_id] = link
    return transfers, {link.refund_transaction_id: link for link in refund}


def _parts(org_id, ids, facts, pinned, *, category_context=False):
    rows = TransactionClassification.objects.filter(organization_id=org_id, transaction_id__in=ids)
    if pinned:
        revisions = defaultdict(list)
        for fact in facts:
            revisions[fact.revision].append(fact.posting.id)
        choices = Q()
        for revision, selected in revisions.items():
            choices |= Q(revision=revision, transaction_id__in=selected)
        rows = rows.filter(choices)
    else:
        rows = rows.filter(revision=F("transaction__current_revision"))
    if category_context:
        # Only a current reporting view may capture current category display metadata.
        rows = rows.select_related("category").only(
            "transaction", "component_no", "amount", "kind", "loan",
            "category__name", "category__revision",
        )
    components = defaultdict(list)
    for part in rows.order_by("transaction_id", "component_no"):
        components[part.transaction_id].append(part)
    return components


def batches(account, start, end, pin, *, category_context=False):
    """The working set is bounded independently of the number of ledger movements."""
    org_id = account.organization_id
    # Current report views can read narrow full-context batches. Historical
    # 05.7 evidence keeps its accepted pin selection and batch behavior.
    chunk_size = REPORT_LOOKUP_BLOCK if category_context else EVIDENCE_BLOCK
    population = _population(account, start, end, pin, report_context=category_context)
    for facts in batched(population, chunk_size):
        ids = [fact.posting.pk for fact in facts]
        snapshots = Snapshot.objects.filter(
            organization_id=org_id, pk__in=[f.snapshot_id for f in facts if f.snapshot_id]
        )
        if category_context:
            snapshots = snapshots.only(
                "transaction", "target_currency", "source_units", "target_units", "revision", "kind",
                "rate", "business_date", "reporting_timezone", "policy", "unavailable_reason",
                "transfer", "base_amount",
            )
        snapshots = snapshots.in_bulk()
        parts = _parts(org_id, ids, facts, pin, category_context=category_context)
        transfers, refunds = _links(org_id, ids, facts, pin, report_context=category_context)
        # Stable evidence order: settlement context follows each canonical
        # 256-posting block. Widen DB fetches without reordering the already
        # reviewed stream or invalidating its fingerprint.
        for evidence_block in batched(facts, EVIDENCE_BLOCK):
            yield evidence_block, parts, snapshots, transfers, refunds


def settlements(account, ids, known, *, report_context=False):
    """Separate context only. Payment is in the selected economic interval.

    The 05.6 release restates attribution at its own knowledge instant, not a
    new cash movement. Each event remains addressable after a later release.
    """
    releases = ObligationEvent.objects.filter(
        organization_id=account.organization_id,
        settlement_id=OuterRef("pk"),
        kind="released",
        recorded_at__lte=known,
    )
    rows = (
        ObligationSettlement.objects.filter(
            organization_id=account.organization_id,
            account=account,
            transaction_id__in=ids,
            created_at__lte=known,
        )
        .annotate(release_id=Subquery(releases.values("id")[:1]))
        .order_by("transaction_id", "id")
    )
    for row in rows.iterator(chunk_size=256):
        yield {
            "type": "settlement",
            # Only Stage 06 needs the bucket instant and additional source pins.
            # Keep the accepted Stage 05.7 response/evidence digest unchanged.
            **({
                "effective_at": row.effective_at.isoformat(),
                "source_id": str(row.source_id),
                "classification_revision": row.classification_revision,
                "component_no": row.component_no,
                "valuation_revision": row.valuation_revision,
            } if report_context else {}),
            "id": str(row.id),
            "account_id": str(account.pk),
            "transaction_id": str(row.transaction_id),
            "obligation_id": str(row.obligation_id),
            "component_id": str(row.classification_id),
            "valuation_id": str(row.valuation_id),
            "native_currency": row.native_currency_id,
            "obligation_currency": row.obligation_currency_id,
            "native_amount": amount_string(row.native_amount, row.native_units),
            "obligation_amount": amount_string(row.obligation_amount, row.obligation_units),
            "execution_kind": row.execution_kind,
            "obligation_per_native": format(row.actual_rate, "f")
            if row.actual_rate is not None
            else None,
            "execution_on": row.execution_on.isoformat() if row.execution_on else None,
            "business_date": row.business_date.isoformat(),
            "timezone": row.business_timezone,
            "release_id": str(row.release_id) if row.release_id else None,
        }


def trace_posting(
    fact, parts, snapshot, transfer, refund, account, scope_ids, start, end, base, native, flows
):
    """Expose immutable IDs and allocation provenance, never source documents or user claims."""
    from apps.fx.arithmetic import distribute

    from .financial_engine_metrics import classify

    tx = fact.posting
    native_units = account.currency.minor_units
    source = tx.source
    record = source.import_record
    issues = set()
    event = {
        "type": "posting",
        "account_id": str(account.pk),
        "currency": account.currency_id,
        "transaction_id": str(tx.id),
        "effective_at": tx.effective_at.isoformat(),
        "reverses_id": str(tx.reverses_id) if tx.reverses_id else None,
        "native_amount": amount_string(tx.amount, native_units),
        "source_id": str(tx.source_id),
        "source_type": source.source_type,
        "event_id": str(source.event_id),
        "classification_revision": fact.revision,
        "components": [],
    }
    if source.provider_event_id:
        from apps.integration.event_seal import lineage
        event["provider_lineage"] = lineage(source.provider_event)
    if record:
        event["import"] = {
            "record_id": str(record.pk),
            "batch_id": str(record.batch_id),
            "preview_id": str(record.preview_id),
            "mapping_id": str(record.preview.mapping_id),
            "precision": (
                tx.report_precision if hasattr(tx, "report_precision") else record.evidence.get("precision")
            ),
        }
    internal = False
    if transfer:
        a, b = transfer.from_transaction, transfer.to_transaction
        internal = all(
            leg.account_id in scope_ids and start <= leg.effective_at < end for leg in (a, b)
        )
        event["transfer"] = {
            "id": str(transfer.id),
            "revision": 1,
            "both_legs_in_scope": internal,
            "outgoing_id": str(a.id),
            "incoming_id": str(b.id),
            "processor_payout": a.account.type == "processor" and b.account.type == "bank",
        }
    if refund:
        event["refund"] = {
            "id": str(refund.id),
            "revision": 1,
            "original_component_id": str(refund.original_allocation_id),
            "original_id": str(refund.original_transaction_id),
            "kind": refund.kind,
        }
    if not parts or sum(p.amount for p in parts) != tx.amount:
        raise Conflict("Pinned classification unavailable.")
    values = {}
    if snapshot:
        if (
            snapshot.transaction_id != tx.id
            or snapshot.target_currency_id != base.pk
            or snapshot.source_units != native_units
            or snapshot.target_units != base.minor_units
        ):
            raise Conflict("Inconsistent valuation scope.")
        event["valuation"] = {
            "id": str(snapshot.pk),
            "revision": snapshot.revision,
            "kind": snapshot.kind,
            "rate": format(snapshot.rate, "f") if snapshot.rate is not None else None,
            "business_date": snapshot.business_date.isoformat(),
            "timezone": snapshot.reporting_timezone,
            "policy": snapshot.policy,
            "reason": snapshot.unavailable_reason or None,
            "transfer_id": str(snapshot.transfer_id) if snapshot.transfer_id else None,
        }
    if snapshot is None or snapshot.base_amount is None:
        issues.add("FX_MISSING")
        if snapshot and snapshot.unavailable_reason in (
            "unsupported_pair",
            "unapproved_derivation",
            "amount_overflow",
        ):
            issues.add("UNSUPPORTED_VALUATION")
        value = None
    else:
        value = snapshot.base_amount
        expected_trade = (
            transfer.id
            if transfer
            and tx.currency_id != base.pk
            and base.pk in (transfer.from_transaction.currency_id, transfer.to_transaction.currency_id)
            else None
        )
        if snapshot.transfer_id != expected_trade:
            issues.add("FX_EVIDENCE_CHANGED")
        values = distribute(
            [(p.component_no, p.amount) for p in parts], snapshot.rate, value, snapshot.target_units
        )
        if sum(values.values()) != value:
            raise Conflict("Inconsistent allocation residual.")
    if internal and (value is None or "FX_EVIDENCE_CHANGED" in issues):
        # An unrelated missing quote must not hide a separately evidenced translation.
        issues.add("TRANSFER_FX_UNAVAILABLE")
    event["base_amount"] = amount_string(value, base.minor_units) if value is not None else None
    native.posting(tx.amount)
    flows.posting(value)
    for part in parts:
        nature, flags = classify(
            part,
            transfer=transfer,
            refund=refund,
            processor=account.type == "processor",
            reversal=tx.reverses_id,
        )
        issues.update(flags)
        amount = values.get(part.component_no)
        native.component(part.kind, nature, part.amount, internal=internal)
        flows.component(part.kind, nature, amount, internal=internal)
        event["components"].append(
            {
                "id": str(part.pk),
                "component_no": part.component_no,
                "kind": part.kind,
                "loan_id": str(part.loan_id) if part.loan_id else None,
                "nature": nature,
                "native_amount": amount_string(part.amount, native_units),
                "base_amount": amount_string(amount, base.minor_units) if amount is not None else None,
            }
        )
    event["issues"] = sorted(issues)
    return event
