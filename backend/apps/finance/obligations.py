"""Mutation boundary for informational commitments. Never creates a movement or FX snapshot."""

import hashlib
import uuid
from decimal import Decimal
from zoneinfo import ZoneInfo

from django.db import transaction as db
from django.db.models import Q, Sum
from django.utils import timezone
from rest_framework.exceptions import NotFound, PermissionDenied, ValidationError

from apps.accounts import services as base
from apps.accounts.money import amount_string, parse_amount
from apps.fx.arithmetic import converted, read_rate
from apps.fx.models import Currency, ExchangeRateSnapshot
from apps.ingestion.models import Transaction as Posting
from . import services as tx
from .models import Refund, Transfer, TransactionClassification as Component
from .obligation_models import (
    Obligation,
    ObligationEvent as Event,
    ObligationSettlement as Settlement,
)


class MissingValuation(base.Conflict):
    default_code = "legacy_valuation_missing"


def _writer(user, org_id):
    org = base.writer(user, org_id)
    if not user._meta.model.objects.filter(
        pk=user.pk, is_active=True, verified_at__isnull=False
    ).exists():
        raise PermissionDenied(
            "Current verification and an active identity are required."
        )
    return org


def active_settlements(org):
    return Settlement.objects.filter(organization=org).exclude(
        history_events__kind="released"
    )


def eligible_component(direction, component):
    return component.loan_id is None and (
        direction == "receivable"
        and component.kind == "operating_revenue"
        and component.amount > 0
        or direction == "payable"
        and component.kind in ("operating_expense", "asset_purchase")
        and component.amount < 0
    )


def _money(raw, units, key):
    try:
        return parse_amount(raw, units, allow_negative=False, allow_zero=False)
    except ValueError as exc:
        raise ValidationError({key: str(exc)}) from exc


def _revision(data, name, nullable=False):
    value = data[name]
    if value is None and nullable:
        return None
    if type(value) is not int or not 1 <= value <= 2147483647:
        raise ValidationError({name: "A positive integer is required."})
    return value


def _event(org, user, data, verb, target, key):
    return (
        tx.uid(data["event_id"])
        if "event_id" in data
        else uuid.uuid5(org.pk, f"stage56:{user.pk}:{verb}:{target}:{key}")
    )


def _result(o, s=None):
    return {
        "id": str(o.pk),
        "settlement_id": str(s) if s else None,
        "revision": o.revision,
    }


def _scope(verb, target):
    # The object is scoped before lookup; the UUID also keeps the endpoint below 72 chars.
    return f"obl:{verb}:{target}"


def _key_digest(key):
    return hashlib.sha256(key.encode("ascii")).hexdigest()


def _receipt(org, user, verb, target, key, payload, perform):
    scope = _scope(verb, target)
    signature = tx.digest(payload)

    def durable_then_perform():
        # base.receipt validates the HTTP key before reaching this function. Keep both
        # the original HTTP key digest and event UUID bound after receipt expiration.
        prior = list(
            Event.objects.filter(
                organization=org, author=user, request_scope=scope
            ).filter(
                Q(event_id=payload["event"]) | Q(request_key_hash=_key_digest(key))
            )[
                :2
            ]
        )
        if prior:
            if len(prior) != 1 or prior[0].payload_digest != signature:
                raise base.Conflict(
                    "The permanent request identity was already used for different input."
                )
            event = prior[0]
            return {
                "id": str(event.obligation_id),
                "settlement_id": (
                    str(event.settlement_id) if event.settlement_id else None
                ),
                "revision": event.revision,
            }
        return perform()

    return base.receipt(org, user, scope, key, payload, durable_then_perform)


def _obligation(org, pk):
    obj = (
        Obligation.objects.select_for_update()
        .filter(organization=org, pk=tx.uid(pk))
        .first()
    )
    if not obj:
        raise NotFound("Commitment not found in this workspace.")
    return obj


def _posting(org, pk):
    # org first, then obligation, posting, exact component and latest snapshot.
    obj = (
        Posting.objects.select_for_update(of=("self",))
        .select_related("source", "account", "currency")
        .filter(organization=org, pk=tx.uid(pk))
        .first()
    )
    if not obj:
        raise NotFound("Payment not found in this workspace.")
    return obj


def _snapshot(org, posting, classification_revision, valuation_revision):
    if classification_revision != posting.current_revision:
        raise base.Stale(
            "Classification changed. Refresh the payment and review again."
        )
    snap = (
        ExchangeRateSnapshot.objects.select_for_update()
        .filter(organization=org, transaction=posting)
        .order_by("-revision")
        .first()
    )
    if snap is None:
        raise MissingValuation(
            "No frozen valuation exists. Use the existing authorized valuation backfill, then review again."
        )
    if valuation_revision != snap.revision:
        raise base.Stale("Valuation changed. Refresh the payment and review again.")
    return snap


