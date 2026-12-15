"""Conservative review evidence, never a provider interval attestation.

A known future observation alone cannot dispute an earlier slice. A possible
movement *before* its start still matters to opening stock. Unlocated, undated
facts are kept; a later removal/change still challenges its earlier owned cash.
"""

from datetime import time, timedelta
from zoneinfo import ZoneInfo
from django.db.models import Count, Max, Q, Subquery, Exists, OuterRef
from apps.ingestion.models import TransactionSource as Source
from .event_models import ProviderEvent as Event, ProviderIdentity as Identity, ReviewDecision as Decision


def evidence(account, start, end):
    from .models import ExternalAccount

    mapped = list(
        ExternalAccount.objects.filter(
            organization_id=account.organization_id, financial_account=account
        ).values_list(
            "id",
            "connection_id",
            "revision",
            "connection__generation",
            "connection__state",
            "connection__scope_revision",
            "connection__last_error",
        )
    )
    prior = Source.objects.filter(
        organization_id=account.organization_id,
        account=account,
        provider_event__isnull=False,
        movement__effective_at__lt=end,
    )
    if not mapped and not prior.exists():
        return None
    org = account.organization_id
    # A local date doesn't establish an exact provider instant. Include the day
    # at partial cutoffs. At exact local midnight the end date itself is absent.
    local_end = end.astimezone(ZoneInfo(account.opening_timezone))
    date_limit = (
        local_end.date()
        if local_end.time() == time.min
        else local_end.date() + timedelta(days=1)
    )
    rows = (
        Event.objects.filter(organization_id=org)
        .filter(
            Q(identity__external_account_id__in=[r[0] for r in mapped])
            | Q(identity_id__in=Subquery(prior.values("provider_event__identity_id")))
            | Q(
                connection_id__in=[r[1] for r in mapped],
                identity__external_account__financial_account__isnull=True,
            )
        )
        .filter(
            ~Exists(
                Event.objects.filter(
                    identity_id=OuterRef("identity_id"), version__gt=OuterRef("version")
                )
            )
        )
    )
    earlier_cash = Decision.objects.filter(
        organization_id=org,
        event__identity_id=OuterRef("identity_id"),
        action__in=("approve", "distinct", "duplicate"),
        movement__account=account,
        movement__effective_at__lt=end,
    )
    # A provider's removed fact may have no date. A previous known version can
    # positively locate its date; when nothing is known, retain the gap.
    earlier_fact = Event.objects.filter(
        identity_id=OuterRef("identity_id"), effective_date__lt=date_limit
    )
    any_dated = Event.objects.filter(
        identity_id=OuterRef("identity_id"), effective_date__isnull=False
    )
    rows = rows.filter(
        Q(effective_timestamp__lt=end)
        | Q(effective_timestamp__isnull=True, effective_date__lt=date_limit)
        | (
            Q(effective_date__isnull=True)
            & (Q(Exists(earlier_fact)) | ~Q(Exists(any_dated)))
        )
        | Q(Exists(earlier_cash))
    )
    own = Decision.objects.filter(
        organization_id=org,
        event__identity_id=OuterRef("identity_id"),
        action__in=("approve", "distinct"),
        movement__status="posted",
    )
    event_decisions = Decision.objects.filter(organization_id=org, event_id=OuterRef("id"))
    # Reversing the original is only half of an amount/currency/date correction:
    # the modified provider fact still needs separate approval or explicit exclusion.
    # A removed fact, by contrast, has no replacement to infer.
    resolved = event_decisions.exclude(action="duplicate", movement__status="voided").exclude(
        action="compensate", event__change="modified"
    )
    skipped = Decision.objects.filter(organization_id=org,
        event__identity_id=OuterRef("identity_id"), action="duplicate")
    collision = Identity.objects.filter(organization_id=org,
        transaction_key=OuterRef("identity__transaction_key")).exclude(pk=OuterRef("identity_id"))
    resolved_pending = Event.objects.filter(
        organization_id=org,
        connection_id=OuterRef("connection_id"),
        identity__namespace=OuterRef("identity__namespace"),
        related_pending_key=OuterRef("identity__transaction_key"),
        pending=False,
    ).exclude(related_pending_key="")
    rows = rows.annotate(
        decided=Exists(resolved),
        owns=Exists(own),
        compensated=Exists(event_decisions.filter(action="compensate")),
        skipped=Exists(skipped),
        collides=Exists(collision),
        superseded_pending=Exists(resolved_pending),
    )
    amounts = rows.aggregate(
        facts=Count("id"),
        unreviewed=Count(
            "id",
            filter=(
                Q(decided=False)
                & (~Q(change="removed") | Q(skipped=True))
                & ~Q(pending=True, superseded_pending=True)
            ) | (Q(collides=True) & (Q(owns=True) | Q(skipped=True))),
        ),
        # Even a metadata-only changed observation requires a decision until
        # proven harmless against the actual owned source.
        corrections=Count(
            "id", filter=Q(decided=False) & (
                Q(owns=True, change__in=("modified", "removed"))
                | Q(compensated=True, change="modified")
            )
        ),
        latest=Max("created_at"),
    )
    unresolved_unknown = rows.filter(
        Q(identity__external_account__financial_account__isnull=True), decided=False
    ).exists()
    operational_gap = any(
        state not in ("active", "revoked") or last_error
        for _, _, _, _, state, _, last_error in mapped
    )
    reasons = []
    if amounts["unreviewed"] or unresolved_unknown:
        reasons.append("PROVIDER_REVIEW_REQUIRED")
    if amounts["corrections"]:
        reasons.append("PROVIDER_CORRECTION_PENDING")
    if operational_gap:
        reasons.append("PROVIDER_GAP")
    return {
        "kind": "provider_scope",
        "policy": "bank_read_only.v1",
        "interval_proven": False,
        "scope_basis": "opening_and_pre_end_facts_or_older_owned_movement; unlocated_dates_conservative",
        "reason_codes": reasons,
        "blocking": bool(reasons),
        "account_id": str(account.pk),
        "connection_count": len(mapped),
        "mapped_scopes": [
            [str(row[0]), str(row[1]), *row[2:]] for row in sorted(mapped)
        ],
        "current_identities": amounts["facts"],
        "review_required": amounts["unreviewed"],
        "correction_required": amounts["corrections"],
        "last_normalized_at": (
            amounts["latest"].isoformat() if amounts["latest"] else None
        ),
    }
