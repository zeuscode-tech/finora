from django.conf import settings
from django.db import models
from django.db.models import Q
from apps.accounts.models import Owned

P = models.PROTECT
STATES = (
    "uploaded",
    "previewed",
    "confirmed",
    "processing",
    "completed",
    "completed_with_errors",
    "failed",
    "rolled_back",
)
RESULTS = ("ready", "duplicate", "invalid", "conflict", "possible", "ignored")


def unique(fields, name):
    return models.UniqueConstraint(fields=fields, name=name)


class ImportMapping(Owned):
    name = models.CharField(max_length=80)
    format = models.CharField(max_length=4)
    version = models.PositiveIntegerField()
    config = models.JSONField()
    archived_at = models.DateTimeField(null=True)

    class Meta:
        constraints = [
            unique(["organization", "id"], "imp_map_scope"),
            unique(["organization", "name", "format", "version"], "imp_map_version"),
        ]


class ImportBatch(Owned):
    account = models.ForeignKey("accounts.FinancialAccount", on_delete=P)
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=P, related_name="+")
    filename = models.CharField(max_length=128)
    object_key = models.CharField(max_length=160, unique=True)
    sha256 = models.CharField(max_length=64)
    byte_length = models.PositiveIntegerField()
    format = models.CharField(max_length=4)
    status = models.CharField(max_length=24, default="uploaded")
    revision = models.PositiveBigIntegerField(default=1)
    preview_revision = models.PositiveIntegerField(default=0)
    summary = models.JSONField(default=dict)
    structure = models.JSONField(default=dict)
    confirmed_digest = models.CharField(max_length=64, blank=True)
    confirmed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=P, null=True, related_name="+"
    )
    confirmed_at = models.DateTimeField(null=True)
    error = models.CharField(max_length=64, blank=True)
    original_expires = models.DateTimeField(db_index=True)
    raw_expires = models.DateTimeField(db_index=True)
    purged_at = models.DateTimeField(null=True)

    class Meta:
        constraints = [
            unique(["organization", "account", "id"], "imp_batch_scope"),
            unique(["organization", "account", "sha256"], "imp_file_key"),
            models.CheckConstraint(
                condition=Q(
                    status__in=STATES,
                    byte_length__gt=0,
                    byte_length__lte=10485760,
                    format__in=("csv", "xlsx"),
                    revision__gte=1,
                ),
                name="imp_batch_shape",
            ),
        ]
        indexes = [
            models.Index(fields=["organization", "account", "status", "created_at"])
        ]


class ImportPreview(Owned):
    account = models.ForeignKey("accounts.FinancialAccount", on_delete=P)
    batch = models.ForeignKey(ImportBatch, on_delete=P, related_name="previews")
    mapping = models.ForeignKey(ImportMapping, on_delete=P)
    version = models.PositiveIntegerField()
    digest = models.CharField(max_length=64)
    account_revision = models.PositiveBigIntegerField()
    org_revision = models.PositiveBigIntegerField()
    summary = models.JSONField()

    class Meta:
        constraints = [
            unique(["organization", "account", "batch", "id"], "imp_preview_scope"),
            unique(["batch", "version"], "imp_preview_number"),
        ]


class ImportRecord(Owned):
    account = models.ForeignKey("accounts.FinancialAccount", on_delete=P)
    batch = models.ForeignKey(ImportBatch, on_delete=P)
    preview = models.ForeignKey(ImportPreview, on_delete=P, related_name="records")
    coordinate = models.PositiveIntegerField()
    sheet = models.CharField(max_length=31, blank=True)
    row_hash = models.CharField(max_length=64)
    event_id = models.UUIDField(null=True)
    fact_hash = models.CharField(max_length=64, blank=True)
    decision = models.CharField(max_length=16)
    reason_code = models.CharField(max_length=64, blank=True)
    decision_digest = models.CharField(max_length=64, blank=True)
    evidence = models.JSONField(default=dict)  # normalized, not arbitrary raw cells

    class Meta:
        constraints = [
            unique(["organization", "account", "id"], "imp_row_scope"),
            unique(["preview", "coordinate"], "imp_row_coordinate"),
            models.CheckConstraint(
                condition=Q(decision__in=RESULTS, coordinate__gte=1),
                name="imp_row_shape",
            ),
        ]
        indexes = [
            models.Index(fields=["organization", "account", "fact_hash"]),
            models.Index(fields=["preview", "decision", "coordinate"]),
        ]


class ImportRaw(Owned):
    record = models.OneToOneField(ImportRecord, on_delete=P)
    ciphertext = models.BinaryField(null=True)
    purged_at = models.DateTimeField(null=True)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=Q(ciphertext__isnull=False, purged_at__isnull=True)
                | Q(ciphertext__isnull=True, purged_at__isnull=False),
                name="imp_raw_lifecycle",
            )
        ]


class ImportOutcome(Owned):
    account = models.ForeignKey("accounts.FinancialAccount", on_delete=P)
    record = models.OneToOneField(ImportRecord, on_delete=P, related_name="outcome")
    result = models.CharField(max_length=12)
    movement = models.ForeignKey("ingestion.Transaction", on_delete=P, null=True)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=Q(result__in=("posted", "skipped"), movement__isnull=False)
                | Q(result__in=("ignored", "invalid"), movement__isnull=True),
                name="imp_outcome_shape",
            )
        ]


class ImportJob(Owned):
    batch = models.ForeignKey(ImportBatch, on_delete=P, related_name="jobs")
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=P)
    verb = models.CharField(max_length=12)
    phase = models.CharField(max_length=8, default="queued")
    params = models.JSONField(default=dict)
    attempt = models.PositiveSmallIntegerField(default=0)
    lease_token = models.UUIDField(null=True)
    lease_until = models.DateTimeField(null=True)
    error = models.CharField(max_length=64, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["batch"],
                condition=Q(phase__in=("queued", "running")),
                name="imp_one_job",
            ),
            models.CheckConstraint(
                condition=Q(
                    verb__in=("inspect", "preview", "post", "rollback"),
                    phase__in=("queued", "running", "done", "failed"),
                ),
                name="imp_job_shape",
            ),
        ]
        indexes = [models.Index(fields=["phase", "lease_until", "created_at"])]
