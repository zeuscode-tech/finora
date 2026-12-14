"""Organization-locked relationships over existing authoritative cash movements."""

import re, uuid
from datetime import datetime, time
from decimal import Decimal, localcontext, ROUND_HALF_EVEN
from zoneinfo import ZoneInfo
from django.db import connection, transaction
from django.db.models import Q, F, Sum
from django.utils import timezone
from rest_framework.exceptions import NotFound, ValidationError
from apps.accounts import services as base
from apps.accounts.money import parse_amount, amount_string
from apps.organizations.services import membership
from apps.organizations.views import page
from apps.ingestion.models import Transaction as Tx
from .models import Transfer, Refund, Loan, TransactionClassification as Piece
from . import services as tx

MODELS = {"transfers": Transfer, "refunds": Refund, "loans": Loan}
RATE = re.compile(r"[0-9]{1,16}(?:\.[0-9]{1,14})?\Z", re.ASCII)


def conflict(message):
    raise base.Conflict(message)


def require_unallocated(t, component=None):
    # Callers hold the organization's writer lock before loading these scoped facts.
    from . import obligation_dependencies as deps

    q = deps.active_links(t.organization_id, [t.pk])
    if component is not None:
        q = q.filter(classification_id=component.pk)
    deps.require_clear(q, deps.scope(t, "transactions"), component.component_no if component else None)


def legacy_flags(t):
    return (
        Transfer.objects.filter(organization_id=t.organization_id, state="matched")
        .filter(Q(from_transaction_id=t.id) | Q(to_transaction_id=t.id))
        .exists()
        or Refund.objects.filter(organization_id=t.organization_id, state="matched")
        .filter(Q(original_transaction_id=t.id) | Q(refund_transaction_id=t.id))
        .exists()
    )


def lookup(org, which, pk):
    qs = MODELS[which].objects.filter(organization_id=org)
    row = qs.filter(pk=tx.uid(pk)).first()
    if not row:
        raise NotFound("Relationship not found in this workspace.")
    return row


def principals(loan, proposed=None, replacing=None):
    """Chronological cash events, grouped at simultaneous instants before validation."""
    rows = (
        Piece.objects.filter(
            organization=loan.organization,
            loan=loan,
            transaction__status="posted",
            transaction__reverses__isnull=True,
            revision=F("transaction__current_revision"),
        )
        .select_related("transaction")
        .order_by("transaction__effective_at", "transaction_id", "component_no")
    )
    events = [
        (
            p.transaction.effective_at,
            p.transaction_id,
            p.revision,
            p.component_no,
            p.amount,
        )
        for p in rows
        if p.transaction_id != replacing
    ]
    events += proposed or []
    events.sort(key=lambda e: (e[0], str(e[1]), e[3]))
    from itertools import groupby

    history = []
    with localcontext() as c:
        c.prec = 65
        balance = loan.opening_principal
        for at, items in groupby(events, key=lambda e: e[0]):
            batch = list(items)
            balance += sum(e[4] for e in batch) * (
                1 if loan.direction == "borrowed" else -1
            )
            if balance < 0:
                conflict(
                    "Repayment or correction would exceed available principal at its effective time."
                )
            for _, tid, revision, no, amount in batch:
                history.append(
                    dict(
                        effective_at=at.isoformat(),
                        transaction_id=str(tid),
                        classification_revision=revision,
                        component_no=no,
                        amount=amount_string(amount, loan.currency.minor_units),
                        principal_after_instant=amount_string(
                            balance, loan.currency.minor_units
                        ),
                    )
                )
    return balance, history


def bal_ref(component):
    with localcontext() as ctx:
        ctx.prec = 65
        used = Refund.objects.filter(
            original_allocation=component, state="matched"
        ).aggregate(n=Sum("amount_original_currency"))["n"] or Decimal(0)
        return abs(component.amount) - used


def facts(t):
    return dict(
        id=str(t.id),
        account_id=str(t.account_id),
        account_name=t.account.name,
        account_type=t.account.type,
        amount=amount_string(t.amount, t.currency.minor_units),
        currency=t.currency_id,
        effective_at=t.effective_at.isoformat(),
        description=t.description,
    )


