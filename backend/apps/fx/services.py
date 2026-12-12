"""Financial flow valuation. Selection writes only under the organization's existing lock.
A read can reproduce a pinned revision, never select a replacement or call a provider.
"""

import uuid
from datetime import date
from decimal import Decimal, localcontext
from zoneinfo import ZoneInfo
from django.conf import settings
from django.db import transaction
from django.db.models import Q, Exists, OuterRef
from django.db.models.functions import Coalesce
from django.utils import timezone
from rest_framework.exceptions import ValidationError, NotFound
from apps.accounts import services as core
from apps.accounts.money import amount_string
from apps.finance import services as posting
from apps.finance.models import Transfer
from apps.ingestion.models import Transaction as Movement
from apps.organizations.services import membership
from .models import Currency, ExchangeRate as Ref, ExchangeRateSnapshot as Snap
from .provider import SUPPORTED, Quote
from .arithmetic import read_rate, converted, reciprocal, distribute, POLICY

DIRECTION = "target_per_source"


def provider_ids():
    return ["ECB", "DEMO"] if getattr(settings, "FX_FIXTURE_MODE", False) else ["ECB"]


@transaction.atomic
def ingest(q: Quote):
    """Trusted management command only. No tenant body/provenance accepted."""
    if (
        q.provider not in provider_ids()
        or q.source == q.target
        or q.effective != q.requested
        or type(q.effective) is not date
        or q.effective > timezone.localdate()
    ):
        raise ValueError("Invalid provider, pair or observation date.")
    import re

    if not re.fullmatch("[a-f0-9]{64}", q.digest) or not re.fullmatch(
        "[A-Za-z0-9_.:-]{1,96}", q.revision
    ):
        raise ValueError("Invalid public source identity.")
    if q.published and (timezone.is_naive(q.published) or q.published > timezone.now()):
        raise ValueError("Invalid publication time.")
    rate = read_rate(q.rate)
    # Stable lock order also serializes identical insertions and exponent changes.
    currencies = list(
        Currency.objects.select_for_update()
        .filter(pk__in=[q.source, q.target])
        .order_by("pk")
    )
    if len(currencies) != 2 or not all(c.enabled for c in currencies):
        raise ValueError("Unsupported or disabled currency.")
    identity = dict(
        provider=q.provider,
        source_currency_id=q.source,
        target_currency_id=q.target,
        effective_on=q.effective,
        source_revision=q.revision,
    )
    row, created = Ref.objects.get_or_create(
        **identity,
        defaults=dict(rate=rate, payload_digest=q.digest, published_at=q.published),
    )
    if (
        row.rate != rate
        or row.payload_digest != q.digest
        or row.published_at != q.published
    ):
        raise ValueError("Conflicting public source revision.")
    if created:
        from django.db import connection
        from apps.audit.services import append as audit

        # Global stream has no organization row to lock. Serialize all public ingesters.
        with connection.cursor() as c:
            c.execute("SELECT pg_advisory_xact_lock(54004107)")
        audit(
            organization=None,
            actor=None,
            action="fx.reference_ingested",
            subject_type="exchangerate",
            subject_id=row.pk,
            request_id=uuid.uuid4(),
            after={"provider": q.provider, "digest": q.digest},
        )
    return row, created


def ref_data(x):
    return dict(
        id=str(x.id),
        kind="reference",
        scope="global",
        from_currency=x.source_currency_id,
        to_currency=x.target_currency_id,
        direction=DIRECTION,
        rate=format(x.rate, "f"),
        effective_on=x.effective_on.isoformat(),
        published_at=x.published_at.isoformat() if x.published_at else None,
        recorded_at=x.recorded_at.isoformat(),
        provider=x.provider,
        source_revision=x.source_revision,
        digest=x.payload_digest,
    )


