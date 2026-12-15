"""Signed native events. Membership is checked under the same org lock as revocation.
An expiring receipt is an HTTP replay cache, never the permanent financial identity.
"""

from collections import defaultdict
from datetime import datetime, time
from decimal import Decimal, localcontext
import hashlib, json, uuid
from zoneinfo import ZoneInfo
from django.db import transaction as db
from django.db.models.functions import Coalesce
from apps.fx.models import ExchangeRateSnapshot
from django.db.models import (
    Func,
    BigIntegerField,
    Q,
    F,
    Sum,
    Exists,
    OuterRef,
    Prefetch,
)
from django.utils import timezone
from rest_framework.exceptions import NotFound, ValidationError
from apps.accounts import services as base
from apps.accounts.money import parse_amount, amount_string, add_native
from apps.accounts.models import FinancialAccount
from apps.ingestion.models import Transaction as Tx, TransactionSource as Source, STATES
from apps.organizations.services import membership
from .models import (
    TransactionClassification as Allocation,
    TransactionCategory as Category,
    KINDS,
    NAMED,
    UNRESOLVED,
)


def uid(value):
    try:
        return uuid.UUID(str(value))
    except (ValueError, TypeError):
        raise ValidationError("Expected a UUID.")


def string(raw, key, n=500):
    if (
        not isinstance(raw, str)
        or not 1 <= len(raw.strip()) <= n
        or any(ord(c) < 32 for c in raw)
    ):
        raise ValidationError(
            {key: "A nonempty, single-line text within the length limit is required."}
        )
    return raw.strip()


def exact(raw, currency):
    try:
        return parse_amount(
            raw, currency.minor_units, allow_negative=True, allow_zero=False
        )
    except ValueError as e:
        raise ValidationError({"amount": str(e)})


def digest(raw):
    return hashlib.sha256(
        json.dumps(
            raw, sort_keys=True, separators=(",", ":"), ensure_ascii=True
        ).encode()
    ).hexdigest()


def guard(row, etag):
    visible_revision = getattr(row, "public_revision", row.revision)
    if etag != f'"{visible_revision}"':
        raise base.Stale("Refresh before editing; the revision is stale.")


def active(a):
    if a.state != "active":
        raise base.Conflict("Archived accounts are read-only.")


def revision_bump(org, a=None):
    base.bump(org)
    if a:
        FinancialAccount.objects.filter(organization=org, pk=a.pk).update(
            revision=F("revision") + 1
        )


def category_data(c):
    return {
        "id": str(c.id),
        "name": c.name,
        "kind": c.kind,
        "archived": c.archived_at is not None,
        "revision": c.revision,
    }


def allocations(q):
    return q.select_related("category").order_by("revision", "component_no")


def txquery(org, detail=True):
    q = Tx.objects.filter(organization_id=org).select_related(
        "source__provider_event", "currency", "account", "compensation"
    )
    q = q.annotate(
        public_revision=F("revision")
        + Func(F("id"), function="fin53_rel_changes", output_field=BigIntegerField())
        + Func(F("id"), function="fin56_link_changes", output_field=BigIntegerField())
        + Coalesce(ExchangeRateSnapshot.objects.filter(transaction_id=OuterRef("pk")).order_by("-revision").values("revision")[:1],1) - 1
    )
    if detail:
        return q.prefetch_related(
            Prefetch(
                "allocations",
                queryset=allocations(Allocation.objects.all()),
                to_attr="parts",
            )
        )
    current = Allocation.objects.filter(
        transaction_id=OuterRef("pk"), revision=OuterRef("current_revision")
    )
    return q.annotate(
        has_unknown=Exists(current.filter(kind="unclassified")),
        has_known=Exists(current.exclude(kind="unclassified")),
    )


def scoped(org, pk):
    row = txquery(org).filter(pk=pk).first()
    if row is None:
        raise NotFound("Transaction not found.")
    return row


def component(p, units):
    c = {
        "component_no": p.component_no,
        "amount": amount_string(p.amount, units),
        "kind": p.kind,
    }
    if p.loan_id:
        c["loan_id"] = str(p.loan_id)
    if p.category_id:
        c["category_id"] = str(p.category_id)
    return c


