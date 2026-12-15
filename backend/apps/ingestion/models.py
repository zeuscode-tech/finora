"""Immutable provenance and signed financial facts. SQL guards live in finance.0003."""

from django.conf import settings
from django.db import models
from django.db.models import Q
from apps.accounts.models import Owned

P = models.PROTECT
STATES = ("posted", "pending", "voided")


class TransactionSource(Owned):
    account = models.ForeignKey("accounts.FinancialAccount", on_delete=P)
    currency = models.ForeignKey("fx.Currency", on_delete=P)
    original_amount = models.DecimalField(max_digits=24, decimal_places=8)
    event_id = models.UUIDField()
    fingerprint = models.CharField(max_length=64)
    payload_digest = models.CharField(max_length=64)
    source_type = models.CharField(max_length=24, default="manual")
    import_record = models.ForeignKey("ingestion.ImportRecord", null=True, on_delete=P)
    provider_event = models.ForeignKey("integration.ProviderEvent", null=True, on_delete=P)
    author = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=P)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["organization", "event_id"], name="src_permanent_event"
            ),
            models.UniqueConstraint(
                fields=["organization", "account", "fingerprint"],
                name="src_fingerprint",
            ),
            models.UniqueConstraint(
                fields=["organization", "account", "currency", "id", "original_amount"],
                name="src_scoped_fact",
            ),
            models.CheckConstraint(
                condition=(
                    Q(source_type="manual", import_record__isnull=True, provider_event__isnull=True)
                    | Q(source_type__in=["statement","import_reversal"], import_record__isnull=False, provider_event__isnull=True)
                    | Q(source_type__in=["provider","provider_reversal"], import_record__isnull=True, provider_event__isnull=False)
                ) & ~Q(original_amount=0),
                name="src_origin_nonzero",
            ),
            models.UniqueConstraint(fields=["provider_event","source_type"],condition=Q(provider_event__isnull=False),name="bank_source_once"),
            models.UniqueConstraint(fields=["import_record","source_type"],condition=Q(import_record__isnull=False),name="imp_source_once"),
        ]


class Transaction(Owned):
    account = models.ForeignKey(
        "accounts.FinancialAccount", on_delete=P, related_name="movements"
    )
    currency = models.ForeignKey("fx.Currency", on_delete=P)
    source = models.OneToOneField(
        TransactionSource, on_delete=P, related_name="movement"
    )
    amount = models.DecimalField(max_digits=24, decimal_places=8)
    effective_at = models.DateTimeField()
    description = models.CharField(max_length=500)
    counterparty = models.CharField(max_length=160, null=True, blank=True)
    status = models.CharField(max_length=10, default="posted")
    current_revision = models.PositiveIntegerField(default=1)
    revision = models.PositiveBigIntegerField(default=1)
    voided_at = models.DateTimeField(null=True)
    reverses = models.OneToOneField(
        "self", on_delete=P, null=True, related_name="compensation"
    )

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["organization", "id"], name="txn_org_anchor"
            ),
            models.UniqueConstraint(
                fields=["organization", "account", "currency", "id"],
                name="txn_account_anchor",
            ),
            models.CheckConstraint(
                condition=Q(status__in=STATES, current_revision__gte=1, revision__gte=1)
                & ~Q(amount=0),
                name="txn_posting_shape",
            ),
            models.CheckConstraint(
                condition=Q(status="voided", voided_at__isnull=False)
                | Q(status__in=["posted", "pending"], voided_at__isnull=True),
                name="txn_void_marker",
            ),
        ]
        indexes = [
            models.Index(fields=["organization", "-effective_at", "-id"]),
            models.Index(fields=["organization", "account", "effective_at"]),
            models.Index(fields=["organization","account","amount","effective_at"],name="b07_economic_match"),
            models.Index(fields=["organization", "status", "-effective_at"]),
        ]

from .import_models import ImportBatch, ImportMapping, ImportPreview, ImportRecord, ImportJob, ImportOutcome, ImportRaw
