"""Versioned human review, never an additional ledger or bank credential store."""
from django.conf import settings
from django.db import models
from django.db.models import F, Q

from apps.accounts.models import Owned

P = models.PROTECT
USER = settings.AUTH_USER_MODEL
OPERATING = ("operating_revenue", "operating_expense")
ORIGINS = ("manual", "statement", "provider")
INTERVALS = (6, 12, 24)


class ClassificationRule(Owned):
    revision = models.PositiveIntegerField(default=1)
    archived = models.BooleanField(default=False)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["organization", "id"], name="bank_rule_scope"),
            models.CheckConstraint(condition=Q(revision__gte=1), name="bank_rule_positive_rev"),
        ]
        indexes = [models.Index(fields=["organization", "archived", "id"])]


class ClassificationRuleVersion(Owned):
    rule = models.ForeignKey(ClassificationRule, related_name="versions", on_delete=P)
    revision = models.PositiveIntegerField()
    archived = models.BooleanField(default=False)
    name = models.CharField(max_length=80)
    priority = models.PositiveSmallIntegerField()
    field = models.CharField(max_length=16)
    operator = models.CharField(max_length=10)
    literal = models.CharField(max_length=100)
    normalized = models.CharField(max_length=256)
    normalization = models.CharField(max_length=48)
    sign = models.CharField(max_length=8)
    currency = models.ForeignKey("fx.Currency", on_delete=P)
    account = models.ForeignKey("accounts.FinancialAccount", null=True, on_delete=P)
    source_kind = models.CharField(max_length=16, null=True)
    min_amount = models.DecimalField(max_digits=24, decimal_places=8, null=True)
    max_amount = models.DecimalField(max_digits=24, decimal_places=8, null=True)
    category = models.ForeignKey("finance.TransactionCategory", on_delete=P)
    category_kind = models.CharField(max_length=24)
    category_name = models.CharField(max_length=120)
    author = models.ForeignKey(USER, on_delete=P)
    reason = models.CharField(max_length=300)
    command_key_hash = models.CharField(max_length=64)
    command_digest = models.CharField(max_length=64)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["rule", "revision"], name="bank_rule_version"),
            models.UniqueConstraint(fields=["rule", "author", "command_key_hash"], name="bank_rule_command"),
            models.CheckConstraint(condition=Q(priority__range=(1, 1000), revision__gte=1, field__in=("description", "counterparty"), operator__in=("exact", "contains")) & ~Q(normalized="") & ~Q(reason="") & ~Q(name=""), name="bank_rule_predicate"),
            models.CheckConstraint(condition=Q(sign="positive", category_kind="operating_revenue") | Q(sign="negative", category_kind="operating_expense"), name="bank_rule_simple_direction"),
            models.CheckConstraint(condition=Q(source_kind__isnull=True) | Q(source_kind__in=ORIGINS), name="bank_rule_origin"),
            models.CheckConstraint(condition=(Q(min_amount__isnull=True) | Q(min_amount__gte=0)) & (Q(max_amount__isnull=True) | Q(max_amount__gte=0)) & (Q(min_amount__isnull=True) | Q(max_amount__isnull=True) | Q(min_amount__lte=F("max_amount"))), name="bank_rule_amount_range"),
        ]
        indexes = [models.Index(fields=["organization", "currency", "sign", "priority"]),
                   models.Index(fields=["organization", "-created_at", "-id"], name="bank_version_pages")]


class ClassificationSuggestion(Owned):
    transaction = models.ForeignKey("ingestion.Transaction", on_delete=P)
    currency = models.ForeignKey("fx.Currency", on_delete=P)
    account = models.ForeignKey("accounts.FinancialAccount", on_delete=P)
    amount = models.DecimalField(max_digits=24, decimal_places=8)
    transaction_revision = models.PositiveBigIntegerField()
    classification_revision = models.PositiveIntegerField()
    fingerprint = models.CharField(max_length=64)
    state = models.CharField(max_length=10)
    category = models.ForeignKey("finance.TransactionCategory", null=True, on_delete=P)
    category_kind = models.CharField(max_length=24, null=True)
    category_name = models.CharField(max_length=120, null=True)
    # Bounded structured proof of matching version identities, not transaction text.
    matches = models.JSONField(default=list)
    previewed_by = models.ForeignKey(USER, on_delete=P)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["transaction", "fingerprint"], name="bank_suggestion_once"),
            models.UniqueConstraint(fields=["organization", "id"], name="bank_suggestion_scope"),
            models.CheckConstraint(condition=(Q(state="suggested", category__isnull=False, category_kind__in=OPERATING, category_name__isnull=False) | Q(state__in=("ambiguous", "no_match"), category__isnull=True, category_kind__isnull=True, category_name__isnull=True)) & Q(transaction_revision__gte=1, classification_revision__gte=1) & ~Q(amount=0), name="bank_suggestion_shape"),
        ]
        indexes = [models.Index(fields=["organization", "-created_at", "-id"])]


class SuggestionOutcome(Owned):
    suggestion = models.OneToOneField(ClassificationSuggestion, related_name="outcome", on_delete=P)
    decision = models.CharField(max_length=8)
    reason = models.CharField(max_length=300)
    actor = models.ForeignKey(USER, on_delete=P)
    result_classification_revision = models.PositiveIntegerField(null=True)
    command_key_hash = models.CharField(max_length=64)
    command_digest = models.CharField(max_length=64)

    class Meta:
        constraints = [
            models.CheckConstraint(condition=~Q(reason="") & (Q(decision="accept", result_classification_revision__isnull=False, result_classification_revision__gte=2) | Q(decision="reject", result_classification_revision__isnull=True)), name="bank_decision_shape")
        ]


class BankSyncSchedule(Owned):
    connection = models.OneToOneField("integration.IntegrationConnection", related_name="poll_policy", on_delete=P)
    authorized_by = models.ForeignKey(USER, on_delete=P)
    enabled = models.BooleanField(default=False)
    interval_hours = models.PositiveSmallIntegerField(default=6)
    revision = models.PositiveIntegerField(default=1)
    generation = models.PositiveBigIntegerField()
    scope_revision = models.PositiveBigIntegerField()
    authorization_revision = models.PositiveBigIntegerField()
    next_due_at = models.DateTimeField(null=True)
    paused_reason = models.CharField(max_length=48, blank=True)
    last_checked_at = models.DateTimeField(null=True)
    last_result = models.CharField(max_length=10, blank=True)
    reason = models.CharField(max_length=300)
    last_key_hash = models.CharField(max_length=64)
    last_command_digest = models.CharField(max_length=64)

    class Meta:
        constraints = [
            models.CheckConstraint(condition=Q(interval_hours__in=INTERVALS, revision__gte=1, generation__gte=1, scope_revision__gte=1) & (Q(enabled=True, next_due_at__isnull=False, paused_reason="") | Q(enabled=False, next_due_at__isnull=True)), name="bank_schedule_shape")
        ]
        indexes = [models.Index(fields=["next_due_at", "id"], condition=Q(enabled=True), name="bank_poll_due")]
