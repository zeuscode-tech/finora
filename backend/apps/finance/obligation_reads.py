"""Bitemporal commitment reads. No postings, FX lookup or mutable balance projections.

An explicit as_of is an inclusive frozen business DATE; known_at is an inclusive
recording INSTANT. Without as_of, use that instant in each commitment's creation
timezone. All querysets are tenant-scoped; grouping happens before UUID keysets.
"""

from decimal import Decimal
from zoneinfo import ZoneInfo
import re
import uuid

from django.core import signing
from django.db import connection, transaction
from django.db.models import (
    BooleanField,
    Case,
    CharField,
    Count,
    DateField,
    DateTimeField,
    DecimalField,
    Exists,
    F,
    Func,
    OuterRef,
    Q,
    Subquery,
    Sum,
    Value,
    When,
)
from django.db.models.functions import Cast, Coalesce
from django.utils import timezone
from rest_framework.exceptions import NotFound, PermissionDenied, ValidationError

from apps.accounts.money import amount_string
from apps.accounts.services import localdate, timestamp
from apps.organizations.services import membership
from .obligation_models import Obligation, ObligationEvent, ObligationSettlement

PAGING = {"cursor", "limit"}
FILTERS = {
    "from",
    "to_exclusive",
    "status",
    "direction",
    "currency",
    "overdue",
    "search",
}
CUTOFFS = {"as_of", "known_at"}
MONEY = DecimalField(max_digits=38, decimal_places=8)
ZERO = Value(Decimal(0), output_field=MONEY)
SALT = "finora.obligations.keyset.v1"


def scalar(raw):
    return raw.isoformat() if raw is not None else None


def text_uuid(value):
    return str(value) if value is not None else None


def parameters(params, supported):
    if set(params) - supported or any(len(params.getlist(k)) != 1 for k in params):
        raise ValidationError("Unknown or repeated obligation query parameter.")
    return dict(params.items())


def cutoffs(org, args):
    now = timezone.now()
    known = timestamp(args["known_at"]) if "known_at" in args else now
    day = localdate(args["as_of"], "as_of") if "as_of" in args else None
    if known > now or (day and day > now.astimezone(ZoneInfo(org.timezone)).date()):
        raise ValidationError("Cutoffs cannot be in the future.")
    if known.year < 2 or (day and day.year < 2):
        raise ValidationError("Unsupported historical cutoff.")
    return day, known


def stored(zone, instant):
    return instant.astimezone(ZoneInfo(zone)).date()


def registered(org, day, known):
    # Database-side local date, not the caller's or current organization's timezone.
    business_day = (
        Value(day, output_field=DateField())
        if day
        else Cast(
            Func(
                F("creation_timezone"),
                Value(known),
                function="timezone",
                output_field=DateTimeField(),
            ),
            DateField(),
        )
    )
    rows = (
        Obligation.objects.filter(organization_id=org.pk, created_at__lte=known)
        .annotate(_day=business_day, _start=Coalesce("issued_on", "creation_date"))
        .filter(_start__lte=F("_day"))
    )
    events = ObligationEvent.objects.filter(
        organization_id=org.pk,
        obligation_id=OuterRef("pk"),
        recorded_at__lte=known,
        **({"effective_on__lte": OuterRef("_day")} if day is not None else {}),
    ).order_by("-revision")
    released = ObligationEvent.objects.filter(
        organization_id=org.pk,
        settlement_id=OuterRef("pk"),
        kind="released",
        recorded_at__lte=known,
    )
    sums = (
        ObligationSettlement.objects.filter(
            organization_id=org.pk,
            obligation_id=OuterRef("pk"),
            created_at__lte=known,
            **(
                {"business_date__lte": OuterRef("_day")}
                if day is not None
                else {"effective_at__lte": known}
            ),
        )
        .filter(~Exists(released))
        .order_by()
        .values("obligation_id")
        .annotate(paid=Sum("obligation_amount", output_field=MONEY))
    )
    rows = rows.annotate(
        _revision=Subquery(events.values("revision")[:1]),
        _due=Subquery(
            events.filter(kind__in=["created", "due_changed"]).values("due_on")[:1]
        ),
        _cancelled=Exists(events.filter(kind="cancelled")),
        _settled=Coalesce(Subquery(sums.values("paid")[:1], output_field=MONEY), ZERO),
    ).annotate(
        _remaining=Case(
            When(_cancelled=True, then=Value(None, output_field=MONEY)),
            default=F("total_amount") - F("_settled"),
            output_field=MONEY,
        ),
        _status=Case(
            When(_cancelled=True, then=Value("cancelled")),
            When(_settled=Decimal(0), then=Value("open")),
            When(_settled=F("total_amount"), then=Value("settled")),
            default=Value("partially_settled"),
            output_field=CharField(),
        ),
    )
    return rows.annotate(
        _overdue=Case(
            When(_due__lt=F("_day"), _remaining__gt=Decimal(0), then=Value(True)),
            default=Value(False),
            output_field=BooleanField(),
        )
    )