def serialized(t, details=False, *, link_token=None):
    units = t.currency.minor_units
    if hasattr(t, "has_unknown"):
        kinds = set()
        state = (
            ("partial" if t.has_known else "unclassified")
            if t.has_unknown
            else "classified"
        )
    else:
        kinds = {p.kind for p in t.parts if p.revision == t.current_revision}
        state = (
            "unclassified"
            if kinds == {"unclassified"}
            else ("partial" if "unclassified" in kinds else "classified")
        )
    out = {
        "id": str(t.id),
        "account_id": str(t.account_id),
        "description": t.description,
        "effective_at": t.effective_at.isoformat(),
        "amount": amount_string(t.amount, units),
        "currency": t.currency_id,
        "status": t.status,
        "revision": getattr(t, "public_revision", t.revision),
        "current_revision": t.current_revision,
        "source_id": str(t.source_id),
        "classification_state": state,
        "reverses_id": str(t.reverses_id) if t.reverses_id else None,
        "compensation_id": (
            str(t.compensation.id) if hasattr(t, "compensation") else None
        ),
    }
    if t.source.provider_event_id:
        from apps.integration.event_seal import lineage
        out["source_type"] = t.source.source_type
        out["provider_lineage"] = lineage(t.source.provider_event)
    if details:
        if t.counterparty:
            out["counterparty"] = t.counterparty
        s = t.source
        out["source"] = {
            "id": str(s.id),
            "type": s.source_type,
            "event_id": str(s.event_id),
            "fingerprint": s.fingerprint,
            "first_seen_at": s.created_at.isoformat(),
            "original_amount": amount_string(s.original_amount, units),
            "currency": s.currency_id,
            "author_id": str(s.author_id),
        }
        if s.provider_event_id:
            out["source"]["provider_lineage"] = out["provider_lineage"]
        if s.import_record_id:
            row=s.import_record
            out["source"]["import_lineage"]={"batch_id":str(row.batch_id),"row":row.coordinate,"worksheet":row.sheet,"record_id":str(row.pk),"row_hash":row.row_hash,"preview_revision":row.preview.version}
        history = {}
        for p in t.parts:
            if p.revision > t.current_revision:
                continue
            r = history.setdefault(
                p.revision,
                {
                    "revision": p.revision,
                    "reason": p.reason,
                    "author_id": str(p.author_id),
                    "at": p.created_at.isoformat(),
                    "allocations": [],
                },
            )
            r["allocations"].append(component(p, units))
        out["history"] = list(history.values())
        from .relationships import detail_fields

        out.update(detail_fields(t))
        from apps.fx.services import facts
        from .obligation_dependencies import payment_fields
        out["valuation"] = facts(t)
        out.update(payment_fields(t, out["valuation"], link_token))
        # A partial payment allocation protects its whole original *component*
        # from refund attribution; other split components remain independently usable.
        allocated = {r["component_no"] for r in out["settlement_components"] if Decimal(r["allocated_native"]) > 0}
        out["refundable_components"] = [c for c in out["refundable_components"] if c["component_no"] not in allocated]
        out["voided_at"] = t.voided_at.isoformat() if t.voided_at else None
    return out


@db.atomic
def read(user, org, pk, params=None):
    from .obligation_dependencies import read_token
    from .obligation_reads import authorized_org

    authorized_org(user, org)
    return serialized(scoped(org, pk), True, link_token=read_token(params, "transactions"))


