"""Commitments and allocation evidence. Cash and FX always belong to the original posting."""

import uuid

from django.conf import settings
from django.db import models
from django.db.models import Q, F
from django.utils import timezone

P = models.PROTECT


class ObligationGuardLock(models.Model):
    """MVCC serialization token for direct and service writers; not financial evidence."""

    organization = models.OneToOneField(
        "organizations.Organization", primary_key=True, on_delete=P
    )
    marker = models.BooleanField(default=False)

    class Meta:
        db_table = "finance_obligation_guard_lock"


class Evidence(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    organization = models.ForeignKey("organizations.Organization", on_delete=P)
    author = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=P, related_name="+")
    event_id = models.UUIDField()
    payload_digest = models.CharField(max_length=64)
    created_at = models.DateTimeField(default=timezone.now, editable=False)

    class Meta:
        abstract = True


class Obligation(Evidence):
    direction = models.CharField(max_length=10)
    counterparty = models.CharField(max_length=160)
    currency = models.ForeignKey("fx.Currency", on_delete=P)
    minor_units = models.PositiveSmallIntegerField()
    total_amount = models.DecimalField(max_digits=24, decimal_places=8)
    issued_on = models.DateField(null=True)
    due_on = models.DateField(null=True)
    description = models.CharField(max_length=500, blank=True)
    creation_timezone = models.CharField(max_length=64)
    creation_date = models.DateField()
    cancelled_at = models.DateTimeField(null=True)
    revision = models.PositiveBigIntegerField(default=1)
    updated_at = models.DateTimeField(default=timezone.now)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["organization", "author", "event_id"], name="obl_creation_event"
            ),
            models.UniqueConstraint(
                fields=["organization", "id"], name="obl_tenant_key"
            ),
            models.CheckConstraint(
                condition=Q(
                    direction__in=["receivable", "payable"],
                    total_amount__gt=0,
                    revision__gte=1,
                )
                & ~Q(counterparty=""),
                name="obl_positive_face",
            ),
            models.CheckConstraint(
                condition=Q(issued_on__isnull=True)
                | Q(issued_on__lte=F("creation_date")),
                name="obl_issued_not_future",
            ),
            models.CheckConstraint(
                condition=Q(issued_on__isnull=True)
                | Q(due_on__isnull=True)
                | Q(due_on__gte=F("issued_on")),
                name="obl_due_after_issue",
            ),
        ]
        indexes = [
            models.Index(fields=["organization", "direction", "due_on", "id"]),
            models.Index(fields=["organization", "currency", "cancelled_at", "id"]),
            models.Index(fields=["organization", "-created_at", "-id"]),
        ]


class ObligationSettlement(Evidence):
    obligation = models.ForeignKey(Obligation, on_delete=P, related_name="settlements")
    transaction = models.ForeignKey(
        "ingestion.Transaction", on_delete=P, related_name="obligation_settlements"
    )
    classification = models.ForeignKey(
        "finance.TransactionClassification",
        on_delete=P,
        related_name="obligation_settlements",
    )
    classification_revision = models.PositiveIntegerField()
    component_no = models.PositiveSmallIntegerField()
    source = models.ForeignKey(
        "ingestion.TransactionSource", on_delete=P, related_name="+"
    )
    account = models.ForeignKey(
        "accounts.FinancialAccount", on_delete=P, related_name="+"
    )
    native_currency = models.ForeignKey("fx.Currency", on_delete=P, related_name="+")
    obligation_currency = models.ForeignKey(
        "fx.Currency", on_delete=P, related_name="+"
    )
    native_units = models.PositiveSmallIntegerField()
    obligation_units = models.PositiveSmallIntegerField()
    native_amount = models.DecimalField(max_digits=24, decimal_places=8)
    obligation_amount = models.DecimalField(max_digits=24, decimal_places=8)
    valuation = models.ForeignKey(
        "fx.ExchangeRateSnapshot", on_delete=P, related_name="+"
    )
    valuation_revision = models.PositiveIntegerField()
    effective_at = models.DateTimeField()
    business_date = models.DateField()
    business_timezone = models.CharField(max_length=64)
    execution_kind = models.CharField(max_length=16)
    actual_rate = models.DecimalField(max_digits=30, decimal_places=14, null=True)
    execution_on = models.DateField(null=True)
    execution_reason = models.CharField(max_length=500, blank=True)
    execution_reference = models.CharField(max_length=160, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["organization", "obligation", "author", "event_id"],
                name="obls_creation_event",
            ),
            models.UniqueConstraint(
                fields=["organization", "obligation", "id"], name="obls_owner_key"
            ),
            models.CheckConstraint(
                condition=Q(
                    native_amount__gt=0,
                    obligation_amount__gt=0,
                    valuation_revision__gte=1,
                    classification_revision__gte=1,
                    component_no__gte=1,
                ),
                name="obls_positive_amounts",
            ),
            models.CheckConstraint(
                condition=(
                    Q(
                        execution_kind="identity",
                        native_currency=F("obligation_currency"),
                        native_amount=F("obligation_amount"),
                        actual_rate__isnull=True,
                        execution_on__isnull=True,
                        execution_reason="",
                        execution_reference="",
                    )
                    | (
                        Q(
                            execution_kind="user_actual",
                            actual_rate__gt=0,
                            actual_rate__isnull=False,
                            execution_on__isnull=False,
                            execution_on=F("business_date"),
                        )
                        & ~Q(native_currency=F("obligation_currency"))
                        & ~Q(execution_reason="")
                        & ~Q(execution_reference="")
                    )
                ),
                name="obls_execution_shape",
            ),
        ]
        indexes = [
            models.Index(fields=["organization", "obligation", "business_date"]),
            models.Index(fields=["organization", "transaction", "classification"]),
        ]


class ObligationEvent(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    organization = models.ForeignKey("organizations.Organization", on_delete=P)
    obligation = models.ForeignKey(
        Obligation, on_delete=P, related_name="history_events"
    )
    settlement = models.ForeignKey(
        ObligationSettlement, on_delete=P, related_name="history_events", null=True
    )
    author = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=P, related_name="+")
    kind = models.CharField(max_length=16)
    revision = models.PositiveBigIntegerField()
    reviewed_classification_revision = models.PositiveIntegerField(null=True)
    reviewed_valuation_revision = models.PositiveIntegerField(null=True)
    recorded_at = models.DateTimeField(default=timezone.now)
    effective_on = models.DateField()
    due_on = models.DateField(null=True)
    reason = models.CharField(max_length=500, blank=True)
    event_id = models.UUIDField()
    payload_digest = models.CharField(max_length=64)
    request_scope = models.CharField(max_length=72)
    request_key_hash = models.CharField(max_length=64)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["obligation", "revision"], name="oblev_sequential"
            ),
            models.UniqueConstraint(
                fields=["organization", "author", "request_scope", "event_id"],
                name="oblev_durable_event",
            ),
            models.UniqueConstraint(
                fields=["organization", "author", "request_scope", "request_key_hash"],
                name="oblev_http_identity",
            ),
            models.UniqueConstraint(
                fields=["settlement", "kind"],
                condition=Q(settlement__isnull=False),
                name="oblev_link_once",
            ),
            models.CheckConstraint(
                condition=(
                    Q(kind__in=["attached", "released"], settlement__isnull=False)
                    | Q(
                        kind__in=["created", "due_changed", "cancelled"],
                        settlement__isnull=True,
                    )
                )
                & Q(revision__gte=1),
                name="oblev_kind_shape",
            ),
        ]
        indexes = [
            models.Index(
                fields=["organization", "obligation", "recorded_at", "revision"]
            ),
        ]