def reference(src, dst, day, cutoff):
    # Business date and knowledge time are independent. ECB takes precedence over explicitly marked test data.
    ready = Ref.objects.filter(
        source_currency_id=src,
        target_currency_id=dst,
        effective_on=day,
        recorded_at__lte=cutoff,
    ).filter(Q(published_at__isnull=True) | Q(published_at__lte=cutoff))
    for p in provider_ids():
        row = (
            ready.filter(provider=p)
            .order_by(
                Coalesce("published_at", "recorded_at").desc(),
                "-recorded_at",
                "-source_revision",
                "-id",
            )
            .first()
        )
        if row:
            return row
    return None


def direct_trade(t, dst):
    if t.currency_id == dst:
        return None
    return (
        Transfer.objects.filter(
            organization_id=t.organization_id,
            state="matched",
            actual_rate__isnull=False,
        )
        .select_related("from_transaction", "to_transaction")
        .filter(
            Q(from_transaction=t, to_transaction__currency_id=dst)
            | Q(to_transaction=t, from_transaction__currency_id=dst)
        )
        .first()
    )


def choice(t, dst, day, cutoff, manual=None):
    if dst == t.currency_id:
        return dict(kind="identity", rate=Decimal(1), method="identity")
    link = direct_trade(t, dst)
    if link:
        if manual is not None:
            raise core.Conflict("Confirmed execution evidence cannot be overridden.")
        inv = link.from_transaction_id == t.id
        try:
            r = reciprocal(link.actual_rate) if inv else link.actual_rate
        except ValueError:
            return dict(
                kind="missing",
                unavailable_reason="unapproved_derivation",
                method="inverse_execution",
            )
        return dict(
            kind="actual",
            rate=r,
            transfer=link,
            transfer_revision=link.revision,
            method="inverse_execution" if inv else "direct_execution",
        )
    if manual is not None:
        return dict(kind="manual", rate=manual, method="authorized_manual")
    ref = reference(t.currency_id, dst, day, cutoff)
    if ref:
        return dict(
            kind="reference", rate=ref.rate, reference=ref, method="direct_reference"
        )
    reason = (
        "historical_rate_missing"
        if t.currency_id == "EUR" and dst in SUPPORTED
        else "unsupported_pair"
    )
    from .availability import recent

    last_check = recent(t.currency_id, dst, day)
    if last_check is not None:
        reason = last_check["code"]
    return dict(
        kind="missing", unavailable_reason=reason, method="no_eligible_evidence"
    )


def latest(t):
    return (
        Snap.objects.filter(organization_id=t.organization_id, transaction=t)
        .select_related("reference", "transfer")
        .order_by("-revision")
        .first()
    )


def snap_data(s):
    return dict(
        id=str(s.id),
        transaction_id=str(s.transaction_id),
        source_id=str(s.source_id),
        revision=s.revision,
        kind=s.kind,
        scope="transaction",
        direction=DIRECTION,
        original_amount=amount_string(s.original_amount, s.source_units),
        from_currency=s.source_currency_id,
        to_currency=s.target_currency_id,
        source_units=s.source_units,
        target_units=s.target_units,
        rate=format(s.rate, "f") if s.rate is not None else None,
        rate_on=s.rate_on.isoformat() if s.rate_on else None,
        base_amount=(
            amount_string(s.base_amount, s.target_units)
            if s.base_amount is not None
            else None
        ),
        business_date=s.business_date.isoformat(),
        reporting_timezone=s.reporting_timezone,
        effective_at=s.effective_at.isoformat(),
        created_at=s.created_at.isoformat(),
        policy=s.policy,
        method=s.method,
        reason_code=s.unavailable_reason or None,
        reason=s.reason,
        classification_revision=s.classification_revision,
        org_revision=s.org_revision,
        supersedes_id=str(s.supersedes_id) if s.supersedes_id else None,
        actor_id=str(s.actor_id) if s.actor_id else None,
        reference=ref_data(s.reference) if s.reference_id else None,
        transfer_id=str(s.transfer_id) if s.transfer_id else None,
        transfer_revision=s.transfer_revision,
    )