def post_records(
    org,
    user,
    account,
    event,
    payload,
    amount,
    when,
    description,
    reason,
    request_id,
    reverses=None,
    counterparty=None,
    *, import_record=None, provider_event=None,
):
    if import_record is not None and provider_event is not None:
        raise ValidationError("Exactly one source origin is allowed.")
    if provider_event is not None:
        origin = "provider_reversal" if reverses else "provider"
    elif import_record is not None:
        origin = "import_reversal" if reverses else "statement"
    else:
        origin = "manual"
    if reverses is None:
        from apps.billing.quota import admit_original
        admit_original(org, user, event)
    src = Source.objects.create(
        organization=org,
        account=account,
        currency_id=account.currency_id,
        original_amount=amount,
        source_type=origin,
        provider_event=provider_event,
        import_record=import_record,
        event_id=event,
        author=user,
        fingerprint=digest([str(org.pk), str(account.pk), str(event)]),
        payload_digest=(provider_event.fact_digest if provider_event else import_record.fact_hash if import_record and not reverses else digest(payload)),
    )
    t = Tx.objects.create(
        organization=org,
        account=account,
        currency_id=account.currency_id,
        source=src,
        amount=amount,
        effective_at=when,
        description=description,
        counterparty=counterparty,
        reverses=reverses,
    )
    Allocation.objects.create(
        organization=org,
        transaction=t,
        revision=1,
        component_no=1,
        amount=amount,
        kind="unclassified",
        author=user,
        reason=reason,
    )
    for action, obj, facts in [
        ("source.created", src, {"event": str(event), "fingerprint": src.fingerprint}),
        (
            "transaction.created",
            t,
            {"source": str(src.id), "digest": src.payload_digest},
        ),
        ("classification.created", t, {"revision": 1}),
    ]:
        base.log(org, user, request_id, action, obj, after=facts)
    from apps.fx.services import initial
    initial(org,t,user,request_id)
    return t


@db.atomic
def create(user, org_id, data, key, request_id):
    org = base.writer(user, org_id)
    required = {"account_id", "effective_at", "amount", "currency", "description"}
    base.fields(data, required | {"event_id", "reason", "counterparty"}, required)
    a = base.get_account(org_id, uid(data["account_id"]))
    if data["currency"] != a.currency_id:
        raise ValidationError({"currency": "Must match account currency."})
    when = base.timestamp(data["effective_at"])
    amount = exact(data["amount"], a.currency)
    desc = string(data["description"], "description")
    party = (
        string(data["counterparty"], "counterparty", 160)
        if "counterparty" in data
        else None
    )
    reason = string(data["reason"], "reason") if "reason" in data else "Manual entry"
    # Legacy clients derive a permanent actor+organization-specific ID from the retry key.
    event = (
        uid(data["event_id"])
        if "event_id" in data
        else uuid.uuid5(org.pk, str(user.pk) + ":manual:" + str(key))
    )
    payload = {
        "event": str(event),
        "account": str(a.id),
        "currency": a.currency_id,
        "time": when.isoformat(),
        "amount": amount_string(amount, a.currency.minor_units),
        "description": desc,
        "reason": reason,
    }
    if party:
        payload["counterparty"] = party

    def perform():
        prior = Source.objects.filter(organization=org, event_id=event).first()
        if prior:
            if prior.author_id != user.pk or prior.payload_digest != digest(payload):
                raise base.Conflict("Permanent event identity was already used.")
            return serialized(scoped(org.id, prior.movement.id), True)
        active(a)
        if (
            not a.currency.enabled
            or when > timezone.now()
            or when.astimezone(ZoneInfo(a.opening_timezone)).date() < a.opened_at
        ):
            raise ValidationError(
                "Posting must be in enabled native currency, from opening local midnight through now."
            )
        t = post_records(
            org,
            user,
            a,
            event,
            payload,
            amount,
            when,
            desc,
            reason,
            request_id,
            counterparty=party,
        )
        revision_bump(org, a)
        return serialized(scoped(org.id, t.pk), True)

    return base.receipt(org, user, "transactions", key, payload, perform)