def info(r, detail=True):
    common = dict(
        id=str(r.id),
        revision=r.revision,
        created_at=r.created_at.isoformat(),
        updated_at=r.updated_at.isoformat(),
    )
    if isinstance(r, Loan):
        if detail:
            val, h = principals(r)
        else:
            with connection.cursor() as cur:
                cur.execute(
                    "SELECT balance FROM fin53_principal(%s) ORDER BY at_time DESC LIMIT 1",
                    [r.id],
                )
                last = cur.fetchone()
            val, h = (last[0] if last else r.opening_principal), []

        return dict(
            **common,
            name=r.name,
            direction=r.direction,
            currency=r.currency_id,
            counterparty=r.counterparty,
            opening_principal=amount_string(
                r.opening_principal, r.currency.minor_units
            ),
            opening_date=r.opening_date.isoformat(),
            opening_timezone=r.opening_timezone,
            status=r.status,
            principal_outstanding=amount_string(val, r.currency.minor_units),
            **({"principal_history": h} if detail else {})
        )
    hist = [
        dict(
            action="matched",
            actor_id=str(r.author_id),
            at=r.created_at.isoformat(),
            revision=1,
        )
    ]
    if r.ended_at:
        hist.append(
            dict(
                action="unmatched",
                actor_id=str(r.ended_by_id),
                at=r.ended_at.isoformat(),
                reason=r.reason,
                revision=2,
            )
        )
    common.update(state=r.state, history=hist)
    if isinstance(r, Transfer):
        a, b = r.from_transaction, r.to_transaction
        from apps.fx.services import transfer_value
        return dict(
            reporting=transfer_value(r),
            **common,
            from_transaction_id=str(a.id),
            to_transaction_id=str(b.id),
            outgoing=facts(a),
            incoming=facts(b),
            actual_rate=(
                format(r.actual_rate, "f") if r.actual_rate is not None else None
            ),
            rate_direction="source_per_destination",
            processor_payout=a.account.type == "processor" and b.account.type == "bank"
        )
    a, b = r.original_transaction, r.refund_transaction
    return dict(
        **common,
        original_transaction_id=str(a.id),
        refund_transaction_id=str(b.id),
        original=facts(a),
        refund=facts(b),
        kind=r.kind,
        amount_original_currency=amount_string(
            r.amount_original_currency, a.currency.minor_units
        ),
        original_revision=r.original_allocation.revision,
        original_component_no=r.original_allocation.component_no,
        remaining_refundable=amount_string(
            bal_ref(r.original_allocation), a.currency.minor_units
        )
    )


def live(t):
    links = []
    for which, cls, q in (
        ("transfers", Transfer, Q(from_transaction=t) | Q(to_transaction=t)),
        ("refunds", Refund, Q(original_transaction=t) | Q(refund_transaction=t)),
    ):
        for r in cls.objects.filter(q, organization=t.organization).order_by(
            "created_at", "id"
        ):
            links.append(
                dict(type=which, id=str(r.id), state=r.state, revision=r.revision)
            )
    return links


def detail_fields(t):
    links = live(t)
    cur = [p for p in t.parts if p.revision == t.current_revision]
    kinds = set()
    for p in cur:
        if p.kind == "loan_principal" and not p.loan_id:
            kinds.add(p.kind)
        if p.kind in ("transfer", "refund_revenue", "refund_expense") and not any(
            x["type"] == ("transfers" if p.kind == "transfer" else "refunds")
            and x["state"] == "matched"
            for x in links
        ):
            kinds.add(p.kind)
    eligible = [
        dict(
            component_no=p.component_no,
            revision=p.revision,
            kind=p.kind,
            amount=amount_string(p.amount, t.currency.minor_units),
            remaining=amount_string(bal_ref(p), t.currency.minor_units),
        )
        for p in cur
        if (
            (p.kind == "operating_revenue" and p.amount > 0)
            or (p.kind == "operating_expense" and p.amount < 0)
        )
        and t.status == "posted"
        and not t.reverses_id
    ]
    return dict(
        relationships=links,
        unresolved_kinds=sorted(kinds),
        refundable_components=eligible,
    )


def listing(user, org_id, which, request):
    org = membership(user, org_id).organization
    args = request.query_params
    allowed = (
        {"cursor", "limit", "status", "direction", "currency"}
        if which == "loans"
        else {"cursor", "limit", "from", "to_exclusive", "state"}
    )
    if set(args) - allowed:
        raise ValidationError("Unsupported relationship filter.")
    q = MODELS[which].objects.filter(organization=org)
    if which == "loans":
        q = q.select_related("currency", "organization")
        for k, opts in (
            ("status", ("open", "closed")),
            ("direction", ("borrowed", "lent")),
        ):
            if k in args:
                q = q.filter(**{k: base.choice(args, k, opts)})
        if "currency" in args:
            q = q.filter(currency_id=args["currency"])
    else:
        if "state" in args:
            q = q.filter(state=base.choice(args, "state", ("matched", "unmatched")))
        dates = {}
        for k, op in (("from", "gte"), ("to_exclusive", "lt")):
            if k in args:
                dates[k] = base.localdate(args[k], k)
                q = q.filter(
                    **{
                        (
                            "from_transaction__effective_at__"
                            if which == "transfers"
                            else "refund_transaction__effective_at__"
                        )
                        + op: datetime.combine(
                            dates[k], time.min, ZoneInfo(org.timezone)
                        )
                    }
                )
        if len(dates) == 2 and dates["from"] >= dates["to_exclusive"]:
            raise ValidationError("End must follow start.")
    return page(request, q, lambda x: info(x, False))