def append(
    org,
    t,
    user,
    rid,
    *,
    event,
    digest,
    why,
    previous=None,
    legacy=False,
    manual=None,
    bump=True,
):
    if t.status not in ("posted", "voided"):
        raise core.Conflict("Pending movement is not eligible.")
    if manual is not None and t.currency_id == org.base_currency_id:
        raise core.Conflict("Identity has no override.")
    zone = (
        previous.reporting_timezone
        if previous
        else (t.account.opening_timezone if legacy else org.timezone)
    )
    day = t.effective_at.astimezone(ZoneInfo(zone)).date()
    clock = timezone.now()
    evidence = choice(t, org.base_currency_id, day, clock, manual)
    if evidence["kind"] != "missing":
        try:
            evidence["base_amount"] = converted(
                t.amount, evidence["rate"], org.base_currency.minor_units
            )
        except ValueError:
            if manual is not None:
                raise ValidationError(
                    {"rate": "Converted posting exceeds numeric(24,8)."}
                )
            evidence = dict(
                kind="missing",
                unavailable_reason="amount_overflow",
                method="not_representable",
            )
        else:
            evidence["rate_on"] = day
    if (
        previous
        and previous.kind == "manual"
        and manual is None
        and evidence["kind"] == "missing"
    ):
        raise core.Conflict(
            "No eligible replacement. The approved manual valuation is unchanged."
        )
    # Do not create a new revision for the exact same evidence at a background/explicit resolution.
    if (
        previous
        and manual is None
        and previous.kind == evidence["kind"]
        and previous.rate == evidence.get("rate")
        and previous.reference_id == getattr(evidence.get("reference"), "id", None)
        and previous.transfer_id == getattr(evidence.get("transfer"), "id", None)
        and previous.unavailable_reason == evidence.get("unavailable_reason", "")
    ):
        return previous, False
    s = Snap.objects.create(
        organization=org,
        transaction=t,
        source_id=t.source_id,
        source_currency_id=t.currency_id,
        target_currency_id=org.base_currency_id,
        original_amount=t.amount,
        source_units=t.currency.minor_units,
        target_units=org.base_currency.minor_units,
        effective_at=t.effective_at,
        reporting_timezone=zone,
        business_date=day,
        supersedes=previous,
        revision=(previous.revision + 1 if previous else 1),
        classification_revision=t.current_revision,
        org_revision=org.data_revision + 1,
        created_at=clock,
        actor=user,
        reason=why,
        event_id=event,
        request_digest=digest,
        policy=POLICY,
        **evidence,
    )
    if bump:
        core.bump(org)
        org.data_revision += 1
    core.log(
        org,
        user,
        rid,
        "fx.superseded" if previous else "fx.selected",
        s,
        before={"revision": previous.revision} if previous else None,
        after={
            "transaction": str(t.pk),
            "kind": s.kind,
            "revision": s.revision,
            "reason_digest": posting.digest(why),
        },
    )
    return s, True


def initial(org, t, user, rid, *, legacy=False, bump=False):
    return append(
        org,
        t,
        user,
        rid,
        event=uuid.uuid5(t.pk, "fx-initial-v1"),
        digest=posting.digest(["initial", str(t.id)]),
        why="Historical posting backfill" if legacy else "At posting",
        legacy=legacy,
        bump=bump,
    )[0]


def require_org(org_id, user):
    return membership(user, org_id).organization


