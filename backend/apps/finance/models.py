from django.conf import settings
from django.db import models
from django.db.models import F, Q
from django.db.models.functions import Lower
from apps.accounts.models import Owned

NAMED = (
    "operating_revenue",
    "operating_expense",
    "nonoperating_cash",
    "transfer",
    "loan_principal",
    "owner_equity",
    "asset_purchase",
    "refund_revenue",
    "refund_expense",
)
KINDS = (*NAMED, "unclassified")
UNRESOLVED = ("transfer", "loan_principal", "refund_revenue", "refund_expense")


class TransactionCategory(Owned):
    name = models.CharField(max_length=120)
    kind = models.CharField(max_length=24)
    archived_at = models.DateTimeField(null=True)
    revision = models.PositiveBigIntegerField(default=1)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                F("organization"),
                F("kind"),
                Lower("name"),
                condition=Q(archived_at__isnull=True),
                name="category_active_name",
            ),
            models.UniqueConstraint(
                fields=["organization", "id", "kind"], name="category_kind_anchor"
            ),
            models.CheckConstraint(
                condition=Q(kind__in=NAMED, revision__gte=1) & ~Q(name=""),
                name="category_named_kind",
            ),
        ]
        indexes = [models.Index(fields=["organization", "kind"])]


class TransactionClassification(Owned):
    loan = models.ForeignKey("finance.Loan", null=True, on_delete=models.PROTECT)
    transaction = models.ForeignKey(
        "ingestion.Transaction", on_delete=models.PROTECT, related_name="allocations"
    )
    revision = models.PositiveIntegerField()
    component_no = models.PositiveSmallIntegerField()
    amount = models.DecimalField(max_digits=24, decimal_places=8)
    kind = models.CharField(max_length=24)
    category = models.ForeignKey(
        TransactionCategory, on_delete=models.PROTECT, null=True
    )
    author = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    reason = models.CharField(max_length=500, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["organization", "transaction", "revision", "component_no"],
                name="allocation_component",
            ),
            models.CheckConstraint(
                condition=Q(kind__in=KINDS, revision__gte=1, component_no__gte=1)
                & ~Q(amount=0),
                name="allocation_shape",
            ),
        ]
        indexes = [
            models.Index(fields=["organization", "kind"]),
            models.Index(fields=["transaction", "revision"]),
        ]


# Imported here for Django model discovery.
from .relationship_models import Transfer, Refund, Loan

from .rec_coverage_models import CoverageDeclaration

from .obligation_models import Obligation, ObligationEvent, ObligationSettlement, ObligationGuardLock

from .reconciliation_models import Reconciliation, ReconciliationEvidence