@db.atomic
def classify(user, org_id, pk, data, etag, key, request_id):
    org = base.writer(user, org_id)
    t = scoped(org.id, pk)
    required = {"expected_revision", "allocations", "reason"}
    base.fields(data, required, required)
    reason = string(data["reason"], "reason")

    def perform():
        guard(t, etag)
        active(t.account)
        if (
            type(data["expected_revision"]) is not int
            or data["expected_revision"] != t.current_revision
        ):
            raise base.Stale("Stale classification.")
        if t.status != "posted" or t.reverses_id:
            raise base.Conflict("Only posted original events are classifiable.")
        from . import relationships as rel

        rel.require_unallocated(t)
        if rel.legacy_flags(t):
            raise base.Conflict(
                "Unlink confirmed relationships before reclassifying this movement."
            )
        raw = data["allocations"]
        if not isinstance(raw, list) or not 1 <= len(raw) <= 100:
            raise ValidationError("Provide 1–100 signed components.")
        pieces = []
        seen = set()
        for p in raw:
            base.fields(
                p,
                {"component_no", "amount", "kind", "category_id", "loan_id"},
                {"component_no", "amount", "kind"},
            )
            n = p["component_no"]
            if type(n) is not int or not 1 <= n <= 32767 or n in seen:
                raise ValidationError("Duplicate or invalid component number.")
            seen.add(n)
            k = base.choice(p, "kind", KINDS)
            v = exact(p["amount"], t.currency)
            if (v < 0) != (t.amount < 0):
                raise ValidationError("Components must have the transaction sign.")
            c = None
            if "category_id" in p:
                c = Category.objects.filter(
                    pk=uid(p["category_id"]),
                    organization=org,
                    kind=k,
                    archived_at__isnull=True,
                ).first()
                if c is None:
                    raise ValidationError(
                        {
                            "category_id": "Choose an active compatible category in this workspace."
                        }
                    )
            loan = None
            if "loan_id" in p:
                if k != "loan_principal":
                    raise ValidationError(
                        "A loan reference is permitted only on principal."
                    )
                loan = rel.Loan.objects.filter(
                    organization=org, pk=uid(p["loan_id"])
                ).first()
                if not loan:
                    raise ValidationError(
                        {"loan_id": "Choose an open loan in this workspace."}
                    )
            pieces.append(
                Allocation(
                    organization=org,
                    transaction=t,
                    revision=t.current_revision + 1,
                    component_no=n,
                    amount=v,
                    kind=k,
                    category=c,
                    loan=loan,
                    author=user,
                    reason=reason,
                )
            )
        with localcontext() as ctx:
            ctx.prec = 40
            if sum(p.amount for p in pieces) != t.amount:
                raise ValidationError("Allocations must exactly equal the movement.")
        rel.principal_changes(org, t, pieces, user, reason, request_id)
        old = t.current_revision
        t.current_revision += 1
        t.revision += 1
        t.save(update_fields=["current_revision", "revision"])
        Allocation.objects.bulk_create(pieces)
        revision_bump(org)
        base.log(
            org,
            user,
            request_id,
            "classification.corrected",
            t,
            before={"revision": old},
            after={"revision": t.current_revision, "digest": digest(data)},
        )
        out = serialized(scoped(org_id, pk), True)
        return {
            "transaction": out,
            "revision": t.current_revision,
            "allocations": out["history"][-1]["allocations"],
        }

    return base.receipt(
        org, user, "classify:" + str(pk), key, {"body": data, "etag": etag}, perform
    )


@db.atomic
def void(user, org_id, pk, data, etag, key, request_id):
    org = base.writer(user, org_id)
    t = scoped(org.id, pk)
    base.fields(data, {"reason"}, {"reason"})
    reason = string(data["reason"], "reason")

    def perform():
        guard(t, etag)
        active(t.account)
        if t.status != "posted" or t.reverses_id or t.source.source_type != "manual":
            raise base.Conflict(
                "Only original posted manual events can be voided once."
            )
        from .relationships import legacy_flags, require_unallocated

        require_unallocated(t)
        if legacy_flags(t) or any(
            p.loan_id and p.revision == t.current_revision for p in t.parts
        ):
            raise base.Conflict(
                "Unlink verified relationships before voiding this movement."
            )
        when = timezone.now()
        event = uuid.uuid5(t.pk, "manual-compensation")
        rev = post_records(
            org,
            user,
            t.account,
            event,
            {"reverses": str(t.id), "reason": reason},
            -t.amount,
            when,
            "Reversal: " + t.description[:490],
            reason,
            request_id,
            t,
        )
        t.status = "voided"
        t.voided_at = when
        t.revision += 1
        t.save(update_fields=["status", "voided_at", "revision"])
        base.log(
            org,
            user,
            request_id,
            "transaction.compensated",
            t,
            after={"reversal": str(rev.pk), "reason_digest": digest(reason)},
        )
        revision_bump(org, t.account)
        return serialized(scoped(org_id, pk), True)

    return base.receipt(
        org, user, "void:" + str(pk), key, {"body": data, "etag": etag}, perform
    )