def facts(t, old=None):
    rows = list(
        Snap.objects.filter(organization_id=t.organization_id, transaction=t)
        .select_related("reference", "transfer")
        .order_by("revision")
    )
    cur = rows[-1] if rows else None
    active_trade = direct_trade(t, t.organization.base_currency_id)
    stale = bool(
        cur
        and (
            (
                cur.transfer_id
                and (not active_trade or active_trade.pk != cur.transfer_id)
            )
            or (active_trade and active_trade.pk != cur.transfer_id)
        )
    )
    cur_data = snap_data(cur) if cur else None
    return dict(
        etag=f'"{getattr(t,"public_revision",t.revision)}:{cur.revision if cur else 0}"',
        current=cur_data,
        history=[snap_data(r) for r in rows],
        evidence_changed=stale,
        manual_allowed=bool(
            t.status != "pending"
            and t.currency_id != t.organization.base_currency_id
            and not active_trade
        ),
        base_currency=t.organization.base_currency_id,
        target_units=t.organization.base_currency.minor_units,
        business_date=(
            cur_data["business_date"]
            if cur
            else t.effective_at.astimezone(ZoneInfo(t.account.opening_timezone))
            .date()
            .isoformat()
        ),
        status=(
            "pending"
            if t.status == "pending"
            else ("known" if cur and cur.kind != "missing" else "FX_MISSING")
        ),
        allocations=components(t, cur, t.current_revision) if cur else [],
    )


def components(t, s, classification):
    pieces = list(
        t.allocations.filter(
            organization_id=t.organization_id, revision=classification
        ).order_by("component_no")
    )
    if not pieces:
        raise NotFound("Classification revision not found.")
    amounts = (
        distribute(
            [(p.component_no, p.amount) for p in pieces],
            s.rate,
            s.base_amount,
            s.target_units,
        )
        if s.base_amount is not None
        else {}
    )
    return [
        dict(
            id=str(p.id),
            component_no=p.component_no,
            kind=p.kind,
            revision=p.revision,
            native_amount=amount_string(p.amount, s.source_units),
            base_amount=(
                amount_string(amounts[p.component_no], s.target_units)
                if amounts
                else None
            ),
        )
        for p in pieces
    ]


@transaction.atomic
def correct(user, org_id, body, key, etag, rid, *, manual):
    org = core.writer(user, org_id)
    req = {"transaction_id", "reason"} | ({"rate", "rate_on"} if manual else set())
    core.fields(body, req, req)
    t = posting.scoped(org_id, posting.uid(body["transaction_id"]))
    why = posting.string(body["reason"], "reason")
    if len(why) < 10:
        raise ValidationError({"reason": "Use 10–500 characters."})
    permanent = uuid.uuid5(org.id, f"{user.pk}:fx:{key}")
    payload = {"action": "manual" if manual else "resolve", "body": body, "etag": etag}
    digest = posting.digest(payload)

    def perform():
        old = (
            Snap.objects.filter(organization=org, event_id=permanent)
            .select_related("reference")
            .first()
        )
        if old:
            if old.request_digest != digest or old.transaction_id != t.pk:
                raise core.Conflict(
                    "This permanent correction identity was already used."
                )
            return snap_data(old)
        cur = latest(t)
        if etag != f'"{t.public_revision}:{cur.revision if cur else 0}"':
            raise core.Stale(
                "Refresh the movement; the posting or its valuation changed."
            )
        if t.status == "pending":
            raise core.Conflict("Pending posting.")
        if not t.currency.enabled or not org.base_currency.enabled:
            raise core.Conflict(
                "A disabled currency cannot be used in a new valuation correction."
            )
        rate = None
        if manual:
            day = core.localdate(body["rate_on"], "rate_on")
            expected = (
                cur.business_date
                if cur
                else t.effective_at.astimezone(
                    ZoneInfo(t.account.opening_timezone)
                ).date()
            )
            if day != expected:
                raise ValidationError(
                    {"rate_on": "Rate must apply to the frozen business date."}
                )
            try:
                rate = read_rate(body["rate"])
            except ValueError as e:
                raise ValidationError({"rate": str(e)})
        s, changed = append(
            org,
            t,
            user,
            rid,
            event=permanent,
            digest=digest,
            why=why,
            previous=cur,
            legacy=True,
            manual=rate,
        )
        if not changed:
            raise core.Conflict("No different eligible historical evidence.")
        return snap_data(s)

    return core.receipt(org, user, "fx-correction", key, payload, perform)


def pinned(user, org, pk, val, classification=None):
    require_org(org, user)
    t = posting.scoped(org, pk)
    s = (
        Snap.objects.filter(organization_id=org, transaction=t, revision=val)
        .select_related("reference")
        .first()
    )
    if not s:
        raise NotFound("Valuation revision not found.")
    return {
        "valuation": snap_data(s),
        "allocations": components(t, s, classification or s.classification_revision),
    }


