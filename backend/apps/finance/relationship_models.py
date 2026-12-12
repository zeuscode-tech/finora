"""Immutable linkage evidence over existing cash movements, never independent postings."""

from django.conf import settings
from django.db import models
from django.db.models import Q
from apps.accounts.models import Owned

P = models.PROTECT


class Registered(Owned):
    event_id = models.UUIDField()
    payload_digest = models.CharField(max_length=64)
    author = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=P, related_name="+")
    revision = models.PositiveBigIntegerField(default=1)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        abstract = True
        constraints = [
            models.UniqueConstraint(
                fields=["organization", "author", "event_id"],
                name="%(class)s_creation_event",
            ),
            models.UniqueConstraint(
                fields=["organization", "id"], name="%(class)s_tenant_key"
            ),
        ]


class Link(Registered):
    state = models.CharField(max_length=10, default="matched")
    ended_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, on_delete=P, related_name="+"
    )
    ended_at = models.DateTimeField(null=True)
    reason = models.CharField(max_length=500, blank=True)

    class Meta(Registered.Meta):
        abstract = True
        indexes = [models.Index(fields=["organization", "state", "-created_at"])]


class Transfer(Link):
    from_transaction = models.ForeignKey(
        "ingestion.Transaction", on_delete=P, related_name="+"
    )
    to_transaction = models.ForeignKey(
        "ingestion.Transaction", on_delete=P, related_name="+"
    )
    actual_rate = models.DecimalField(max_digits=30, decimal_places=14, null=True)

    class Meta(Link.Meta):
        constraints = Link.Meta.constraints + [
            models.UniqueConstraint(
                fields=["organization", "from_transaction"],
                condition=Q(state="matched"),
                name="active_transfer_from",
            ),
            models.UniqueConstraint(
                fields=["organization", "to_transaction"],
                condition=Q(state="matched"),
                name="active_transfer_to",
            ),
        ]


class Refund(Link):
    original_transaction = models.ForeignKey(
        "ingestion.Transaction", on_delete=P, related_name="+"
    )
    refund_transaction = models.ForeignKey(
        "ingestion.Transaction", on_delete=P, related_name="+"
    )
    original_allocation = models.ForeignKey(
        "finance.TransactionClassification", on_delete=P, related_name="refund_evidence"
    )
    amount_original_currency = models.DecimalField(max_digits=24, decimal_places=8)
    kind = models.CharField(max_length=12)

    class Meta(Link.Meta):
        constraints = Link.Meta.constraints + [
            models.UniqueConstraint(
                fields=["organization", "refund_transaction"],
                condition=Q(state="matched"),
                name="active_refund_event",
            ),
            models.CheckConstraint(
                condition=Q(
                    amount_original_currency__gt=0, kind__in=["customer", "supplier"]
                ),
                name="refund_value_kind",
            ),
        ]
        indexes = Link.Meta.indexes + [
            models.Index(fields=["organization", "original_allocation", "state"])
        ]


class Loan(Registered):
    name = models.CharField(max_length=160)
    direction = models.CharField(max_length=10)
    currency = models.ForeignKey("fx.Currency", on_delete=P)
    counterparty = models.CharField(max_length=160, blank=True)
    opening_principal = models.DecimalField(max_digits=24, decimal_places=8)
    opening_date = models.DateField()
    opening_timezone = models.CharField(max_length=64)
    status = models.CharField(max_length=10, default="open")

    class Meta(Registered.Meta):
        constraints = Registered.Meta.constraints + [
            models.CheckConstraint(
                condition=Q(
                    opening_principal__gte=0,
                    status__in=["open", "closed"],
                    direction__in=["borrowed", "lent"],
                )
                & ~Q(name=""),
                name="loan_shape",
            )
        ]
        indexes = [models.Index(fields=["organization", "status", "currency"])]