def categories(user, org_id, query):
    membership(user, org_id)
    q = Category.objects.filter(organization_id=org_id)
    if set(query) - {"kind", "cursor", "limit"}:
        raise ValidationError("Unknown category filter.")
    if "kind" in query:
        q = q.filter(kind=base.choice(query, "kind", NAMED))
    return q


def check_name(org, kind, name, exclude=None):
    if (
        Category.objects.filter(
            organization=org, kind=kind, name__iexact=name, archived_at__isnull=True
        )
        .exclude(pk=exclude)
        .exists()
    ):
        raise base.Conflict("An active category of this kind already uses that name.")


@db.atomic
def add_category(user, org_id, data, key, rid):
    org = base.writer(user, org_id)
    base.fields(data, {"name", "kind"}, {"name", "kind"})
    name = string(data["name"], "name", 120)
    kind = base.choice(data, "kind", NAMED)

    def perform():
        check_name(org, kind, name)
        c = Category.objects.create(organization=org, kind=kind, name=name)
        base.log(org, user, rid, "category.created", c, after=category_data(c))
        revision_bump(org)
        return category_data(c)

    return base.receipt(
        org, user, "categories", key, {"name": name, "kind": kind}, perform
    )


@db.atomic
def edit_category(user, org_id, pk, data, etag, rid):
    org = base.writer(user, org_id)
    c = Category.objects.filter(organization=org, pk=pk).first()
    if c is None:
        raise NotFound("Category not found.")
    guard(c, etag)
    base.fields(data, {"name", "archived"}, {"name", "archived"})
    name = string(data["name"], "name", 120)
    if type(data["archived"]) is not bool:
        raise ValidationError({"archived": "Boolean required."})
    if c.archived_at is not None:
        raise base.Conflict("Archived category is read-only.")
    if not data["archived"]:
        check_name(org, c.kind, name, c.pk)
    before = category_data(c)
    if name != c.name or data["archived"]:
        c.name = name
        c.archived_at = timezone.now() if data["archived"] else None
        c.revision += 1
        c.save()
        if before["name"] != c.name:
            base.log(
                org,
                user,
                rid,
                "category.renamed",
                c,
                before=before,
                after=category_data(c),
            )
        if c.archived_at:
            base.log(
                org,
                user,
                rid,
                "category.archived",
                c,
                before=before,
                after=category_data(c),
            )
        revision_bump(org)
    return category_data(c)