@transaction.atomic
def backfill(user, org_id, limit, after, rid):
    org = core.writer(user, org_id)
    if type(limit) is not int or not 1 <= limit <= 100:
        raise ValidationError("Limit: 1–100.")
    q = (
        Movement.objects.filter(organization=org, status__in=["posted", "voided"])
        .exclude(Exists(Snap.objects.filter(transaction_id=OuterRef("pk"))))
        .select_related("currency", "account", "organization__base_currency")
    )
    if after:
        q = q.filter(pk__gt=posting.uid(after))
    rows = list(q.order_by("pk")[: limit + 1])
    for t in rows[:limit]:
        initial(org, t, user, rid, legacy=True, bump=True)
    return {
        "processed": min(len(rows), limit),
        "next_cursor": str(rows[limit - 1].id) if len(rows) > limit else None,
    }


def subtotal(org, *, start=None, end=None, as_of=None):
    """Sum rounded per-posting flows without the numeric(24,8) cell bound. Pin IDs separately via pages."""
    q = Movement.objects.filter(organization=org, status__in=["posted", "voided"])
    if start:
        q = q.filter(effective_at__gte=start)
    if end:
        q = q.filter(effective_at__lt=end)
    if as_of:
        q = q.filter(created_at__lte=as_of, effective_at__lte=as_of)
    selected = Snap.objects.filter(transaction_id=OuterRef("pk"), organization=org)
    if as_of:
        selected = selected.filter(created_at__lte=as_of)
    q = q.annotate(frozen=selected.order_by("-revision").values("base_amount")[:1])
    from django.db.models import Sum, Count

    grouped = q.aggregate(
        known=Sum("frozen"), known_count=Count("frozen"), all_count=Count("pk")
    )
    missing = grouped["all_count"] - grouped["known_count"]
    natives = [
        dict(
            currency=i["currency_id"],
            amount=amount_string(i["sum"], i["currency__minor_units"]),
        )
        for i in q.values("currency_id", "currency__minor_units")
        .annotate(sum=Sum("amount"))
        .order_by("currency_id")
    ]
    return dict(
        known_subtotal=(
            amount_string(grouped["known"], org.base_currency.minor_units)
            if grouped["known"] is not None
            else None
        ),
        currency=org.base_currency_id,
        known_count=grouped["known_count"],
        missing_count=missing,
        fx_status=(
            "FX_MISSING"
            if missing
            else ("valued" if grouped["known_count"] else "no_movements")
        ),
        native_movements=natives,
        coverage="not_assessed",
        reconciliation="not_assessed",
    )


def transfer_value(link):
    """Signed translation effect, never operating result; incomplete/changed evidence has no net."""
    a, b = link.from_transaction, link.to_transaction
    selected = [latest(x) for x in (a, b)]
    base = link.organization.base_currency

    def leg(s):
        return dict(
            base_amount=(
                amount_string(s.base_amount, s.target_units)
                if s and s.base_amount is not None
                else None
            ),
            kind=s.kind if s else "missing",
            rate=format(s.rate, "f") if s and s.rate is not None else None,
            valuation_id=str(s.id) if s else None,
        )

    complete = link.state == "matched" and all(
        s and s.base_amount is not None for s in selected
    )
    if (
        complete
        and a.currency_id != b.currency_id
        and base.code in (a.currency_id, b.currency_id)
    ):
        foreign = selected[0] if a.currency_id != base.code else selected[1]
        complete = foreign.transfer_id == link.id
    with localcontext() as ctx:
        ctx.prec = 90
        net = (
            amount_string(sum(s.base_amount for s in selected), base.minor_units)
            if complete
            else None
        )
    return dict(
        currency=base.code,
        outgoing=leg(selected[0]),
        incoming=leg(selected[1]),
        translation_effect=net,
    )