def posted(org, id):
    t = tx.scoped(org.id, tx.uid(id))
    if t.status != "posted" or t.reverses_id:
        conflict("Choose an original posted movement, not a void or compensation.")
    tx.active(t.account)
    return t


def whole(t, kind):
    return any(
        p.revision == t.current_revision and p.amount == t.amount and p.kind == kind
        for p in t.parts
    )


def terms(org, data):
    required = {"name", "direction", "currency", "opening_principal", "opening_date"}
    base.fields(data, required | {"counterparty"}, required)
    c = base.currency_for(data["currency"])
    d = base.localdate(data["opening_date"], "opening_date")
    if d > timezone.localdate(timezone=ZoneInfo(org.timezone)):
        raise ValidationError("Opening date is in the future.")
    try:
        value = parse_amount(
            data["opening_principal"], c.minor_units, allow_negative=False
        )
    except ValueError as e:
        raise ValidationError({"opening_principal": str(e)})
    return dict(
        name=base.name_for(data["name"]),
        direction=base.choice(data, "direction", ("borrowed", "lent")),
        currency=c,
        opening_principal=value,
        opening_date=d,
        opening_timezone=org.timezone,
        counterparty=(
            tx.string(data["counterparty"], "counterparty", 160)
            if data.get("counterparty")
            else ""
        ),
    )


def transfer_terms(org, d):
    required = {"from_transaction_id", "to_transaction_id"}
    base.fields(d, required | {"actual_rate"}, required)
    a, b = posted(org, d["from_transaction_id"]), posted(org, d["to_transaction_id"])
    require_unallocated(a)
    require_unallocated(b)
    if (
        a.account_id == b.account_id
        or a.amount >= 0
        or b.amount <= 0
        or not whole(a, "transfer")
        or not whole(b, "transfer")
    ):
        conflict(
            "Choose separate outgoing and incoming whole transfer-classified legs."
        )
    if legacy_flags(a) or legacy_flags(b):
        conflict("A selected movement is already linked.")
    rate = None
    if a.currency_id == b.currency_id:
        if a.amount != -b.amount or d.get("actual_rate") is not None:
            conflict(
                "Same-currency principals must match exactly; record fees separately."
            )
    else:
        raw = d.get("actual_rate")
        if not isinstance(raw, str) or not RATE.fullmatch(raw) or Decimal(raw) <= 0:
            raise ValidationError(
                {
                    "actual_rate": "Supply the actual positive execution rate: source units per one destination unit (at most 14 decimals)."
                }
            )
        rate = Decimal(raw)
        with localcontext() as ctx:
            ctx.prec = 72
            if (b.amount * rate).quantize(
                Decimal(1).scaleb(-a.currency.minor_units), rounding=ROUND_HALF_EVEN
            ) != -a.amount:
                conflict("Execution rate does not reproduce the outgoing principal.")
    return dict(from_transaction=a, to_transaction=b, actual_rate=rate)


def refund_terms(org, d):
    required = {
        "original_transaction_id",
        "refund_transaction_id",
        "original_revision",
        "original_component_no",
        "amount_original_currency",
        "kind",
    }
    base.fields(d, required, required)
    a, b = posted(org, d["original_transaction_id"]), posted(
        org, d["refund_transaction_id"]
    )
    k = base.choice(d, "kind", ("customer", "supplier"))
    if (
        a.id == b.id
        or a.currency_id != b.currency_id
        or a.effective_at > b.effective_at
    ):
        conflict("Refund must follow its original and use the same currency.")
    if (
        type(d["original_revision"]) is not int
        or type(d["original_component_no"]) is not int
        or d["original_revision"] != a.current_revision
    ):
        raise base.Stale("Refresh the original allocation.")
    p = next(
        (
            p
            for p in a.parts
            if p.revision == a.current_revision
            and p.component_no == d["original_component_no"]
        ),
        None,
    )
    if (
        not p
        or p.kind != ("operating_revenue" if k == "customer" else "operating_expense")
        or not whole(b, "refund_revenue" if k == "customer" else "refund_expense")
        or (a.amount > 0) != (k == "customer")
        or (b.amount < 0) != (k == "customer")
    ):
        conflict("Wrong refund kind, original component or cash direction.")
    require_unallocated(a, p)
    require_unallocated(b)
    v = tx.exact(d["amount_original_currency"], a.currency)
    if v != abs(b.amount) or v > bal_ref(p) or legacy_flags(b):
        conflict(
            "Refund already linked, exceeds remaining amount, or does not match the recorded leg."
        )
    return dict(
        original_transaction=a,
        refund_transaction=b,
        kind=k,
        original_allocation=p,
        amount_original_currency=v,
    )