@db.atomic
def listing(user, org_id, query):
    from .obligation_reads import authorized_org

    org = authorized_org(user, org_id)
    if set(query) - {
        "from",
        "to_exclusive",
        "kind",
        "status",
        "account_id",
        "needs_classification",
        "candidate",
        "limit",
        "cursor",
    }:
        raise ValidationError("Unknown transaction filter.")
    q = txquery(org_id, detail=False)
    if "candidate" in query:
        from .relationships import Transfer, Refund

        choices = {
            "transfer_out": ("transfer", -1),
            "transfer_in": ("transfer", 1),
            "customer_original": ("operating_revenue", 1),
            "supplier_original": ("operating_expense", -1),
            "customer_refund": ("refund_revenue", -1),
            "supplier_refund": ("refund_expense", 1),
        }
        purpose = base.choice(query, "candidate", choices)
        kind, sign = choices[purpose]
        parts = Allocation.objects.filter(
            transaction_id=OuterRef("pk"),
            revision=OuterRef("current_revision"),
            kind=kind,
        )
        from .obligation_dependencies import active_links
        if purpose.endswith("_original"):
            parts = parts.exclude(Exists(active_links(org.id).filter(classification_id=OuterRef("pk"))))
        else:
            parts = parts.filter(amount=F("transaction__amount"))
            q = q.exclude(Exists(active_links(org.id).filter(transaction_id=OuterRef("pk"))))
        q = q.filter(
            Exists(parts),
            status="posted",
            reverses__isnull=True,
            account__state="active",
            **({"amount__gt": 0} if sign > 0 else {"amount__lt": 0}),
        )
        if purpose.startswith("transfer"):
            q = q.exclude(
                Exists(
                    Transfer.objects.filter(organization=org, state="matched").filter(
                        Q(from_transaction_id=OuterRef("pk"))
                        | Q(to_transaction_id=OuterRef("pk"))
                    )
                )
            )
        if purpose.endswith("_refund"):
            q = q.exclude(
                Exists(
                    Refund.objects.filter(
                        organization=org,
                        state="matched",
                        refund_transaction_id=OuterRef("pk"),
                    )
                )
            )
    if "account_id" in query:
        aid = uid(query["account_id"])
        base.get_account(org_id, aid)
        q = q.filter(account_id=aid)
    if "needs_classification" in query:
        if query["needs_classification"] not in ("true", "false"):
            raise ValidationError("Invalid review queue flag.")
        if query["needs_classification"] == "true":
            q = q.filter(
                has_unknown=True,
                status="posted",
                reverses_id__isnull=True,
                account__state="active",
            )
    if "status" in query:
        q = q.filter(status=base.choice(query, "status", STATES))
    if "kind" in query:
        q = q.filter(
            Exists(
                Allocation.objects.filter(
                    transaction_id=OuterRef("pk"),
                    revision=OuterRef("current_revision"),
                    kind=base.choice(query, "kind", KINDS),
                )
            )
        )
    ends = {}
    for k, op in [("from", "gte"), ("to_exclusive", "lt")]:
        if k in query:
            ends[k] = base.localdate(query[k], k)
            q = q.filter(
                **{
                    "effective_at__"
                    + op: datetime.combine(ends[k], time.min, ZoneInfo(org.timezone))
                }
            )
    if len(ends) == 2 and ends["from"] >= ends["to_exclusive"]:
        raise ValidationError("End must follow start.")
    try:
        limit = int(query.get("limit", 50))
        if not 1 <= limit <= 100:
            raise ValueError
        if query.get("cursor"):
            at, id_ = query["cursor"].rsplit("|", 1)
            at = base.timestamp(at)
            id_ = uid(id_)
            q = q.filter(Q(effective_at__lt=at) | Q(effective_at=at, pk__lt=id_))
    except (TypeError, ValueError):
        raise ValidationError("Invalid limit or cursor.")
    rows = list(q.order_by("-effective_at", "-id")[: limit + 1])
    return {
        "items": [serialized(x) for x in rows[:limit]],
        "meta": (
            {
                "next_cursor": rows[limit - 1].effective_at.isoformat()
                + "|"
                + str(rows[limit - 1].pk)
            }
            if len(rows) > limit
            else {}
        ),
    }


def ledger(a, at=None):
    at = at or timezone.now()
    beginning = datetime.combine(
        a.opening.effective_on, time.min, ZoneInfo(a.opening_timezone)
    )
    if at < beginning or at > timezone.now():
        raise ValidationError("Ledger time must be between opening and now.")
    # Voided original stays in the sum; its separately dated reversal cancels it only from that instant.
    q = Tx.objects.filter(
        organization_id=a.organization_id,
        account=a,
        status__in=["posted", "voided"],
        effective_at__lte=at,
    )
    vals = q.aggregate(
        inflows=Sum("amount", filter=Q(amount__gt=0)),
        outflows=Sum("amount", filter=Q(amount__lt=0)),
    )
    code = a.currency_id
    i = vals["inflows"] or Decimal(0)
    o = vals["outflows"] or Decimal(0)
    net = add_native((code, i), (code, o))
    closing = add_native((code, a.opening.amount), net)[1]
    fmt = lambda v: amount_string(v, a.currency.minor_units)
    return {
        "amount": fmt(closing),
        "currency": code,
        "inflows": fmt(i),
        "outflows": fmt(o),
        "net": fmt(net[1]),
        "coverage": "not_assessed",
        "opening_id": str(a.opening.pk),
        "as_of": at.isoformat(),
    }