def summary(row):
    return {
        "id": str(row.pk),
        "direction": row.direction,
        "counterparty": row.counterparty,
        "currency": row.currency_id,
        "total_amount": amount_string(row.total_amount, row.minor_units),
        "settled_amount": amount_string(row._settled, row.minor_units),
        "outstanding_amount": (
            amount_string(row._remaining, row.minor_units)
            if row._remaining is not None
            else None
        ),
        "issued_on": scalar(row.issued_on),
        "due_on": scalar(row._due),
        "description": row.description or "",
        "status": row._status,
        "overdue": row._overdue,
        "revision": row._revision,
        "created_at": scalar(row.created_at),
        "creation_timezone": row.creation_timezone,
        "creation_date": scalar(row.creation_date),
        "author_id": str(row.author_id),
        "minor_units": row.minor_units,
    }


def filtered(rows, query):
    for field, choices in (
        ("status", {"open", "partially_settled", "settled", "cancelled"}),
        ("direction", {"receivable", "payable"}),
        ("overdue", {"true", "false"}),
    ):
        if field not in query:
            continue
        if query[field] not in choices:
            raise ValidationError({field: "Unsupported filter."})
        if field == "overdue":
            rows = rows.filter(_overdue=query[field] == "true")
        else:
            rows = rows.filter(
                **{"_status" if field == "status" else field: query[field]}
            )
    if "currency" in query:
        if not re.fullmatch(r"[A-Z]{3}", query["currency"]):
            raise ValidationError({"currency": "Expected three uppercase ISO letters."})
        rows = rows.filter(currency_id=query["currency"])
    if "search" in query:
        term = query["search"].strip()
        if not 1 <= len(term) <= 160 or any(ord(c) < 32 for c in term):
            raise ValidationError({"search": "Expected 1–160 visible characters."})
        rows = rows.filter(counterparty__icontains=term)
    left = localdate(query["from"], "from") if "from" in query else None
    right = (
        localdate(query["to_exclusive"], "to_exclusive")
        if "to_exclusive" in query
        else None
    )
    if left and right and left >= right:
        raise ValidationError({"to_exclusive": "End must follow start."})
    if left:
        rows = rows.filter(_due__gte=left)
    if right:
        rows = rows.filter(_due__lt=right)
    return rows


def authorized_org(user, org_id):
    if not user.verified_at:
        raise PermissionDenied("A verified account is required.")
    # Writers and the SQL posting guards lock this tenant's organization first.
    # Concurrent verified readers share the anchor; a pending writer/revocation
    # finishes before we freeze known_at. Thus totals, page and history agree and
    # an in-flight uncommitted fact cannot silently enter a previously pinned page.
    member = membership(user, org_id)
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT id FROM organizations_organization WHERE id=%s FOR SHARE",
            [member.organization_id],
        )
    return membership(user, org_id).organization


