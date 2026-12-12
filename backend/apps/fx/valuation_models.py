"""Global public reference evidence and isolated append-only flow valuations."""

import uuid
from django.conf import settings
from django.db import models
from django.db.models import Q, F
from django.utils import timezone

P = models.PROTECT


class ExchangeRate(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    source_currency = models.ForeignKey("fx.Currency", on_delete=P, related_name="+")
    target_currency = models.ForeignKey("fx.Currency", on_delete=P, related_name="+")
    effective_on = models.DateField()
    rate = models.DecimalField(max_digits=30, decimal_places=14)
    provider = models.CharField(max_length=32)
    source_revision = models.CharField(max_length=96)
    payload_digest = models.CharField(max_length=64)
    published_at = models.DateTimeField(null=True)
    recorded_at = models.DateTimeField(default=timezone.now)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=[
                    "provider",
                    "source_currency",
                    "target_currency",
                    "effective_on",
                    "source_revision",
                ],
                name="fx_public_quote_revision",
            ),
            models.CheckConstraint(
                condition=Q(rate__gt=0) & ~Q(source_currency=F("target_currency")),
                name="fx_public_rate_shape",
            ),
        ]
        indexes = [
            models.Index(
                fields=[
                    "source_currency",
                    "target_currency",
                    "effective_on",
                    "-recorded_at",
                ]
            )
        ]


class ExchangeRateSnapshot(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    organization = models.ForeignKey("organizations.Organization", on_delete=P)
    transaction = models.ForeignKey(
        "ingestion.Transaction", on_delete=P, related_name="fx_history"
    )
    source = models.ForeignKey("ingestion.TransactionSource", on_delete=P)
    original_amount = models.DecimalField(max_digits=24, decimal_places=8)
    source_currency = models.ForeignKey("fx.Currency", on_delete=P, related_name="+")
    target_currency = models.ForeignKey("fx.Currency", on_delete=P, related_name="+")
    source_units = models.PositiveSmallIntegerField()
    target_units = models.PositiveSmallIntegerField()
    effective_at = models.DateTimeField()
    reporting_timezone = models.CharField(max_length=64)
    business_date = models.DateField()
    kind = models.CharField(max_length=10)
    unavailable_reason = models.CharField(max_length=40, blank=True)
    rate = models.DecimalField(max_digits=30, decimal_places=14, null=True)
    rate_on = models.DateField(null=True)
    base_amount = models.DecimalField(max_digits=24, decimal_places=8, null=True)
    reference = models.ForeignKey(ExchangeRate, on_delete=P, null=True)
    transfer = models.ForeignKey("finance.Transfer", on_delete=P, null=True)
    transfer_revision = models.PositiveIntegerField(null=True)
    method = models.CharField(max_length=24)
    policy = models.CharField(max_length=64)
    revision = models.PositiveIntegerField()
    supersedes = models.OneToOneField(
        "self", on_delete=P, null=True, related_name="superseded_by"
    )
    classification_revision = models.PositiveIntegerField()
    org_revision = models.PositiveBigIntegerField()
    created_at = models.DateTimeField(default=timezone.now)
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=P, null=True)
    reason = models.CharField(max_length=500, blank=True)
    event_id = models.UUIDField()
    request_digest = models.CharField(max_length=64)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["transaction", "revision"], name="fx_posting_revision"
            ),
            models.UniqueConstraint(
                fields=["organization", "event_id"], name="fx_permanent_request"
            ),
            models.CheckConstraint(
                condition=Q(revision__gte=1, classification_revision__gte=1),
                name="fx_revision_positive",
            ),
            models.CheckConstraint(
                condition=Q(
                    kind="missing",
                    rate__isnull=True,
                    base_amount__isnull=True,
                    rate_on__isnull=True,
                )
                | Q(
                    kind__in=["identity", "reference", "actual", "manual"],
                    rate__gt=0,
                    rate__isnull=False,
                    base_amount__isnull=False,
                    rate_on__isnull=False,
                ),
                name="fx_available_shape",
            ),
        ]
        indexes = [
            models.Index(fields=["organization", "transaction", "-revision"]),
            models.Index(fields=["organization", "kind", "business_date"]),
        ]