@transaction.atomic
def create(user, org_id, which, data, key, rid):
    org = base.writer(user, org_id)
    if (
        not isinstance(key, str)
        or not 16 <= len(key) <= 128
        or not key.isascii()
        or not key.isprintable()
    ):
        raise ValidationError(
            "An Idempotency-Key of 16–128 printable ASCII characters is required."
        )
    event = uuid.uuid5(org.id, str(user.id) + ":" + which + ":" + key)
    digest = tx.digest(data)
    old = (
        MODELS[which]
        .objects.filter(organization=org, author=user, event_id=event)
        .first()
    )
    if old:
        if old.payload_digest != digest:
            conflict("Creation identity already used for different input.")
        return info(old)

    def perform():
        kwargs = {"transfers": transfer_terms, "refunds": refund_terms, "loans": terms}[
            which
        ](org, data)
        r = MODELS[which].objects.create(
            organization=org,
            author=user,
            event_id=event,
            payload_digest=digest,
            **kwargs
        )
        base.bump(org)
        base.log(
            org,
            user,
            rid,
            {
                "transfers": "transfer.matched",
                "refunds": "refund.linked",
                "loans": "loan.created",
            }[which],
            r,
            after={"revision": 1, "digest": digest},
        )
        return info(r)

    return base.receipt(org, user, "create:" + which, key, data, perform)


@transaction.atomic
def change(user, org_id, which, pk, data, etag, key, rid):
    org = base.writer(user, org_id)
    r = lookup(org.id, which, pk)

    def perform():
        tx.guard(r, etag)
        if which == "loans":
            base.fields(data, {"name", "status", "reason"}, {"reason"})
            why = tx.string(data["reason"], "reason")
            if r.status != "open" or len(data) < 2:
                conflict("An open loan and a change are required.")
            if "name" in data:
                r.name = base.name_for(data["name"])
            if "status" in data:
                base.choice(data, "status", ("closed",))
                if principals(r)[0] != 0:
                    conflict("Only zero outstanding principal can be closed.")
                r.status = "closed"
            action = "loan.closed" if r.status == "closed" else "loan.updated"
        else:
            base.fields(data, {"reason"}, {"reason"})
            why = tx.string(data["reason"], "reason")
            if r.state != "matched":
                conflict("Relationship already inactive.")
            r.state = "unmatched"
            r.reason = why
            r.ended_by = user
            r.ended_at = timezone.now()
            action = "transfer.unmatched" if which == "transfers" else "refund.unlinked"
        r.revision += 1
        r.save()
        base.bump(org)
        base.log(
            org,
            user,
            rid,
            action,
            r,
            after={"revision": r.revision, "reason_digest": tx.digest(why)},
        )
        return info(r)

    return base.receipt(
        org,
        user,
        "correct:" + which + ":" + str(pk),
        key,
        {"body": data, "etag": etag},
        perform,
    )


def principal_changes(org, t, pieces, user, reason, rid):
    old = {p.loan_id for p in t.parts if p.revision == t.current_revision and p.loan_id}
    new = {p.loan_id for p in pieces if p.loan_id}
    if len(old) > 1:
        prior = {
            (p.loan_id, p.component_no, p.amount)
            for p in t.parts
            if p.revision == t.current_revision and p.loan_id
        }
        if any(
            (p.loan_id, p.component_no, p.amount) not in prior
            for p in pieces
            if p.loan_id
        ):
            conflict(
                "Unlink the affected principal components explicitly before reallocating a multi-loan split."
            )
    if old and new - old:
        conflict(
            "Remove previous loan associations in a separate reasoned revision before assigning another loan."
        )
    for lid in sorted(old | new):
        l = (
            Loan.objects.select_for_update()
            .select_related("currency")
            .get(organization=org, pk=lid)
        )
        if l.status != "open" or t.currency_id != l.currency_id:
            conflict("Choose an open loan in the movement currency.")
        if (
            timezone.localtime(t.effective_at, ZoneInfo(l.opening_timezone)).date()
            < l.opening_date
        ):
            conflict("Movement predates the loan opening.")
        events = [
            (t.effective_at, t.id, t.current_revision + 1, p.component_no, p.amount)
            for p in pieces
            if p.loan_id == lid
        ]
        principals(l, events, t.id)
        l.revision += 1
        l.save(update_fields=["revision", "updated_at"])
        base.log(
            org,
            user,
            rid,
            "loan.principal.corrected" if lid in old else "loan.principal.linked",
            l,
            after={
                "transaction": str(t.id),
                "revision": l.revision,
                "reason_digest": tx.digest(reason),
            },
        )
