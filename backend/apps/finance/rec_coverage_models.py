"""Append-only operator claims. No bank verification and no cash side effects."""

from django.conf import settings
from django.db import models
from django.db.models import F, Q

from apps.accounts.models import Owned

P = models.PROTECT


class CoverageDeclaration(Owned):
    account = models.ForeignKey("accounts.FinancialAccount", on_delete=P)
    currency = models.ForeignKey("fx.Currency", on_delete=P)
    reporting_timezone = models.CharField(max_length=64)
    period_start = models.DateTimeField()
    period_end = models.DateTimeField()
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=P)
    source_type = models.CharField(max_length=16)
    source_reference = models.CharField(max_length=160)
    reason = models.CharField(max_length=300)
    batch = models.ForeignKey("ingestion.ImportBatch", on_delete=P, null=True)
    preview = models.ForeignKey("ingestion.ImportPreview", on_delete=P, null=True)
    nonmovement_reason = models.CharField(max_length=300, blank=True)
    supersedes = models.OneToOneField("self", related_name="replacement", on_delete=P, null=True)
    withdrawal = models.BooleanField(default=False)
    event_id = models.UUIDField()
    request_key_hash = models.CharField(max_length=64)
    payload_digest = models.CharField(max_length=64)
    reviewed_fingerprint = models.CharField(max_length=64)
    source_digest = models.CharField(max_length=64)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["organization", "account", "id"], name="cov57_scope"),
            models.UniqueConstraint(
                fields=["organization", "actor", "account", "event_id"],
                name="cov57_event",
            ),
            models.UniqueConstraint(
                fields=["organization", "actor", "account", "request_key_hash"],
                name="cov57_key",
            ),
            models.CheckConstraint(
                condition=Q(period_end__gt=F("period_start")),
                name="cov57_positive_span",
            ),
            models.CheckConstraint(
                condition=Q(
                    source_type="manual",
                    batch__isnull=True,
                    preview__isnull=True,
                    nonmovement_reason="",
                )
                | Q(
                    source_type="statement",
                    batch__isnull=False,
                    preview__isnull=False,
                ),
                name="cov57_source_shape",
            ),
            models.CheckConstraint(
                condition=Q(withdrawal=False) | Q(supersedes__isnull=False),
                name="cov57_withdrawal_shape",
            ),
        ]
        indexes = [
            models.Index(fields=["organization", "account", "period_end", "period_start"]),
        ]
