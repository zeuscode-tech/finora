"""05.6 dependency and payment-capacity reads. Call only after membership/tenant scope.

A settlement protects its whole movement against replacement/compensation. Refunds
consume the specific original classification, so a different split remains independent.
"""

from decimal import Decimal
from uuid import UUID
from urllib.parse import urlencode

from django.core import signing
from django.db.models import Count, Q, Sum
from rest_framework.exceptions import ValidationError

from apps.accounts.money import amount_string
from apps.accounts.services import Conflict, Stale
from .models import Refund, Transfer
from .obligations import active_settlements, eligible_component


PAGE_SIZE = 50
SALT = "finora.05.6.active-dependency-links.v1"
PARAM = {
    "transactions": "obligation_links_cursor",
    "imports": "rollback_blockers_cursor",
}


def read_token(params, resource):
    """GET detail did not previously need a cursor; an empty cursor is not page one."""
    if not params:
        return None
    key = PARAM[resource]
    if (
        set(params) != {key}
        or len(params.getlist(key)) != 1
        or not 1 <= len(params[key]) <= 1024
    ):
        raise ValidationError("Invalid dependency page parameters.")
    return params[key]


def scope(row, resource):
    return (resource, str(row.organization_id), str(row.pk), row.public_revision)


def after(token, context):
    if token is None:
        return None, None
    try:
        source, org, pk, revision, last, component = signing.loads(token, salt=SALT)
        if (source, org, pk) != context[:3] or not isinstance(revision, int):
            raise ValueError
        anchor = UUID(last)
        if component is not None and (
            source != "transactions"
            or type(component) is not int
            or not 1 <= component <= 32767
        ):
            raise ValueError
    except (TypeError, ValueError, signing.BadSignature):
        raise ValidationError("Invalid dependency cursor for this resource.") from None
    if revision != context[3]:
        raise Stale(
            "The dependency list changed. Reload the first page before continuing."
        )
    return anchor, component


def page_meta(context, total, last, more, component=None):
    meta = {"total": total, "has_more": bool(more)}
    if more:
        meta["next_cursor"] = signing.dumps([*context, str(last), component], salt=SALT)
    return meta


class SettlementDependency(Conflict):
    default_code = "settlement_dependency"

    def __init__(self, links, meta, context):
        self.blocking_links = links
        self.blocking_links_meta = meta
        self.blocking_links_next = None
        if meta["has_more"]:
            resource, org, pk, _ = context
            suffix = urlencode({PARAM[resource]: meta["next_cursor"]})
            self.blocking_links_next = (
                f"/api/v1/organizations/{org}/{resource}/{pk}?{suffix}"
            )
        super().__init__(
            "Release the active settlements before changing their financial evidence."
        )


def active_links(org_id, transaction_ids=None):
    """May also be used as a scoped correlated subquery for list projections."""
    q = active_settlements(org_id)
    return (
        q if transaction_ids is None else q.filter(transaction_id__in=transaction_ids)
    )


def blocker_page(query, context, *, anchor=None, component=None):
    # count() considers every eligible record; only response evidence is capped, never the guard.
    total = query.count()
    if not total:
        return [], page_meta(context, 0, None, False)
    q = query.filter(pk__gt=anchor) if anchor else query
    rows = list(
        q.order_by("pk").values_list("transaction_id", "obligation_id", "id")[
            : PAGE_SIZE + 1
        ]
    )
    links = [
        {"transaction_id": str(t), "obligation_id": str(o), "settlement_id": str(s)}
        for t, o, s in rows[:PAGE_SIZE]
    ]
    return links, page_meta(
        context,
        total,
        links[-1]["settlement_id"] if links else None,
        len(rows) > PAGE_SIZE,
        component,
    )


def require_clear(query, context, component=None):
    links, meta = blocker_page(query, context, component=component)
    if meta["total"]:
        raise SettlementDependency(links, meta, context)


def payment_fields(t, valuation, token=None):
    units = t.currency.minor_units
    current = [p for p in t.parts if p.revision == t.current_revision]
    context = scope(t, "transactions")
    anchor, component = after(token, context)
    all_links = active_links(t.organization_id, [t.pk])
    # <=100 current components per posting. SUM is exact even when only 50 evidence links are visible.
    usage = {
        row["component_no"]: (row["used"], row["n"])
        for row in all_links.order_by()
        .values("component_no")
        .annotate(used=Sum("native_amount"), n=Count("pk"))
    }
    total = sum(n for _, n in usage.values())
    page_total = (
        usage.get(component, (Decimal(0), 0))[1] if component is not None else total
    )
    visible = (
        all_links.filter(component_no=component) if component is not None else all_links
    )
    if anchor:
        visible = visible.filter(pk__gt=anchor)
    rows = (
        list(
            visible.order_by("pk").values_list(
                "id", "obligation_id", "component_no", "native_amount"
            )[: PAGE_SIZE + 1]
        )
        if page_total
        else []
    )
    links = [
        {
            "settlement_id": str(i),
            "obligation_id": str(o),
            "component_no": n,
            "amount_native": amount_string(a, units),
        }
        for i, o, n, a in rows[:PAGE_SIZE]
    ]
    meta = page_meta(
        context,
        page_total,
        links[-1]["settlement_id"] if links else None,
        len(rows) > PAGE_SIZE,
        component,
    )
    # This is a read projection. The command repeats its checks after acquiring the org lock.
    why = None
    if (
        t.status != "posted"
        or t.reverses_id
        or t.source.source_type not in ("manual", "statement", "provider")
    ):
        why = "not_posted_original"
    elif t.account.state != "active":
        why = "archived_account"
    elif not valuation.get("current"):
        why = "missing_snapshot"
    elif (
        Transfer.objects.filter(organization_id=t.organization_id, state="matched")
        .filter(Q(from_transaction_id=t.pk) | Q(to_transaction_id=t.pk))
        .exists()
    ):
        why = "transfer_link"
    elif Refund.objects.filter(
        organization_id=t.organization_id, state="matched", refund_transaction_id=t.pk
    ).exists():
        why = "refund_leg"
    refund_components = set(
        Refund.objects.filter(
            organization_id=t.organization_id,
            state="matched",
            original_transaction_id=t.pk,
        )
        .order_by()
        .values_list("original_allocation_id", flat=True)
        .distinct()
    )
    components = []
    for p in current:
        used = usage.get(p.component_no, (Decimal(0), 0))[0]
        available = abs(p.amount) - used
        reason = why
        direction = "receivable" if p.amount > 0 else "payable"
        if not reason and not eligible_component(direction, p):
            reason = "unsupported_component"
        if not reason and p.pk in refund_components:
            reason = "refund_original_component"
        if not reason and available == 0:
            reason = "fully_allocated"
        components.append(
            {
                "component_no": p.component_no,
                "classification_revision": p.revision,
                "kind": p.kind,
                "amount": amount_string(p.amount, units),
                "allocated_native": amount_string(used, units),
                "available_native": amount_string(available, units),
                "eligible": not bool(reason),
                "reason": reason,
            }
        )
    return {
        "obligation_protected": bool(total),
        "obligation_links": links,
        "obligation_links_meta": meta,
        "settlement_components": components,
    }