@transaction.atomic
def listing(user, org_id, params):
    org = authorized_org(user, org_id)
    query = parameters(params, FILTERS | CUTOFFS | PAGING)
    try:
        raw_limit = query.get("limit", "50")
        if not re.fullmatch(r"[1-9][0-9]{0,2}", raw_limit) or int(raw_limit) > 100:
            raise ValueError
        limit = int(raw_limit)
        after = None
        context = {k: v for k, v in query.items() if k not in PAGING}
        if "cursor" in query:
            if len(query["cursor"]) > 1600:
                raise ValueError
            payload = signing.loads(query["cursor"], salt=SALT)
            if payload["org"] != str(org.pk) or payload["filter"] != context:
                raise ValueError
            after = uuid.UUID(payload["after"])
            query["known_at"] = payload["known_at"]
    except (ValueError, TypeError, KeyError, signing.BadSignature):
        raise ValidationError("Invalid limit, cursor or filter context.") from None
    day, known = cutoffs(org, query)
    rows = filtered(registered(org, day, known), query)
    # Finora amounts have at most 16 integral and 8 fractional digits per fact;
    # PostgreSQL SUM(numeric) deliberately remains wider for same-currency stocks.
    groups = (
        rows.order_by()
        .values("direction", "currency_id", "minor_units")
        .annotate(
            n=Count("pk"),
            face=Coalesce(
                Sum("total_amount", filter=Q(_cancelled=False)),
                ZERO,
                output_field=MONEY,
            ),
            paid=Sum("_settled", output_field=MONEY),
            remaining=Coalesce(Sum("_remaining", output_field=MONEY), ZERO),
        )
        .order_by("direction", "currency_id")
    )
    totals = [
        {
            "direction": g["direction"],
            "currency": g["currency_id"],
            "count": g["n"],
            "face_amount": amount_string(g["face"], g["minor_units"]),
            "settled_amount": amount_string(g["paid"], g["minor_units"]),
            "outstanding_amount": amount_string(g["remaining"], g["minor_units"]),
        }
        for g in groups
    ]
    page = list(
        (rows.filter(pk__gt=after) if after else rows).order_by("pk")[: limit + 1]
    )
    meta = {"as_of": scalar(day), "known_at": scalar(known)}
    if len(page) > limit:
        meta["next_cursor"] = signing.dumps(
            {
                "org": str(org.pk),
                "filter": context,
                "known_at": scalar(known),
                "after": str(page[limit - 1].pk),
            },
            salt=SALT,
            compress=True,
        )
    return {"items": [summary(x) for x in page[:limit]], "meta": meta, "totals": totals}


def event_data(e):
    return {
        "kind": e.kind,
        "revision": e.revision,
        "recorded_at": scalar(e.recorded_at),
        "effective_on": scalar(e.effective_on),
        "due_on": scalar(e.due_on),
        "reason": e.reason or "",
        "author_id": str(e.author_id),
        "settlement_id": text_uuid(e.settlement_id),
        "reviewed_classification_revision": e.reviewed_classification_revision,
        "reviewed_valuation_revision": e.reviewed_valuation_revision,
    }


def settlement_data(s, release):
    from apps.integration.event_seal import lineage
    row = s.source.import_record
    v = s.valuation
    return {
        "id": str(s.pk),
        "obligation_id": str(s.obligation_id),
        "transaction_id": str(s.transaction_id),
        "account_id": str(s.account_id),
        "source_id": str(s.source_id),
        "source": {
            "id": str(s.source_id),
            "type": s.source.source_type,
            **({"provider_lineage":lineage(s.source.provider_event)} if s.source.provider_event_id else {}),
            "import_lineage": (
                {
                    "batch_id": str(row.batch_id),
                    "row": row.coordinate,
                    "worksheet": row.sheet,
                    "record_id": str(row.pk),
                    "row_hash": row.row_hash,
                    "preview_revision": row.preview.version,
                }
                if row is not None
                else None
            ),
        },
        "classification_revision": s.classification_revision,
        "classification_component_no": s.component_no,
        "classification_kind": s.classification.kind,
        "valuation_revision": s.valuation_revision,
        "valuation": {
            "id": str(v.pk),
            "revision": v.revision,
            "kind": v.kind,
            "base_currency": v.target_currency_id,
            "base_amount": (
                amount_string(v.base_amount, v.target_units)
                if v.base_amount is not None
                else None
            ),
            "unavailable_reason": v.unavailable_reason or None,
        },
        "effective_at": scalar(s.effective_at),
        "business_date": scalar(s.business_date),
        "business_timezone": s.business_timezone,
        "native_currency": s.native_currency_id,
        "obligation_currency": s.obligation_currency_id,
        "amount_native": amount_string(s.native_amount, s.native_units),
        "amount_obligation_currency": amount_string(
            s.obligation_amount, s.obligation_units
        ),
        "component_available_native": amount_string(
            abs(s.classification.amount) - s._used, s.native_units
        ),
        "execution_kind": s.execution_kind,
        "actual_rate": (
            format(s.actual_rate, "f") if s.actual_rate is not None else None
        ),
        "execution_reason": s.execution_reason or None,
        "execution_reference": s.execution_reference or None,
        "execution_on": scalar(s.execution_on),
        "state": "released" if release else "active",
        "created_at": scalar(s.created_at),
        "author_id": str(s.author_id),
        "released_at": scalar(release.recorded_at) if release else None,
        "release_reason": release.reason if release else None,
        "released_by": str(release.author_id) if release else None,
    }


