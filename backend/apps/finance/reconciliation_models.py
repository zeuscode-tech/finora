"""Append-only native checks. Each review is its own decision, not an update."""

from django.conf import settings
from django.db import models

from apps.accounts.models import Owned

P = models.PROTECT


def money(*, null=False):
    # SQL removes typmod in 0009, then CHECKs the bound and exact native
    # exponent BEFORE storage so PostgreSQL cannot silently round a direct write.
    return models.DecimalField(max_digits=48, decimal_places=8, null=null)


class Reconciliation(Owned):
    account = models.ForeignKey("accounts.FinancialAccount", on_delete=P)
    currency = models.ForeignKey("fx.Currency", on_delete=P)
    minor_units = models.PositiveSmallIntegerField()
    opening_stock = models.ForeignKey("accounts.OpeningBalance", on_delete=P)
    period_start = models.DateTimeField()
    period_end = models.DateTimeField()
    timezone_name = models.CharField(max_length=64)
    local_start = models.DateField()
    local_end = models.DateField()
    opening = money()
    inflows = money()
    outflows = money()
    net = money()
    expected_closing = money()
    observed_closing = money(null=True)
    variance = money(null=True)
    snapshot = models.ForeignKey(
        "accounts.AccountBalanceSnapshot", on_delete=P, null=True
    )
    snapshot_candidates = models.JSONField()
    boundary_claim = models.CharField(max_length=32, blank=True)
    arithmetic = models.CharField(max_length=16)
    status = models.CharField(max_length=16)
    coverage = models.CharField(max_length=16)
    coverage_summary = models.JSONField()
    reason_codes = models.JSONField()
    report_reasons = models.JSONField()
    posting_count = models.PositiveBigIntegerField()
    evidence_count = models.PositiveBigIntegerField()
    previous = models.OneToOneField(
        "self", null=True, on_delete=P, related_name="successor"
    )
    revision = models.PositiveBigIntegerField()
    data_revision = models.PositiveBigIntegerField()
    account_revision = models.PositiveBigIntegerField()
    known_at = models.DateTimeField()
    policy_version = models.CharField(max_length=48)
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=P)
    operation = models.CharField(max_length=16)
    reason = models.CharField(max_length=500, blank=True)
    key_hash = models.CharField(max_length=64)
    payload_digest = models.CharField(max_length=64)
    native_pin_digest = models.CharField(max_length=64)
    report_pin_digest = models.CharField(max_length=64)
    coverage_pin_digest = models.CharField(max_length=64)
    fingerprint = models.CharField(max_length=64)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["organization", "actor", "operation", "key_hash"],
                name="rec_permanent_request",
            ),
            models.UniqueConstraint(
                fields=[
                    "organization",
                    "account",
                    "period_start",
                    "period_end",
                    "revision",
                ],
                name="rec_scope_revision",
            ),
            models.UniqueConstraint(
                fields=["organization", "account", "currency", "id", "evidence_count"],
                name="rec_evidence_scope",
            ),
        ]
        indexes = [
            models.Index(fields=["organization", "-created_at", "-id"]),
            models.Index(fields=["organization", "account", "-period_end"]),
        ]


class ReconciliationEvidence(Owned):
    """A contiguous, sealed page sequence. No raw file bytes or descriptions."""

    account = models.ForeignKey(
        "accounts.FinancialAccount", on_delete=P, related_name="+"
    )
    currency = models.ForeignKey("fx.Currency", on_delete=P, related_name="+")
    reconciliation = models.ForeignKey(
        Reconciliation, related_name="evidence", on_delete=P
    )
    evidence_count = models.PositiveBigIntegerField()
    position = models.PositiveBigIntegerField()
    kind = models.CharField(max_length=16)
    transaction = models.ForeignKey("ingestion.Transaction", null=True, on_delete=P)
    source = models.ForeignKey("ingestion.TransactionSource", null=True, on_delete=P)
    amount = money(null=True)
    effective_at = models.DateTimeField(null=True)
    classification_revision = models.PositiveIntegerField(null=True)
    fx_snapshot = models.ForeignKey("fx.ExchangeRateSnapshot", null=True, on_delete=P)
    details = models.JSONField()

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["reconciliation", "position"], name="rec_position"
            ),
            models.UniqueConstraint(
                fields=["reconciliation", "transaction"],
                condition=models.Q(kind="posting"),
                name="rec_unique_posting",
            ),
        ]
