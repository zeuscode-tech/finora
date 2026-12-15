"""A bounded, exact projection over the existing bitemporal obligation register."""

from collections import defaultdict
from datetime import timedelta
from decimal import Decimal
from itertools import batched

from django.db.models import OuterRef, Q, Subquery

from apps.accounts.money import amount_string
from . import obligation_reads as register
from .obligation_models import ObligationEvent, ObligationSettlement

BANDS = (
    "not_yet_due",
    "due_today",
    "days_1_30",
    "days_31_60",
    "days_61_90",
    "days_91_plus",
    "unscheduled",
)
AMOUNTS = (
    "face_amount",
    "cancelled_face_amount",
    "settled_amount",
    "outstanding_amount",
    "overdue_amount",
    "upcoming_amount",
)
OMIT = {"description", "author_id"}


def band(day, due):
    if due is None:
        return "unscheduled"
    days = (day - due).days
    if days <= 0:
        return "due_today" if not days else "not_yet_due"
    return (
        "days_1_30"
        if days <= 30
        else "days_31_60"
        if days <= 60
        else "days_61_90"
        if days <= 90
        else "days_91_plus"
    )


def _evidence(org, labels, day, known, send):
    """Release is a later knowledge event restating a captured allocation, not a cash event."""
    events = ObligationEvent.objects.filter(
        organization=org, obligation_id__in=labels.keys(), recorded_at__lte=known
    ).filter(Q(effective_on__lte=day) | Q(kind="released", settlement__business_date__lte=day))
    for e in events.order_by("obligation_id", "revision").iterator(chunk_size=256):
        send(
            {
                "type": "obligation_event",
                **labels[e.obligation_id],
                "metric_ids": ["obligation_history"],
                "id": str(e.pk),
                "obligation_id": str(e.obligation_id),
                **{
                    k: v
                    for k, v in register.event_data(e).items()
                    if k not in {"reason", "author_id"}
                },
            }
        )
    releases = ObligationEvent.objects.filter(
        organization=org,
        settlement_id=OuterRef("pk"),
        kind="released",
        recorded_at__lte=known,
    )
    settlements = (
        ObligationSettlement.objects.filter(
            organization=org,
            obligation_id__in=labels.keys(),
            created_at__lte=known,
            business_date__lte=day,
        )
        .annotate(_release=Subquery(releases.values("pk")[:1]))
        .order_by("obligation_id", "pk")
    )
    for s in settlements.iterator(chunk_size=256):
        send(
            {
                "type": "obligation_settlement",
                **labels[s.obligation_id],
                "metric_ids": ["obligation_settlements"],
                "id": str(s.pk),
                "settlement_id": str(s.pk),
                "obligation_id": str(s.obligation_id),
                "transaction_id": str(s.transaction_id),
                "account_id": str(s.account_id),
                "component_id": str(s.classification_id),
                "source_id": str(s.source_id),
                "classification_revision": s.classification_revision,
                "component_no": s.component_no,
                "valuation_id": str(s.valuation_id),
                "valuation_revision": s.valuation_revision,
                "native_currency": s.native_currency_id,
                "obligation_currency": s.obligation_currency_id,
                "native_amount": amount_string(s.native_amount, s.native_units),
                "obligation_amount": amount_string(s.obligation_amount, s.obligation_units),
                "execution_kind": s.execution_kind,
                "actual_rate": format(s.actual_rate, "f") if s.actual_rate is not None else None,
                "effective_at": s.effective_at.isoformat(),
                "business_date": s.business_date.isoformat(),
                "release_id": str(s._release) if s._release else None,
            }
        )


def project(org, day, known, send):
    rows = register.registered(org, day, known).order_by("pk")
    groups, aged, counts, total, sample = {}, {}, defaultdict(int), 0, []
    upcoming = []
    for batch in batched(rows.iterator(chunk_size=256), 256):
        labels = {}
        for o in batch:
            key = (o.direction, o.currency_id, o.minor_units)
            if key not in groups:
                groups[key] = dict.fromkeys(AMOUNTS, Decimal(0))
                aged[key] = {b: [0, Decimal(0)] for b in BANDS}
            acc = groups[key]
            counts[key] += 1
            total += 1
            open_amount = o._remaining
            bucket = band(day, o._due) if open_amount and open_amount > 0 else None
            face = "cancelled_face_amount" if o._cancelled else "face_amount"
            metric_ids = {"obligation_count", face}
            labels[o.pk] = {
                "currency": o.currency_id,
                "direction": o.direction,
                "status": o._status,
                "aging_band": bucket,
            }
            acc[face] += o.total_amount
            acc["settled_amount"] += o._settled
            if o._settled:
                metric_ids.add("settled_amount")
            if open_amount is not None:
                metric_ids.add("outstanding_amount")
                acc["outstanding_amount"] += open_amount
            if bucket:
                metric_ids.add("aging." + bucket)
                aged[key][bucket][0] += 1
                aged[key][bucket][1] += open_amount
                if o._overdue:
                    metric_ids.add("overdue_amount")
                    acc["overdue_amount"] += open_amount
                elif o._due is not None and o._due <= day + timedelta(days=30):
                    metric_ids.add("upcoming_amount")
                    acc["upcoming_amount"] += open_amount
            minimal = {k: v for k, v in register.summary(o).items() if k not in OMIT}
            send(
                {
                    **minimal,
                    "type": "obligation",
                    "obligation_id": str(o.pk),
                    "aging_band": bucket,
                    "metric_ids": sorted(metric_ids),
                }
            )
            if "upcoming_amount" in metric_ids:
                # Small bounded nearest-due preview, independent of UUID ordering
                # of the register sample; full date/amount populations remain exact.
                upcoming.append(minimal)
                upcoming.sort(key=lambda row: (row["due_on"], row["id"]))
                del upcoming[10:]
            if len(sample) < 10:
                sample.append(minimal)
        _evidence(org, labels, day, known, send)
    result = []
    for key in sorted(groups):
        direction, code, units = key
        sums = groups[key]
        if sum(amount for _, amount in aged[key].values()) != sums["outstanding_amount"]:
            raise ValueError("Aging groups do not conserve recorded outstanding obligations.")
        result.append(
            {
                "direction": direction,
                "currency": code,
                "minor_units": units,
                "count": counts[key],
                **{k: amount_string(v, units) for k, v in sums.items()},
                "aging": [
                    {
                        "band": b,
                        "count": aged[key][b][0],
                        "amount": amount_string(aged[key][b][1], units),
                    }
                    for b in BANDS
                ],
            }
        )
    return {
        "as_of": day.isoformat(),
        "scope": "organization",
        "groups": result,
        "items": sample,
        "upcoming": upcoming,
        "count": total,
    }