def _day(when, zone):
    return when.astimezone(ZoneInfo(zone)).date()


def _date(data, key):
    return None if data.get(key) is None else base.localdate(data[key], key)


def _history(
    o,
    user,
    rid,
    kind,
    event,
    digest,
    key,
    why,
    effective,
    when,
    settlement=None,
    review=None,
):
    labels = {
        "created": "obligation.created",
        "due_changed": "obligation.updated",
        "cancelled": "obligation.cancelled",
        "attached": "settlement.linked",
        "released": "settlement.released",
    }
    verb = {
        "created": "create",
        "due_changed": "change",
        "cancelled": "change",
        "attached": "attach",
        "released": "release",
    }[kind]
    target = "" if kind == "created" else settlement.pk if kind == "released" else o.pk
    attrs = {
        "request_scope": _scope(verb, target),
        "request_key_hash": _key_digest(key),
    }
    if review:
        attrs.update(
            reviewed_classification_revision=review[0],
            reviewed_valuation_revision=review[1],
        )
    Event.objects.create(
        organization_id=o.organization_id,
        obligation=o,
        settlement=settlement,
        author=user,
        kind=kind,
        revision=o.revision,
        recorded_at=when,
        effective_on=effective,
        due_on=o.due_on,
        reason=why,
        event_id=event,
        payload_digest=digest,
        **attrs,
    )
    base.bump(o.organization)
    base.log(
        o.organization,
        user,
        rid,
        labels[kind],
        settlement or o,
        after={
            "obligation": str(o.pk),
            "revision": o.revision,
            "event": str(event),
            "payload_digest": digest,
            "reason_digest": tx.digest(why),
        },
    )


@db.atomic
def create(user, org_id, data, key, request_id):
    org = _writer(user, org_id)
    required = {"direction", "counterparty", "currency", "total_amount"}
    base.fields(
        data, required | {"issued_on", "due_on", "description", "event_id"}, required
    )
    direction = base.choice(data, "direction", ("receivable", "payable"))
    c = (
        Currency.objects.select_for_update().filter(pk=data["currency"]).first()
        if isinstance(data["currency"], str)
        else None
    )
    if c is None:
        raise ValidationError({"currency": "Choose a supported currency."})
    value = _money(data["total_amount"], c.minor_units, "total_amount")
    party = tx.string(data["counterparty"], "counterparty", 160)
    desc = (
        tx.string(data["description"], "description")
        if data.get("description") not in (None, "")
        else ""
    )
    issue, due = _date(data, "issued_on"), _date(data, "due_on")
    if issue and due and due < issue:
        raise ValidationError({"due_on": "Due date cannot precede issue date."})
    event = _event(org, user, data, "create", "", key)
    payload = {
        "event": str(event),
        "direction": direction,
        "counterparty": party,
        "currency": c.pk,
        "total_amount": amount_string(value, c.minor_units),
        "issued_on": issue.isoformat() if issue else None,
        "due_on": due.isoformat() if due else None,
        "description": desc,
    }
    digest = tx.digest(payload)

    def perform():
        from apps.billing.quota import require_growth
        require_growth(org, "obligation.create")
        now = timezone.now()
        day = _day(now, org.timezone)
        if not c.enabled or (issue and issue > day):
            raise ValidationError(
                "An enabled currency and a non-future issue date are required."
            )
        obj = Obligation.objects.create(
            organization=org,
            direction=direction,
            counterparty=party,
            currency=c,
            minor_units=c.minor_units,
            total_amount=value,
            issued_on=issue,
            due_on=due,
            description=desc,
            creation_timezone=org.timezone,
            creation_date=day,
            created_at=now,
            updated_at=now,
            author=user,
            event_id=event,
            payload_digest=digest,
        )
        _history(
            obj, user, request_id, "created", event, digest, key, "", issue or day, now
        )
        return _result(obj)

    return _receipt(org, user, "create", "", key, payload, perform)