@transaction.atomic
def detail(user, org_id, pk, params=None, *, pin_settlement_id=None):
    org = authorized_org(user, org_id)
    query = (
        parameters(params, CUTOFFS | {"history_cursor", "history_limit"})
        if params is not None
        else {}
    )
    before = None
    try:
        limit_text = query.get("history_limit", "50")
        if not re.fullmatch(r"[1-9][0-9]{0,2}", limit_text) or int(limit_text) > 100:
            raise ValueError
        limit = int(limit_text)
        if "history_cursor" in query:
            token = query["history_cursor"]
            if len(token) > 1600:
                raise ValueError
            data = signing.loads(token, salt=SALT + ".history")
            if (data["org"], data["id"]) != (str(org.pk), str(pk)):
                raise ValueError
            for key in ("as_of", "known_at"):
                if key in query and query[key] != data[key]:
                    raise ValueError
                if data[key] is not None:
                    query[key] = data[key]
            before = int(data["before"])
    except (TypeError, ValueError, KeyError, signing.BadSignature):
        raise ValidationError("Invalid history cursor, limit or cutoff.") from None
    day, known = cutoffs(org, query)
    row = registered(org, day, known).filter(pk=pk).first()
    if row is None:
        raise NotFound("Commitment not found at this cutoff.")
    explicit_day = day is not None
    day = day or stored(row.creation_timezone, known)
    all_events = ObligationEvent.objects.filter(
        organization_id=org_id,
        obligation_id=row.pk,
        recorded_at__lte=known,
        **({"effective_on__lte": day} if explicit_day else {}),
    )
    window = (
        all_events.filter(revision__lt=before) if before is not None else all_events
    )
    events = list(window.order_by("-revision")[: limit + 1])
    meta = {"limit": limit}
    if len(events) > limit:
        meta["next_cursor"] = signing.dumps(
            {
                "org": str(org.pk),
                "id": str(row.pk),
                "as_of": scalar(day) if explicit_day else None,
                "known_at": scalar(known),
                "before": events[limit - 1].revision,
            },
            salt=SALT + ".history",
            compress=True,
        )
    events = events[:limit]
    page_ids = {e.settlement_id for e in events if e.settlement_id is not None}
    pinned = (
        uuid.UUID(str(pin_settlement_id)) if pin_settlement_id is not None else None
    )
    ids = page_ids | ({pinned} if pinned is not None else set())
    released = {
        e.settlement_id: e
        for e in all_events.filter(kind="released", settlement_id__in=ids)
    }
    release_q = ObligationEvent.objects.filter(
        organization_id=org_id,
        settlement_id=OuterRef("pk"),
        kind="released",
        recorded_at__lte=known,
    )
    active_on_component = (
        ObligationSettlement.objects.filter(
            organization_id=org_id,
            classification_id=OuterRef("classification_id"),
            created_at__lte=known,
            **(
                {"business_date__lte": day}
                if explicit_day
                else {"effective_at__lte": known}
            ),
        )
        .filter(~Exists(release_q))
        .order_by()
        .values("classification_id")
        .annotate(total=Sum("native_amount"))
    )
    settlements = (
        ObligationSettlement.objects.filter(
            organization_id=org_id,
            obligation_id=row.pk,
            pk__in=ids,
            created_at__lte=known,
            **(
                {"business_date__lte": day}
                if explicit_day
                else {"effective_at__lte": known}
            ),
        )
        .select_related("source__import_record__preview", "source__provider_event", "valuation", "classification")
        .annotate(
            _used=Coalesce(
                Subquery(active_on_component.values("total")[:1], output_field=MONEY),
                ZERO,
            ),
        )
        .order_by("created_at", "pk")
    )
    entries = {s.pk: settlement_data(s, released.get(s.pk)) for s in settlements}
    result = summary(row) | {
        "as_of": scalar(day),
        "known_at": scalar(known),
        "history": [event_data(x) for x in events],
        "settlements": [entry for pk, entry in entries.items() if pk in page_ids],
        "history_meta": meta,
    }
    return (result, entries[pinned]) if pinned is not None else result
