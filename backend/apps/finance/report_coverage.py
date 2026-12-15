"""Small immutable coverage preview for an already-authorized report scope.

Financial amounts and current-vs-stale decisions remain the financial engine's.
Never recompute a saved check's coverage with today's declarations. The page
shows the stored decision time/count and at most three exact gap intervals;
source documents, notes, references and actors are not part of this projection.
"""

from apps.accounts.services import Conflict
from .reconciliation_models import Reconciliation

GAP_PREVIEW = 3


def describe(account, start, end, opinion):
    """Called inside the reporting read transaction for its exact account span."""
    period = {"period_start": start.isoformat(), "period_end": end.isoformat()}
    if opinion is None:
        # No saved check: this says nothing about how much source material exists.
        return {
            **period, "state": "not_assessed", "gap_count": None, "gaps": [],
            "declaration_count": None, "source_count": None, "reason_codes": [],
            "known_at": None, "reviewed_at": None,
        }
    checks = Reconciliation.objects.filter(
        pk=opinion["id"], organization_id=account.organization_id,
        account_id=account.pk, currency_id=account.currency_id,
        period_start=start, period_end=end, fingerprint=opinion["fingerprint"],
    )
    fields = ("gap_count", "declaration_count", "source_count", "reason_codes")
    # Extract limited JSON keys in PostgreSQL rather than materializing all the
    # declarations/source metadata in this service or in the report fingerprint.
    row = checks.values(
        "coverage", "operation", "known_at", "created_at",
        *(f"coverage_summary__{name}" for name in fields),
        *(f"coverage_summary__gaps__{idx}" for idx in range(GAP_PREVIEW)),
    ).first()
    if row is None:
        raise Conflict("The selected saved check does not belong to this account interval.")
    gaps = []
    for index in range(GAP_PREVIEW):
        gap = row[f"coverage_summary__gaps__{index}"]
        if gap is not None:
            gaps.append({field: gap[field] for field in ("period_start", "period_end")})
    return {
        **period, **{field: row[f"coverage_summary__{field}"] for field in fields},
        "state": row["coverage"], "known_at": row["known_at"].isoformat(),
        "reviewed_at": row["created_at"].isoformat() if row["operation"] == "review" else None,
        "gaps": gaps,
    }