@db.atomic
def change(user, org_id, pk, data, etag, key, request_id):
    org = _writer(user, org_id)
    o = _obligation(org, pk)
    base.fields(data, {"due_on", "status", "reason", "event_id"}, {"reason"})
    if ("due_on" in data) == ("status" in data) or (
        "status" in data and data["status"] != "cancelled"
    ):
        raise ValidationError("Specify exactly one new due date or cancellation.")
    kind = "due_changed" if "due_on" in data else "cancelled"
    why = tx.string(data["reason"], "reason")
    due = _date(data, "due_on")
    event = _event(org, user, data, "change", o.pk, key)
    payload = {
        "event": str(event),
        "kind": kind,
        "obligation": str(o.pk),
        "reason": why,
        "etag": etag,
        "due_on": due.isoformat() if due else None,
    }
    digest = tx.digest(payload)

    def perform():
        tx.guard(o, etag)
        if o.cancelled_at:
            raise base.Conflict("A cancelled commitment cannot be changed.")
        now = timezone.now()
        if kind == "cancelled":
            if active_settlements(org).filter(obligation=o).exists():
                raise base.Conflict(
                    "Release active settlement allocations before cancelling."
                )
            o.cancelled_at = now
        else:
            if due and o.issued_on and due < o.issued_on:
                raise ValidationError({"due_on": "Due date cannot precede issue date."})
            if o.due_on == due:
                raise base.Conflict("The due date is unchanged.")
            o.due_on = due
        o.revision += 1
        o.updated_at = now
        o.save(update_fields=["revision", "updated_at", "due_on", "cancelled_at"])
        _history(
            o,
            user,
            request_id,
            kind,
            event,
            digest,
            key,
            why,
            _day(now, o.creation_timezone),
            now,
        )
        return _result(o)

    return _receipt(org, user, "change", o.pk, key, payload, perform)


def _execution(data, native, o, t):
    keys = {"actual_rate", "execution_on", "execution_reason", "execution_reference"}
    if t.currency_id == o.currency_id:
        if keys & data.keys():
            raise ValidationError(
                "A native identity settlement has no foreign execution rate."
            )
        return {
            "execution_kind": "identity",
            "actual_rate": None,
            "execution_reason": "",
            "execution_reference": "",
            "execution_on": None,
        }
    if not keys <= data.keys():
        raise ValidationError(
            "Both explicit amounts, the actual obligation-per-native rate, an execution date, reason and reference are required."
        )
    try:
        rate = read_rate(data["actual_rate"])
        check = converted(native, rate, o.minor_units)
    except ValueError as exc:
        raise ValidationError({"actual_rate": str(exc)}) from exc
    if check <= 0:
        raise ValidationError({"actual_rate": "Execution rounds to zero."})
    return {
        "execution_kind": "user_actual",
        "actual_rate": rate,
        "execution_reason": tx.string(data["execution_reason"], "execution_reason"),
        "execution_reference": tx.string(
            data["execution_reference"], "execution_reference", 160
        ),
        "execution_on": base.localdate(data["execution_on"], "execution_on"),
    }


