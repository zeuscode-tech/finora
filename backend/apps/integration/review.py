"""Only explicit, currently authorized review can cross from evidence to the existing ledger."""

from datetime import timedelta
from decimal import Decimal, localcontext
import uuid
from zoneinfo import ZoneInfo
from django.core import signing
from django.db import transaction as db
from django.db.models import (
    Case,
    CharField,
    Count,
    DateField,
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
from django.db.models.functions import Cast
from django.utils import timezone
from rest_framework.exceptions import NotFound, PermissionDenied, ValidationError
from apps.accounts import services as base
from apps.accounts.money import amount_string
from apps.finance import services as ledger
from apps.finance.reconciliation_time import boundary
from apps.ingestion.models import Transaction as Tx
from apps.organizations.services import membership
from .event_models import (
    ProviderEvent as Event,
    ProviderIdentity as Identity,
    ReviewDecision as Decision,
)
from .event_seal import precision

ACTION = (
    "approve",
    "distinct",
    "duplicate",
    "exclude",
    "compensate",
    "accept_metadata",
)
STATES = (
    "pending",
    "eligible",
    "needs_review",
    "invalid",
    "unmapped",
    "excluded",
    "posted",
    "duplicate",
    "disputed",
    "removed",
    "superseded",
    "correction_required",
    "metadata_changed",
    "corrected",
)


def _conn(org, pk):
    from .models import IntegrationConnection

    c = IntegrationConnection.objects.filter(organization=org, pk=pk).first()
    if c is None:
        raise NotFound("Connection not found.")
    return c


def _candidate_base(org):
    # Same native amount and account-local calendar date is *not* proof of identity.
    return Tx.objects.filter(organization=org, reverses__isnull=True).annotate(
        match_day=Cast(
            Func(
                F("account__opening_timezone"), F("effective_at"), function="timezone"
            ),
            DateField(),
        )
    )


def _rows(org, conn):
    # An all-connections aggregate still evaluates pending links within the
    # source row's own connection; an identically named source elsewhere is not
    # a relationship. Per-connection inbox reads keep their original literal.
    connection_scope = conn if conn is not None else OuterRef("connection_id")
    ext = "identity__external_account__"
    owner = Decision.objects.filter(
        organization=org,
        event__identity_id=OuterRef("identity_id"),
        action__in=("approve", "distinct"),
    ).order_by("-event__version")
    prior_skip = Decision.objects.filter(
        organization=org, event__identity_id=OuterRef("identity_id"), action="duplicate"
    )
    same = Decision.objects.filter(organization=org, event_id=OuterRef("pk")).order_by(
        "-created_at", "-id"
    )
    later = Event.objects.filter(
        organization=org,
        identity_id=OuterRef("identity_id"),
        version__gt=OuterRef("version"),
    )
    economic = _candidate_base(org).filter(
        account_id=OuterRef(ext + "financial_account_id"),
        amount=OuterRef("amount"),
        currency_id=OuterRef("currency"),
        match_day=OuterRef("effective_date"),
    )
    pending = Event.objects.filter(
        organization=org,
        connection=connection_scope,
        identity__namespace=OuterRef("identity__namespace"),
        pending=True,
        amount=OuterRef("amount"),
        currency=OuterRef("currency"),
        effective_date=OuterRef("effective_date"),
    ).exclude(identity_id=OuterRef("identity_id"))
    linked = Event.objects.filter(
        organization=org,
        connection=connection_scope,
        identity__namespace=OuterRef("identity__namespace"),
        related_pending_key=OuterRef("identity__transaction_key"),
        pending=False,
    ).exclude(related_pending_key="")
    reused = Identity.objects.filter(
        organization=org, transaction_key=OuterRef("identity__transaction_key")
    ).exclude(pk=OuterRef("identity_id"))
    rows = (
        Event.objects.filter(organization=org, **({"connection": conn} if conn is not None else {}))
        .select_related("identity__external_account__financial_account__currency")
        .annotate(
            collides=Exists(reused),
            owner_id=Subquery(owner.values("movement_id")[:1]),
            dec=Subquery(same.values("action")[:1]),
        )
        # Non-output correlated checks belong in the state expression, not
        # an additional SELECT column per source row.
        .alias(
            newer=Exists(later),
            dec_move=Subquery(same.values("movement__status")[:1]),
            owned_state=Subquery(owner.values("movement__status")[:1]),
            owned_amt=Subquery(owner.values("event__amount")[:1]),
            owned_currency=Subquery(owner.values("event__currency")[:1]),
            owned_units=Subquery(owner.values("event__native_minor_units")[:1]),
            owned_day=Subquery(owner.values("event__effective_date")[:1]),
            owned_time=Subquery(owner.values("event__effective_timestamp")[:1]),
            past_skip=Exists(prior_skip),
            possible=Exists(economic),
            pending_similar=Exists(pending),
            pending_linked=Exists(linked),
        )
    )
    metadata = Q(
        change="modified",
        amount=F("owned_amt"),
        currency=F("owned_currency"),
        native_minor_units=F("owned_units"),
        effective_date=F("owned_day"),
        pending=False,
    ) & (
        Q(effective_timestamp=F("owned_time"))
        | Q(effective_timestamp__isnull=True, owned_time__isnull=True)
    )
    return rows.annotate(
        review_state=Case(
            When(newer=True, then=Value("superseded")),
            When(collides=True, dec__in=("approve", "distinct", "duplicate", "accept_metadata"),
                 then=Value("disputed")),
            When(
                dec__in=("approve", "distinct", "accept_metadata"),
                dec_move="voided",
                then=Value("corrected"),
            ),
            When(
                dec__in=("approve", "distinct", "accept_metadata"), then=Value("posted")
            ),
            When(dec="duplicate", dec_move="voided", then=Value("disputed")),
            When(dec="duplicate", then=Value("duplicate")),
            When(dec="exclude", then=Value("excluded")),
            When(collides=True, then=Value("invalid")),
            When(
                Q(owned_state="posted") & metadata & Q(issue=""),
                then=Value("metadata_changed"),
            ),
            When(owned_state="posted", then=Value("correction_required")),
            When(past_skip=True, then=Value("disputed")),
            When(dec="compensate", change="removed", then=Value("corrected")),
            When(change="removed", then=Value("removed")),
            When(~Q(issue=""), then=Value("invalid")),
            When(
                Q(identity__external_account__financial_account_id__isnull=True)
                | Q(identity__external_account__active=False)
                | Q(identity__external_account__supported=False),
                then=Value("unmapped"),
            ),
            When(
                ~Q(currency=F(ext + "currency"))
                | ~Q(currency=F(ext + "financial_account__currency_id"))
                | ~Q(native_minor_units=F(ext + "financial_account__currency__minor_units"))
                | Q(effective_date__lt=F(ext + "financial_account__opened_at"))
                | Q(identity__external_account__financial_account__state="archived")
                | Q(
                    identity__external_account__financial_account__currency__enabled=False
                ),
                then=Value("invalid"),
            ),
            When(pending=True, pending_linked=True, then=Value("superseded")),
            When(pending=True, then=Value("pending")),
            When(
                Q(possible=True)
                | (Q(related_pending_key="") & Q(pending_similar=True)),
                then=Value("needs_review"),
            ),
            default=Value("eligible"),
            output_field=CharField(),
        )
    )


def _ext(e):
    return e.identity.external_account


def _acct(e):
    ext = _ext(e)
    return ext.financial_account if ext and ext.financial_account_id else None


def _amt(e):
    if e.amount is None:
        return None
    # Sealed facts are never reinterpreted through today's account/currency settings.
    if e.native_minor_units is not None:
        return amount_string(e.amount, e.native_minor_units)
    return None


def _enabled(c):
    from .providers import check_mode, ProviderError
    from .common import mode
    if c.provider_mode != mode():
        return False
    try:
        check_mode(c.provider_mode)
    except ProviderError:
        return False
    return True


def _actions(e, conn, role):
    if role not in ("owner", "editor") or conn.state != "active" or not _enabled(conn):
        return []
    s = e.review_state
    if e.collides:
        return ["exclude"] if not e.owner_id and not e.dec else []
    if s in (
        "pending",
        "removed",
        "superseded",
        "posted",
        "corrected",
        "duplicate",
        "excluded",
    ):
        return []
    if s == "disputed":
        return ["duplicate", "exclude"] if not e.dec and not e.owner_id else []
    if s == "metadata_changed":
        return ["accept_metadata"] if role == "owner" else []
    if s == "correction_required":
        return (
            ["compensate"]
            if role == "owner" and e.change in ("removed", "modified")
            else []
        )
    if e.owner_id and role != "owner":
        return []
    if s == "needs_review":
        return ["distinct", "duplicate", "exclude"]
    if s == "eligible":
        return ["approve", "exclude"]
    return ["exclude"]


def _item(e, c, role):
    return {
        "id": str(e.pk),
        "connection_id": str(c.pk),
        "status": e.review_state,
        "currency": e.currency or None,
        "amount": _amt(e),
        "native_minor_units": e.native_minor_units,
        "source_utc_offset": e.source_utc_offset or None,
        "effective_date": e.effective_date.isoformat() if e.effective_date else None,
        "effective_timestamp": (
            e.effective_timestamp.isoformat() if e.effective_timestamp else None
        ),
        "precision": precision(e),
        "description": e.description,
        "change": e.change,
        "version": e.version,
        "pending": e.pending,
        "can_review": bool(_actions(e, c, role)),
        "issue": e.issue or ("identity_reuse" if e.collides else None),
    }


def _param(query, name, n, allowed=None):
    if hasattr(query, "getlist") and len(query.getlist(name)) > 1:
        raise ValidationError("Repeated filter.")
    x = query.get(name)
    if x is not None and (
        not isinstance(x, str) or len(x) > n or (allowed and x not in allowed)
    ):
        raise ValidationError("Invalid inbox filter.")
    return x


@db.atomic
def inbox(user, org_id, connection_id, query):
    from apps.finance.obligation_reads import authorized_org

    org = authorized_org(user, org_id)
    role = membership(user, org_id).role
    c = _conn(org, connection_id)
    if set(query) - {"status", "account_id", "cursor", "limit"}:
        raise ValidationError("Unknown filter.")
    status = _param(query, "status", 30, STATES)
    aid = _param(query, "account_id", 36)
    try:
        limit = int(_param(query, "limit", 3) or 25)
    except ValueError:
        raise ValidationError("Invalid page size.") from None
    if not 1 <= limit <= 100:
        raise ValidationError("Page size must be 1–100.")
    q = _rows(org, c).filter(newer=False)
    if aid:
        a = base.get_account(org_id, ledger.uid(aid))
        q = q.filter(identity__external_account__financial_account=a)
    if status:
        q = q.filter(review_state=status)
    token = _param(query, "cursor", 32768)
    scope = [
        str(user.pk),
        str(org.pk),
        str(c.pk),
        c.generation,
        c.revision,
        org.data_revision,
        org.authorization_revision,
        role,
        aid,
        status,
        limit,
    ]
    if token:
        try:
            z = signing.loads(token, salt="finora07.inbox", max_age=86400)
            if z["scope"] != scope:
                raise ValueError()
            cursor_at = base.timestamp(z["at"])
            cursor_id = ledger.uid(z["id"])
        except (ValueError, TypeError, KeyError, signing.BadSignature):
            raise ValidationError("Invalid or stale inbox cursor; refresh.") from None
    # Amounts here are explicitly inbox facts, not flows or a cash balance. No
    # mixed-currency total or numeric aggregate constrained to single-row precision.
    summary = z.get("summary") if token else None
    if summary is None:
        counts = {}
        money = {}
        total = 0
        by_state = []
        with localcontext() as ctx:
            ctx.prec = 60
            for r in (
                q.values("review_state", "currency")
                .annotate(net=Sum("amount"), n=Count("id"), m=Count("amount"))
                .order_by("review_state", "currency")
            ):
                state, code, n = r["review_state"], r["currency"], r["n"]
                total += n
                counts[state] = counts.get(state, 0) + n
                if r["net"] is not None:
                    group = money.setdefault(code, [Decimal(0), 0])
                    group[0] += r["net"]
                    group[1] += r["m"]
                    by_state.append(
                        {
                            "status": state,
                            "currency": code,
                            "amount": format(r["net"], "f"),
                            "count": r["m"],
                        }
                    )
        summary = {
            "total": total,
            "totals": [
                {"currency": code, "amount": format(val[0], "f"), "count": val[1]}
                for code, val in sorted(money.items())
            ],
            "status_counts": counts,
            "status_native_totals": by_state,
            "eligible": counts.get("eligible", 0),
            "unresolved": sum(
                counts.get(k, 0)
                for k in (
                    "pending",
                    "needs_review",
                    "invalid",
                    "unmapped",
                    "disputed",
                    "correction_required",
                    "metadata_changed",
                )
            ),
        }

    if token:
        q = q.filter(
            Q(created_at__lt=cursor_at) | Q(created_at=cursor_at, pk__lt=cursor_id)
        )
    items = list(q.order_by("-created_at", "-pk")[: limit + 1])
    last = items[limit - 1] if len(items) > limit else None
    return {
        "items": [_item(e, c, role) for e in items[:limit]],
        **summary,
        "next_cursor": (
            signing.dumps(
                {
                    "scope": scope,
                    "at": last.created_at.isoformat(),
                    "id": str(last.pk),
                    "summary": summary if len(str(summary)) < 12000 else None,
                },
                salt="finora07.inbox",
                compress=True,
            )
            if last
            else None
        ),
    }


def _decision(d, safe=False):
    return {
        "id": str(d.pk),
        "event_id": str(d.event_id),
        "action": d.action,
        "movement_id": str(d.movement_id) if d.movement_id else None,
        "reason": None if safe else d.reason,
        "created_at": d.created_at.isoformat(),
    }


def _get(org, c, pk):
    e = _rows(org, c).filter(pk=pk).first()
    if not e:
        raise NotFound("Provider evidence not found.")
    return e


def _cand(e):
    a = _acct(e)
    return (
        _candidate_base(e.organization_id)
        .filter(
            account=a,
            amount=e.amount,
            currency_id=e.currency,
            match_day=e.effective_date,
        )
        .order_by("-effective_at", "id")
        if a
        else Tx.objects.none()
    )


def _details(user, org, c, e, role):
    a = _acct(e)
    ext = _ext(e)
    picks = (
        list(
            _cand(e).values(
                "id",
                "amount",
                "currency_id",
                "description",
                "effective_at",
                "status",
                "source__source_type",
                "revision",
            )[:21]
        )
        if e.amount is not None
        else []
    )
    last = (
        Decision.objects.filter(organization=org, event=e)
        .order_by("-created_at", "-pk")
        .first()
    )
    latest = Event.objects.filter(organization=org, identity=e.identity).order_by(
        "-version"
    )
    recent = list(
        latest.values(
            "id",
            "version",
            "change",
            "pending",
            "effective_date",
            "created_at",
            "issue",
        )[:20]
    )
    history = [
        {
            **r,
            "id": str(r["id"]),
            "effective_date": (
                r["effective_date"].isoformat() if r["effective_date"] else None
            ),
            "created_at": r["created_at"].isoformat(),
        }
        for r in recent
    ]
    actions = _actions(e, c, role)
    preview = None
    original_version = None
    if "compensate" in actions and e.owner_id:
        prior = (
            ledger.txquery(org.pk, detail=False)
            .filter(pk=e.owner_id, status="posted", reverses__isnull=True)
            .first()
        )
        if prior is not None and a and prior.account_id == a.pk:
            preview = {
                "movement_id": str(prior.pk),
                "amount": amount_string(-prior.amount, prior.currency.minor_units),
                "currency": prior.currency_id,
            }
            original_version = prior.public_revision
    revision = ledger.digest(
        [
            str(user.pk),
            str(org.pk),
            str(c.pk),
            org.authorization_revision,
            org.data_revision,
            c.revision,
            c.generation,
            c.state,
            ext.revision if ext else None,
            str(a.pk) if a else None,
            str(e.pk),
            e.fact_digest,
            recent[0]["version"],
            e.review_state,
            str(last.pk) if last else None,
            original_version,
            preview,
            [[str(p["id"]), p["revision"], p["status"]] for p in picks],
        ]
    )
    return {
        **_item(e, c, role),
        "etag": '"' + revision + '"',
        "allowed_actions": actions,
        "source_amount": e.source_amount or None,
        "compensation_preview": preview,
        "financial_account_id": str(a.pk) if a else None,
        "latest_outcome": _decision(last, safe=role == "viewer") if last else None,
        "candidates": [
            {
                "id": str(p["id"]),
                "amount": amount_string(p["amount"], a.currency.minor_units),
                "currency": p["currency_id"],
                "effective_at": p["effective_at"].isoformat(),
                "description": p["description"],
                "status": p["status"],
                "source_type": p["source__source_type"],
            }
            for p in picks[:20]
        ],
        "candidates_truncated": len(picks) > 20,
        "history": history,
        "history_total": latest.count(),
        "pending_event_id": _pending_link(e),
        "identity_id": str(e.identity_id),
        "source_precision": precision(e),
    }


def _pending_link(e):
    if not e.related_pending_key:
        return None
    found = (
        Event.objects.filter(
            organization_id=e.organization_id,
            connection_id=e.connection_id,
            identity__namespace=e.identity.namespace,
            identity__transaction_key=e.related_pending_key,
            pending=True,
        )
        .order_by("-version")
        .values_list("id", flat=True)
        .first()
    )
    return str(found) if found else None


@db.atomic
def detail(user, org_id, connection_id, event_id):
    from apps.finance.obligation_reads import authorized_org

    o = authorized_org(user, org_id)
    c = _conn(o, connection_id)
    return _details(user, o, c, _get(o, c, event_id), membership(user, org_id).role)


@db.atomic
def history(user, org_id, connection_id, event_id, query):
    from apps.finance.obligation_reads import authorized_org

    org = authorized_org(user, org_id)
    c = _conn(org, connection_id)
    e = (
        Event.objects.filter(organization=org, connection=c, pk=event_id)
        .only("identity_id")
        .first()
    )
    if not e:
        raise NotFound("Provider evidence not found.")
    if set(query) - {"cursor", "limit"}:
        raise ValidationError("Unknown history filter.")
    try:
        limit = int(_param(query, "limit", 2) or 20)
    except ValueError:
        raise ValidationError("Invalid page size.") from None
    if not 1 <= limit <= 50:
        raise ValidationError("History page size must be 1–50.")
    q = Event.objects.filter(organization=org, identity_id=e.identity_id, connection=c)
    total = q.count()
    scope = [
        str(user.pk),
        str(org.pk),
        str(c.pk),
        str(e.identity_id),
        str(e.pk),
        total,
        org.authorization_revision,
        org.data_revision,
        limit,
    ]
    token = _param(query, "cursor", 1500)
    if token:
        try:
            z = signing.loads(token, salt="finora07.history", max_age=86400)
            if z["scope"] != scope or type(z["v"]) is not int:
                raise ValueError()
        except (KeyError, TypeError, ValueError, signing.BadSignature):
            raise ValidationError("Invalid or stale evidence history cursor.") from None
        q = q.filter(version__lt=z["v"])
    rows = list(q.order_by("-version")[: limit + 1])
    items = [
        {
            "id": str(f.pk),
            "version": f.version,
            "change": f.change,
            "pending": f.pending,
            "effective_date": (
                f.effective_date.isoformat() if f.effective_date else None
            ),
            "created_at": f.created_at.isoformat(),
            "issue": f.issue or None,
        }
        for f in rows[:limit]
    ]
    return {
        "items": items,
        "total": total,
        "next_cursor": (
            signing.dumps(
                {"scope": scope, "v": rows[limit - 1].version}, salt="finora07.history"
            )
            if len(rows) > limit
            else None
        ),
    }


def has_open_correction(tx):
    if tx.source.source_type != "provider":
        return False
    origin = tx.source.provider_event
    latest = (
        _rows(tx.organization_id, origin.connection_id)
        .filter(identity_id=origin.identity_id)
        .order_by("-version")
        .first()
    )
    return bool(latest and (latest.collides or latest.review_state in {
        "correction_required", "metadata_changed", "invalid",
    }))


@db.atomic
def decide(user, org_id, connection_id, event_id, data, etag, key, rid):
    if set(data) - {"action", "reason", "target_id"}:
        raise ValidationError("Unknown decision field.")
    org = base.writer(user, org_id)
    role = membership(user, org_id).role
    c = _conn(org, connection_id)
    if (
        not _enabled(c)
        or c.state != "active"
        or (c.consent_expires_at and c.consent_expires_at <= timezone.now())
    ):
        raise base.Conflict("Connection is not active.")
    from apps.organizations.models import OrganizationMembership

    if not OrganizationMembership.objects.filter(
        organization=org,
        user_id=c.authorized_by_id,
        state="active",
        role="owner",
        user__is_active=True,
        user__verified_at__isnull=False,
    ).exists():
        raise base.Conflict("The connection no longer has a current authorizing owner.")
    e = _get(org, c, event_id)
    a = _acct(e)
    ext = _ext(e)
    action = base.choice(data, "action", ACTION)
    reason = ledger.string(data.get("reason"), "reason", 300)
    if len(reason) < 5:
        raise ValidationError(
            "Describe the review decision in at least five characters."
        )
    if (action == "duplicate") != bool(data.get("target_id")):
        raise ValidationError("A target is required only for a duplicate decision.")
    if action in ("compensate", "accept_metadata") and role != "owner":
        raise PermissionDenied("Owner review required.")
    if not isinstance(key, str) or str(ledger.uid(key)) != key:
        raise ValidationError("A canonical UUID Idempotency-Key is required.")
    # Authorization, current connection and mapping checked even on permanent replay.
    key_hash = ledger.digest(["bank-decision", str(user.pk), key])
    fingerprint = ledger.digest([str(e.pk), data, etag])
    prior = Decision.objects.filter(
        organization=org, actor=user, request_key=key_hash
    ).first()
    if prior:
        if (
            prior.payload_digest != fingerprint
            or prior.generation != c.generation
            or prior.mapping_revision != (ext.revision if ext else 0)
            or prior.account_id != (a.pk if a else None)
        ):
            raise base.Conflict("Decision context has changed; review again.")
        if (
            role != "owner" and prior.action in ("approve", "distinct")
            and Decision.objects.filter(organization=org, event__identity_id=e.identity_id,
                                        event__version__lt=e.version, action__in=("approve", "distinct")).exists()
        ):
            raise PermissionDenied("Only an Owner may approve a replacement.")
        if (
            prior.action in ("approve", "distinct")
            and e.owner_id
            and prior.movement_id != e.owner_id
        ):
            raise base.Conflict("Historical decision is no longer current.")
        return _decision(prior)
    info = _details(user, org, c, e, role)
    if etag != info["etag"]:
        raise base.Stale("Provider evidence or scope changed; review again.")
    if action not in info["allowed_actions"]:
        raise base.Conflict("Decision is not permitted for this evidence.")
    movement = None
    if action in ("approve", "distinct", "duplicate", "compensate", "accept_metadata"):
        if not a or not ext.active or not ext.supported:
            raise base.Conflict("Active reviewed mapping required.")
        ledger.active(a)
    if action in ("approve", "distinct"):
        if (
            not a.currency.enabled
            or e.pending is not False
            or e.issue
            or e.currency != a.currency_id
            or e.native_minor_units != a.currency.minor_units
            or not e.amount
        ):
            raise base.Conflict("A final, valid native movement is required.")
        if e.owner_id and role != "owner":
            raise PermissionDenied("Only an Owner may approve a replacement.")
        if e.change == "removed" or (e.owner_id and e.change != "modified"):
            raise base.Conflict("A removal cannot be posted as a replacement.")
        when = e.effective_timestamp or boundary(
            e.effective_date.isoformat(), a.opening_timezone, "effective_date"
        )
        if (
            when > timezone.now()
            or when.astimezone(ZoneInfo(a.opening_timezone)).date() < a.opened_at
        ):
            raise ValidationError("Effective date outside account life.")
        movement = ledger.post_records(
            org,
            user,
            a,
            uuid.uuid5(e.pk, "provider-post"),
            {},
            e.amount,
            when,
            e.description,
            reason,
            rid,
            provider_event=e,
        )
    elif action == "duplicate":
        target = ledger.uid(data["target_id"])
        if str(target) not in {
            r["id"] for r in info["candidates"] if r["status"] == "posted"
        }:
            raise base.Conflict(
                "Select a current eligible original from the reviewed candidates."
            )
        movement = _cand(e).filter(pk=target, status="posted").first()
        if not movement:
            raise base.Stale("Duplicate target is no longer eligible.")
    elif action in ("compensate", "accept_metadata"):
        original = ledger.scoped(org.pk, e.owner_id)
        if (
            original.status != "posted"
            or original.account_id != a.pk
            or original.reverses_id
            or original.source.source_type != "provider"
            or original.source.provider_event.identity_id != e.identity_id
        ):
            raise base.Conflict("Correction does not own this active posting.")
        if action == "accept_metadata":
            movement = original
        else:
            from apps.finance.relationships import require_unallocated, legacy_flags

            require_unallocated(original)
            if legacy_flags(original) or any(
                p.loan_id and p.revision == original.current_revision
                for p in original.parts
            ):
                raise base.Conflict(
                    "Release verified financial relationships before a correction."
                )
            when = timezone.now()
            movement = ledger.post_records(
                org,
                user,
                a,
                uuid.uuid5(original.pk, "provider-compensation"),
                {"reason": reason, "superseding_event": str(e.pk)},
                -original.amount,
                when,
                "Reversal: " + original.description[:490],
                reason,
                rid,
                reverses=original,
                provider_event=e,
            )
            original.status = "voided"
            original.voided_at = when
            original.revision += 1
            original.save(update_fields=["status", "voided_at", "revision"])
    d = Decision.objects.create(
        organization=org,
        connection=c,
        event=e,
        actor=user,
        account=a,
        movement=movement,
        action=action,
        reason=reason,
        generation=c.generation,
        mapping_revision=ext.revision if ext else 0,
        request_key=key_hash,
        payload_digest=fingerprint,
        reviewed_digest=info["etag"].strip('"'),
    )
    base.log(
        org,
        user,
        rid,
        "integration.event_reviewed",
        d,
        after={
            "event": str(e.pk),
            "outcome": action,
            "movement": str(movement.pk) if movement else None,
            "reason_digest": ledger.digest(reason),
        },
    )
    ledger.revision_bump(
        org, a if action in ("approve", "distinct", "compensate") else None
    )
    return _decision(d)
