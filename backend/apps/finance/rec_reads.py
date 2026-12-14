"""Bounded history/evidence views. No recalculation or mutation during paging."""

from uuid import UUID
import re

from django.core import signing
from django.db.models import Exists, OuterRef, Q
from rest_framework.exceptions import NotFound, ValidationError

from apps.accounts.models import FinancialAccount
from apps.accounts.services import Stale, localdate, timestamp
from apps.ingestion.models import ImportBatch
from .models import Reconciliation, ReconciliationEvidence
from .reconciliation import evidence_data, projection, read_scope


class StaleCursor(Stale):
    default_code = "stale_cursor"


class Page:
    """A keyset may only continue in the exact authorized context it began in.

    The same authorized snapshot as preview/detail fixes each page at one
    consistent version. Across requests, a revision change
    fails closed even for an unrelated write. Restarting pagination does *not*
    replace the frozen evidence of a specific saved decision.
    """

    salt = "finora.reconciliation.page.v1"

    def __init__(self, user, org, params, *, allowed, check=None):
        if set(params) - allowed - {"limit", "cursor"} or any(
            len(params.getlist(k)) != 1 for k in params
        ):
            raise ValidationError("Unknown or repeated reconciliation parameter.")
        size = params.get("limit", "20")
        if not re.fullmatch("[1-9][0-9]?", size) or int(size) > 50:
            raise ValidationError({"limit": "Expected an integer from 1 to 50."})
        self.limit = int(size)
        self.scope = {
            "org": str(org.pk),
            "user": str(user.pk),
            "limit": self.limit,
            "filters": {key: params[key] for key in allowed if key in params},
            "check": str(check.pk) if check is not None else None,
            "account": str(check.account_id) if check is not None else None,
        }
        self.revision = [
            org.data_revision,
            org.authorization_revision,
            org.timezone,
            # Uploading a new source need not change the cash revision. Text
            # and byte retention changes never delete its normalized batch.
            (
                check.fingerprint
                if check is not None
                else ImportBatch.objects.filter(organization_id=org.pk).count()
            ),
        ]
        self.after = None
        if "cursor" not in params:
            return
        token = params["cursor"]
        try:
            if not 1 <= len(token) <= 1600:
                raise ValueError
            scope, revision, after = signing.loads(token, salt=self.salt)
            if scope != self.scope:
                raise ValueError
            if revision != self.revision:
                raise StaleCursor("The register changed. Reload from the first page.")
            # Only values serialized by meta() below can pass the signature.
            self.after = after
        except (TypeError, ValueError, signing.BadSignature):
            raise ValidationError(
                {"cursor": "Invalid cursor or page context."}
            ) from None

    def meta(self, after):
        if after is None:
            return {}
        return {
            "next_cursor": signing.dumps(
                [self.scope, self.revision, after], salt=self.salt
            )
        }


def listing(user, org_id, params):
    with read_scope(user, org_id) as org:
        return _listing(user, org, params)


def _listing(user, org, params):
    page = Page(user, org, params, allowed={"account_id", "from", "to_exclusive"})
    rows = (
        Reconciliation.objects.filter(organization_id=org.pk)
        .select_related("organization")
        # Source expiry is time-dependent even when no ledger write occurred.
        # Test existence without fetching a full JSON summary for each row:
        # only detail may assert a live matching assessment for those accounts.
        .annotate(
            rec_source_count=Exists(
                ImportBatch.objects.filter(
                    organization_id=org.pk, account_id=OuterRef("account_id")
                )
            )
        )
        .defer("coverage_summary", "snapshot_candidates")
    )
    if "account_id" in params:
        raw = params["account_id"]
        try:
            pk = UUID(raw)
            if str(pk) != raw.lower():
                raise ValueError
        except ValueError:
            raise ValidationError({"account_id": "Expected an account UUID."}) from None
        if not FinancialAccount.objects.filter(organization_id=org.pk, pk=pk).exists():
            raise NotFound("Account not found.")
        rows = rows.filter(account_id=pk)
    # Filter by frozen local start date, not by today's workspace time zone.
    first = localdate(params["from"], "from") if "from" in params else None
    last = (
        localdate(params["to_exclusive"], "to_exclusive")
        if "to_exclusive" in params
        else None
    )
    if first and last and first >= last:
        raise ValidationError({"to_exclusive": "End must follow start."})
    if first:
        rows = rows.filter(local_start__gte=first)
    if last:
        rows = rows.filter(local_start__lt=last)
    if page.after is not None:
        instant, pk = page.after
        at = timestamp(instant)
        rows = rows.filter(Q(created_at__lt=at) | Q(created_at=at, pk__lt=pk))
    found = list(rows.order_by("-created_at", "-pk")[: page.limit + 1])
    more = len(found) > page.limit
    visible = found[: page.limit]
    return {
        "items": [projection(row, current=False) for row in visible],
        "meta": page.meta(
            [visible[-1].created_at.isoformat(), str(visible[-1].pk)] if more else None
        ),
    }


def evidence(user, org_id, pk, params):
    with read_scope(user, org_id) as org:
        return _evidence(user, org, pk, params)


def _evidence(user, org, pk, params):
    check = (
        Reconciliation.objects.filter(organization_id=org.pk, pk=pk)
        .only("id", "account_id", "fingerprint", "evidence_count")
        .first()
    )
    if check is None:
        raise NotFound("Reconciliation not found.")
    page = Page(user, org, params, allowed={"kind"}, check=check)
    # Scope through the checked parent even if a caller knows an unrelated UUID.
    rows = (
        ReconciliationEvidence.objects.filter(
            organization_id=org.pk,
            account_id=check.account_id,
            reconciliation_id=pk,
            reconciliation__organization_id=org.pk,
        )
        .select_related("reconciliation")
        .defer(
            "reconciliation__coverage_summary", "reconciliation__snapshot_candidates"
        )
    )
    total = check.evidence_count
    if "kind" in params:
        if params["kind"] not in {"posting", "coverage", "relationship"}:
            raise ValidationError(
                {"kind": "Expected posting, relationship or coverage."}
            )
        rows = rows.filter(kind=params["kind"])
        total = rows.count()
    if page.after is not None:
        rows = rows.filter(position__gt=page.after)
    found = list(rows.order_by("position")[: page.limit + 1])
    visible = found[: page.limit]
    return {
        "items": [evidence_data(row) for row in visible],
        "meta": {
            "total": total,
            "fingerprint": check.fingerprint,
            **page.meta(visible[-1].position if len(found) > page.limit else None),
        },
    }