@db.atomic
def attach(user, org_id, pk, data, etag, key, request_id):
    org = _writer(user, org_id)
    o = _obligation(org, pk)
    req = {
        "transaction_id",
        "classification_revision",
        "classification_component_no",
        "valuation_revision",
        "amount_native",
        "amount_obligation_currency",
    }
    base.fields(
        data,
        req
        | {
            "event_id",
            "reason",
            "actual_rate",
            "execution_on",
            "execution_reason",
            "execution_reference",
        },
        req,
    )
    t = _posting(org, data["transaction_id"])
    p_rev = _revision(data, "classification_revision")
    component = _revision(data, "classification_component_no")
    v_rev = _revision(data, "valuation_revision", True)
    native = _money(data["amount_native"], t.currency.minor_units, "amount_native")
    ob_amt = _money(
        data["amount_obligation_currency"], o.minor_units, "amount_obligation_currency"
    )
    exe = _execution(data, native, o, t)
    calc = (
        native
        if exe["execution_kind"] == "identity"
        else converted(native, exe["actual_rate"], o.minor_units)
    )
    if calc != ob_amt:
        raise ValidationError(
            {
                "amount_obligation_currency": "Does not equal the reviewed exact execution amount."
            }
        )
    why = tx.string(data["reason"], "reason") if "reason" in data else ""
    event = _event(org, user, data, "attach", o.pk, key)
    payload = {
        "event": str(event),
        "obligation": str(o.pk),
        "posting": str(t.pk),
        "etag": etag,
        "valuation_revision": v_rev,
        "classification_revision": p_rev,
        "component": component,
        "native": amount_string(native, t.currency.minor_units),
        "obligation_amount": amount_string(ob_amt, o.minor_units),
        "reason": why,
        "execution_kind": exe["execution_kind"],
        "actual_rate": (
            format(exe["actual_rate"], ".14f") if exe["actual_rate"] else None
        ),
        "execution_on": str(exe["execution_on"]) if exe["execution_on"] else None,
        "execution_reason": exe["execution_reason"],
        "execution_reference": exe["execution_reference"],
    }
    digest = tx.digest(payload)

    def perform():
        tx.guard(o, etag)
        snap = _snapshot(org, t, p_rev, v_rev)
        if o.cancelled_at:
            raise base.Conflict("Cannot allocate to a cancelled commitment.")
        tx.active(t.account)
        if (
            t.status != "posted"
            or t.reverses_id
            or t.source.source_type not in ("manual", "statement", "provider")
        ):
            raise base.Conflict("Only original recorded payments can be assigned.")
        part = (
            Component.objects.select_for_update()
            .filter(
                organization=org, transaction=t, revision=p_rev, component_no=component
            )
            .first()
        )
        if not part or not eligible_component(o.direction, part):
            raise base.Conflict(
                "The reviewed component does not settle this kind of commitment."
            )
        if (
            Transfer.objects.filter(organization=org, state="matched")
            .filter(Q(from_transaction=t) | Q(to_transaction=t))
            .exists()
            or Refund.objects.filter(organization=org, state="matched")
            .filter(Q(refund_transaction=t) | Q(original_allocation=part))
            .exists()
        ):
            raise base.Conflict(
                "A verified financial relationship already uses this payment component."
            )
        if (o.issued_on and snap.business_date < o.issued_on) or (
            exe["execution_on"] and exe["execution_on"] != snap.business_date
        ):
            raise base.Conflict(
                "The payment date precedes issue or does not match the asserted execution date."
            )
        active = active_settlements(org)
        if active.filter(obligation=o, classification=part).exists():
            raise base.Conflict(
                "This commitment already uses the component; release it before changing the allocation."
            )
        if (
            active.filter(obligation=o).aggregate(n=Sum("obligation_amount"))["n"]
            or Decimal(0)
        ) + ob_amt > o.total_amount:
            raise base.Conflict("The amount exceeds the commitment outstanding.")
        if (
            active.filter(classification=part).aggregate(n=Sum("native_amount"))["n"]
            or Decimal(0)
        ) + native > abs(part.amount):
            raise base.Conflict(
                "The amount exceeds the component's remaining native capacity."
            )
        now = timezone.now()
        s = Settlement.objects.create(
            organization=org,
            obligation=o,
            transaction=t,
            classification=part,
            classification_revision=p_rev,
            component_no=component,
            source=t.source,
            account=t.account,
            native_currency_id=t.currency_id,
            obligation_currency_id=o.currency_id,
            native_units=snap.source_units,
            obligation_units=o.minor_units,
            native_amount=native,
            obligation_amount=ob_amt,
            valuation=snap,
            valuation_revision=snap.revision,
            effective_at=t.effective_at,
            business_date=snap.business_date,
            business_timezone=snap.reporting_timezone,
            created_at=now,
            author=user,
            event_id=event,
            payload_digest=digest,
            **exe,
        )
        o.updated_at = now
        o.revision += 1
        o.save(update_fields=["updated_at", "revision"])
        _history(
            o,
            user,
            request_id,
            "attached",
            event,
            digest,
            key,
            why,
            s.business_date,
            now,
            s,
            (p_rev, snap.revision),
        )
        return _result(o, s.pk)

    return _receipt(org, user, "attach", o.pk, key, payload, perform)


@db.atomic
def release(user, org_id, pk, sid, data, etag, key, request_id):
    org = _writer(user, org_id)
    o = _obligation(org, pk)
    req = {"reason", "classification_revision", "valuation_revision"}
    base.fields(data, req | {"event_id"}, req)
    s = Settlement.objects.filter(
        organization=org, obligation=o, pk=tx.uid(sid)
    ).first()
    if not s:
        raise NotFound("Settlement not found in this commitment.")
    t = _posting(org, s.transaction_id)
    why = tx.string(data["reason"], "reason")
    p_rev = _revision(data, "classification_revision")
    v_rev = _revision(data, "valuation_revision", True)
    event = _event(org, user, data, "release", s.pk, key)
    payload = {
        "event": str(event),
        "obligation": str(o.pk),
        "settlement": str(s.pk),
        "reason": why,
        "etag": etag,
        "classification_revision": p_rev,
        "valuation_revision": v_rev,
    }
    digest = tx.digest(payload)

    def perform():
        tx.guard(o, etag)
        snap = _snapshot(org, t, p_rev, v_rev)
        if s.history_events.filter(kind="released").exists():
            raise base.Conflict("This settlement has already been released.")
        now = timezone.now()
        o.revision += 1
        o.updated_at = now
        o.save(update_fields=["revision", "updated_at"])
        _history(
            o,
            user,
            request_id,
            "released",
            event,
            digest,
            key,
            why,
            s.business_date,
            now,
            s,
            (p_rev, snap.revision),
        )
        return _result(o, s.pk)

    return _receipt(org, user, "release", s.pk, key, payload, perform)
