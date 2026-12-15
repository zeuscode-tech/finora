"""Permanent normalized inbox evidence. No raw external ids, bank cursors or tokens."""

from django.conf import settings
from django.db import models
from django.db.models import Q
from apps.accounts.models import Owned

P = models.PROTECT


class ProviderIdentity(Owned):
    connection = models.ForeignKey("integration.IntegrationConnection", on_delete=P)
    external_account = models.ForeignKey(
        "integration.ExternalAccount", on_delete=P, null=True
    )
    # Immutable namespace also distinguishes as-yet-unknown account identities.
    namespace = models.CharField(max_length=64)
    transaction_key = models.CharField(max_length=64)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=("organization", "connection", "namespace", "transaction_key"),
                name="b07_permanent_identity",
            ),
            models.UniqueConstraint(
                fields=("organization", "connection", "id"), name="b07_identity_scope"
            ),
        ]
        indexes = [
            models.Index(
                fields=("organization", "transaction_key"), name="b07_collision_lookup"
            )
        ]


class ProviderEvent(Owned):
    connection = models.ForeignKey("integration.IntegrationConnection", on_delete=P)
    identity = models.ForeignKey(ProviderIdentity, on_delete=P, related_name="events")
    round = models.ForeignKey("integration.SyncRound", on_delete=P)
    version = models.PositiveIntegerField()
    generation = models.PositiveIntegerField()
    # Observed ordering, not a fabricated provider revision. Only a digest of an actual id.
    provider_revision_digest = models.CharField(max_length=64, blank=True)
    fact_digest = models.CharField(max_length=64)
    change = models.CharField(max_length=12)
    pending = models.BooleanField(null=True)
    related_pending_key = models.CharField(max_length=64, blank=True)
    source_amount = models.CharField(
        max_length=96, blank=True
    )  # original decimal lexeme
    amount = models.DecimalField(max_digits=24, decimal_places=8, null=True)
    currency = models.CharField(max_length=3, blank=True)
    native_minor_units = models.PositiveSmallIntegerField(null=True)
    # PostgreSQL timestamptz pins the instant but not the source's original offset.
    # Keep its exact RFC 3339 suffix: "-00:00" is not a known local offset.
    source_utc_offset = models.CharField(max_length=6, blank=True)
    effective_date = models.DateField(null=True)
    effective_timestamp = models.DateTimeField(null=True)
    description = models.CharField(max_length=500, blank=True)
    issue = models.CharField(max_length=48, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=("identity", "version"), name="b07_event_version"
            ),
            models.UniqueConstraint(
                fields=("identity", "fact_digest"), name="b07_event_replay"
            ),
            models.UniqueConstraint(
                fields=("organization", "connection", "id"), name="b07_event_scope"
            ),
            models.CheckConstraint(
                condition=Q(
                    version__gte=1,
                    generation__gte=1,
                    change__in=("added", "modified", "removed"),
                ),
                name="b07_event_shape",
            ),
        ]
        indexes = [
            models.Index(
                fields=("organization", "connection", "-created_at", "-id"),
                name="b07_inbox_page",
            ),
            models.Index(fields=("identity", "-version"), name="b07_latest_fact"),
            models.Index(
                fields=("connection", "amount", "currency", "effective_date"),
                condition=Q(pending=True),
                name="b07_pending_similar",
            ),
            models.Index(
                fields=("connection", "related_pending_key"),
                condition=~Q(related_pending_key=""),
                name="b07_pending_link",
            ),
        ]


class ReviewDecision(Owned):
    connection = models.ForeignKey("integration.IntegrationConnection", on_delete=P)
    event = models.ForeignKey(ProviderEvent, on_delete=P, related_name="decisions")
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=P)
    # Outcome and its exact mapped financial scope are frozen even after disconnect.
    account = models.ForeignKey("accounts.FinancialAccount", on_delete=P, null=True)
    movement = models.ForeignKey("ingestion.Transaction", on_delete=P, null=True)
    action = models.CharField(max_length=20)
    reason = models.CharField(max_length=300)
    generation = models.PositiveIntegerField()
    mapping_revision = models.PositiveIntegerField()
    request_key = models.CharField(max_length=64)
    payload_digest = models.CharField(max_length=64)
    reviewed_digest = models.CharField(max_length=64)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=("organization", "actor", "request_key"),
                name="b07_review_idempotency",
            ),
            models.UniqueConstraint(fields=("event", "action"), name="b07_decide_once"),
            models.UniqueConstraint(
                fields=("event",),
                condition=Q(
                    action__in=(
                        "approve",
                        "distinct",
                        "duplicate",
                        "exclude",
                        "accept_metadata",
                    )
                ),
                name="b07_final_decision_once",
            ),
            models.CheckConstraint(
                condition=(
                    Q(action="exclude", movement__isnull=True)
                    | Q(
                        action__in=(
                            "approve",
                            "distinct",
                            "duplicate",
                            "compensate",
                            "accept_metadata",
                        ),
                        movement__isnull=False,
                        account__isnull=False,
                    )
                ),
                name="b07_decision_shape",
            ),
        ]
        indexes = [
            models.Index(
                fields=("organization", "event", "-created_at", "-id"),
                name="b07_review_history",
            )
        ]
