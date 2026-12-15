"""Private, short-lived report copies. No FK from a financial fact to a report."""

import json
from uuid import uuid4

from django.conf import settings
from django.contrib.postgres.fields import ArrayField
from django.contrib.postgres.indexes import GinIndex
from django.db import models
from django.db.models import F, Q

FORMATS = ("csv", "pdf")
REPORTS = ("cash-flow", "operating-result", "obligations")
SNAPSHOTS = (*REPORTS, "dashboard")


class ReportSnapshot(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    organization = models.ForeignKey("organizations.Organization", on_delete=models.PROTECT)
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    membership = models.ForeignKey("organizations.OrganizationMembership", on_delete=models.PROTECT)
    report_type = models.CharField(max_length=24)
    query_text = models.TextField()
    query_digest = models.CharField(max_length=64)
    fingerprint = models.CharField(max_length=64)
    evidence_digest = models.CharField(max_length=64)
    data_revision = models.PositiveBigIntegerField()
    status = models.CharField(max_length=15)
    # Financial payload may be nulled ONLY after its deadline. Other fields are immutable.
    projection_ciphertext = models.BinaryField(null=True)
    evidence_count = models.PositiveIntegerField()
    evidence_bytes = models.PositiveBigIntegerField()
    captured_at = models.DateTimeField()
    expires_at = models.DateTimeField()
    purged_at = models.DateTimeField(null=True)

    @property
    def query(self):
        return json.loads(self.query_text)

    class Meta:
        indexes = [
            models.Index(fields=["organization", "actor", "expires_at"]),
            models.Index(
                fields=["expires_at"], condition=Q(purged_at__isnull=True), name="s06_due_snap"
            ),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=["id", "organization", "actor", "report_type"], name="s06_snap_owner_type"
            ),
            models.UniqueConstraint(fields=["id", "organization"], name="s06_snap_tenant"),
            models.CheckConstraint(condition=Q(report_type__in=SNAPSHOTS), name="s06_snap_report"),
            models.CheckConstraint(
                condition=Q(status__in=["complete", "incomplete", "unreconciled"]),
                name="s06_snap_status",
            ),
            models.CheckConstraint(
                condition=Q(expires_at__gt=F("captured_at")), name="s06_snap_deadline"
            ),
            models.CheckConstraint(condition=Q(evidence_count__lte=100000), name="s06_snap_limit"),
            models.CheckConstraint(
                condition=Q(
                    fingerprint__regex=r"^[0-9a-f]{64}$", evidence_digest__regex=r"^[0-9a-f]{64}$"
                ),
                name="s06_snap_digests",
            ),
            models.CheckConstraint(
                condition=(
                    Q(projection_ciphertext__isnull=False, purged_at__isnull=True)
                    | Q(
                        projection_ciphertext__isnull=True,
                        purged_at__gte=F("expires_at"),
                        purged_at__isnull=False,
                    )
                ),
                name="s06_snap_purge",
            ),
        ]


class ReportEvidence(models.Model):
    """One indexed immutable source anchor per emitted event, not one per posting only."""

    organization = models.ForeignKey("organizations.Organization", on_delete=models.PROTECT)
    snapshot = models.ForeignKey(ReportSnapshot, on_delete=models.PROTECT)
    transaction_id = models.UUIDField(null=True)
    source_id = models.UUIDField(null=True)
    valuation_id = models.UUIDField(null=True)
    obligation_id = models.UUIDField(null=True)
    position = models.PositiveIntegerField()
    selectors = ArrayField(models.CharField(max_length=110))
    component_selectors = models.JSONField(default=list)
    ciphertext = models.BinaryField()

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["snapshot", "position"], name="s06_evidence_position"),
            models.CheckConstraint(
                condition=Q(position__gte=1, position__lte=100000), name="s06_evidence_limit"
            ),
        ]
        indexes = [
            GinIndex(fields=["selectors"]),
            GinIndex(
                fields=["component_selectors"], opclasses=["jsonb_path_ops"], name="s06_component_lookup"
            ),
        ]


class ReportExportJob(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    organization = models.ForeignKey("organizations.Organization", on_delete=models.PROTECT)
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    snapshot = models.ForeignKey(ReportSnapshot, on_delete=models.PROTECT)
    report_type = models.CharField(max_length=24)
    format = models.CharField(max_length=3)
    request_key = models.UUIDField()
    request_digest = models.CharField(max_length=64)
    acknowledged = models.BooleanField()
    created_at = models.DateTimeField()
    expires_at = models.DateTimeField()
    status = models.CharField(max_length=12, default="queued")
    attempt = models.PositiveSmallIntegerField(default=0)
    lease = models.UUIDField(null=True)
    lease_until = models.DateTimeField(null=True)
    not_before = models.DateTimeField()
    render_time = models.DateTimeField(null=True)
    ready_at = models.DateTimeField(null=True)
    error_code = models.CharField(max_length=40, blank=True)
    ready_artifact = models.UUIDField(null=True)
    size_bytes = models.PositiveBigIntegerField(null=True)
    sha256 = models.CharField(max_length=64, blank=True)

    class Meta:
        indexes = [
            models.Index(fields=["organization", "actor", "-created_at", "-id"]),
            models.Index(fields=["status", "not_before"]),
            models.Index(fields=["status", "expires_at"]),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=["organization", "actor", "request_key"], name="s06_permanent_request"
            ),
            models.UniqueConstraint(fields=["id", "organization"], name="s06_job_tenant"),
            models.CheckConstraint(
                condition=Q(report_type__in=REPORTS, format__in=FORMATS), name="s06_job_type"
            ),
            models.CheckConstraint(
                condition=Q(status__in=["queued", "processing", "ready", "failed", "expired"]),
                name="s06_job_status",
            ),
            models.CheckConstraint(condition=Q(attempt__lte=3), name="s06_attempt_limit"),
            models.CheckConstraint(
                condition=(
                    Q(
                        status="processing",
                        lease__isnull=False,
                        lease_until__isnull=False,
                        render_time__isnull=False,
                    )
                    | (~Q(status="processing") & Q(lease__isnull=True, lease_until__isnull=True))
                ),
                name="s06_fenced_lease",
            ),
            models.CheckConstraint(
                condition=~Q(status="ready")
                | Q(
                    ready_at__isnull=False,
                    ready_artifact__isnull=False,
                    size_bytes__gt=0,
                    size_bytes__isnull=False,
                    sha256__regex=r"^[0-9a-f]{64}$",
                ),
                name="s06_ready_artifact",
            ),
        ]


class ReportArtifact(models.Model):
    """Immutable ownership of one opaque upload attempt, reserved before object I/O."""

    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    organization = models.ForeignKey("organizations.Organization", on_delete=models.PROTECT)
    job = models.ForeignKey(ReportExportJob, on_delete=models.PROTECT)
    lease = models.UUIDField()
    created_at = models.DateTimeField()
    retire_after = models.DateTimeField()
    purged_at = models.DateTimeField(null=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["job", "lease"], name="s06_unique_reservation"),
            models.UniqueConstraint(fields=["id", "job", "organization"], name="s06_artifact_for_job"),
        ]
        indexes = [
            models.Index(
                fields=["retire_after"], condition=Q(purged_at__isnull=True), name="s06_due_object"
            )
        ]
