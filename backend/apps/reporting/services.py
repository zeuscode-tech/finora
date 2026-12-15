"""Atomic capture and durable export requests. No financial revision changes here."""

import hashlib
from datetime import timedelta
from uuid import UUID, uuid4

from cryptography.exceptions import InvalidTag
from django.core import signing
from django.db import DatabaseError, connection, transaction
from django.db.models import F, Func, IntegerField, Q, Sum
from django.utils import timezone
from rest_framework.exceptions import (
    APIException,
    NotFound,
    PermissionDenied,
    Throttled,
    ValidationError,
)

from apps.accounts.services import Conflict, Stale, log
from apps.audit.models import AuditLog
from apps.ingestion import storage
from apps.organizations.services import locked_org, membership

from . import evidence as ev
from .models import FORMATS, REPORTS, SNAPSHOTS
from .models import ReportExportJob as Job
from .models import ReportSnapshot as Snapshot

REVIEW = {"type", "query", "report_token", "expected_data_revision", "expected_fingerprint"}
EXPORT = {"type", "expected_data_revision", "expected_fingerprint", "format", "acknowledge_incomplete"}
TTL = timedelta(hours=24)


class Expired(APIException):
    status_code = 410
    default_code = "report_expired"
    default_detail = "This temporary report has expired. Review and capture a new report."


class Unavailable(APIException):
    status_code = 503
    default_code = "report_unavailable"
    default_detail = "The private report is temporarily unavailable."


def member(user, org):
    result = membership(user, org)
    if not user._meta.model.objects.filter(
        pk=user.pk, is_active=True, verified_at__isnull=False
    ).exists():
        raise PermissionDenied("An active verified identity is required.")
    return result


def validate_ownership(snap, user):
    m = member(user, snap.organization_id)
    if (
        snap.actor_id != user.pk
        or snap.membership_id != m.pk
        or AuditLog.objects.filter(
            organization_id=snap.organization_id,
            subject_id=m.pk,
            subject_type="membership",
            action="membership.revoked",
            occurred_at__gte=snap.captured_at,
        ).exists()
    ):
        raise NotFound("Private report not found.")
    return m


def owned_snapshot(user, org_id, pk, *, payload=True):
    member(user, org_id)
    q = Snapshot.objects.filter(organization_id=org_id, actor=user, pk=pk)
    snap = (q if payload else q.defer("projection_ciphertext")).first()
    if not snap:
        raise NotFound("Private report not found.")
    validate_ownership(snap, user)
    if snap.expires_at <= timezone.now() or snap.purged_at:
        raise Expired()
    return snap


def review_fields(body):
    if (
        not isinstance(body, dict)
        or set(body) != REVIEW
        or body["type"] not in SNAPSHOTS
        or not isinstance(body["query"], dict)
    ):
        raise ValidationError("Supply the complete reviewed report scope.")
    query_text = ev.canonical(body["query"])
    if len(query_text) > 8192:
        raise ValidationError("Reviewed report scope is too large.")
    return query_text


def _quota(user, org, *, evidence_bytes=0):
    active = Snapshot.objects.filter(organization=org, expires_at__gt=timezone.now())
    if (
        active.count() >= 96
        or active.filter(actor=user).count() >= 16
        or (
            active.aggregate(
                n=Sum(
                    F("evidence_bytes")
                    + F("evidence_count") * 92
                    + Func("projection_ciphertext", function="octet_length", output_field=IntegerField())
                )
            )["n"]
            or 0
        )
        + evidence_bytes
        > 512 * 1024**2
    ):
        raise Throttled(detail="Active temporary report limit reached.")


def _jobs_quota(user, org):
    jobs = Job.objects.filter(
        organization=org, status__in=("queued", "processing"), expires_at__gt=timezone.now()
    )
    if jobs.count() >= 16 or jobs.filter(actor=user).count() >= 3:
        raise Throttled(detail="Too many active report exports.")


def _reserve(org_id):
    # Non-blocking report-only admission. Never serialize a financial writer on the scan.
    token = int.from_bytes(
        hashlib.sha256(("report-capture-v1:" + str(org_id)).encode()).digest()[:8], "big", signed=True
    )
    with connection.cursor() as cur:
        cur.execute("SELECT pg_try_advisory_xact_lock(%s)", [token])
        if not cur.fetchone()[0]:
            raise Throttled(wait=2, detail="Another export or capture is starting. Retry shortly.")


def lock_identity(user):
    # A disable/verification change can be independent of membership changes.
    # Acquire this short lock AFTER the tenant lock and before payload publication.
    if (
        not user._meta.model.objects.select_for_update()
        .filter(pk=user.pk, is_active=True, verified_at__isnull=False)
        .exists()
    ):
        raise PermissionDenied("An active verified identity is required.")


def _publication_anchor(org_id, nested, user):
    org = locked_org(org_id)
    lock_identity(user)
    if not nested:
        # RR may have started BEFORE another valid audit-only transaction (e.g.
        # authenticated download) that locked, but did not UPDATE, this org row.
        # The critical section is now held. Compare the RR-visible chain head to
        # the latest committed head from a short independent read-only connection.
        # Retry instead of forking its append-only provenance. No report rows or
        # plaintext, no financial locks/updates, on this second connection.
        head = (
            AuditLog.objects.filter(organization_id=org_id)
            .order_by("-occurred_at", "-id")
            .values_list("id", flat=True)
            .first()
        )
        reader = connection.copy()
        try:
            with reader.cursor() as cursor:
                cursor.execute(
                    "SELECT id FROM audit_auditlog WHERE organization_id=%s ORDER BY occurred_at DESC,id DESC LIMIT 1",
                    [org_id],
                )
                current = cursor.fetchone()
        finally:
            reader.close()
        if head != (current[0] if current else None):
            raise Stale("Workspace history changed during capture. Retry the reviewed request.")
    return org


def _captured(user, org, body, request_id, query_text, *, nested):
    from apps.finance import reporting

    from .report_token import review

    actor = member(user, org.pk)
    expected = body["expected_data_revision"]
    anchor = review(
        user,
        org.pk,
        body["type"],
        body["query"],
        body["report_token"],
        expected,
        body["expected_fingerprint"],
    )
    if expected != org.data_revision:
        raise Stale("Financial data changed. Refresh and review the report.")
    _quota(user, org)
    pk = uuid4()
    sink = ev.Writer(org.pk, user.pk, pk)
    started = timezone.now()
    if nested:
        projection = reporting.project(
            user, org.pk, body["type"], body["query"], emit=sink, anchor=anchor
        )
    else:
        projection = reporting.project_in_scope(
            org, body["type"], body["query"], emit=sink, anchor=anchor
        )
    if (
        projection["fingerprint"] != body["expected_fingerprint"]
        or projection["scope"]["data_revision"] != expected
        or sink.count != projection["evidence_count"]
    ):
        raise Stale("Report facts or scope changed. Refresh and review before capture.")
    blob = ev.canonical(projection)
    if len(blob) > ev.PROJECTION_BYTES:
        raise ValidationError("Report projection exceeds the capture limit.")
    sealed = storage.seal(blob, ev.context(org.pk, user.pk, pk, 0))
    sink.flush()
    _quota(user, org, evidence_bytes=sink.size + sink.count * 92 + len(sealed))
    snap = Snapshot.objects.create(
        id=pk,
        organization=org,
        actor=user,
        membership=actor,
        report_type=body["type"],
        query_text=query_text.decode(),
        query_digest=hashlib.sha256(query_text).hexdigest(),
        fingerprint=projection["fingerprint"],
        data_revision=expected,
        status=projection["status"],
        evidence_count=sink.count,
        evidence_bytes=sink.size,
        evidence_digest=sink.hash.hexdigest(),
        projection_ciphertext=sealed,
        captured_at=started,
        expires_at=started + TTL,
    )
    # Seal the full namespace before taking the short financial lock for audit/publication.
    # Concurrent organization updates after our RR snapshot cause SQLSTATE 40001.
    final_org = _publication_anchor(org.pk, nested, user)
    if (org.data_revision, org.updated_at, org.authorization_revision) != (
        final_org.data_revision,
        final_org.updated_at,
        final_org.authorization_revision,
    ):
        raise Stale("Workspace changed during capture. Refresh the report.")
    validate_ownership(snap, user)
    log(
        final_org,
        user,
        request_id,
        "report.captured",
        snap,
        after={"fingerprint": snap.fingerprint, "count": sink.count},
    )
    return snap


def _transaction(user, org_id, fn):
    nested = connection.in_atomic_block
    try:
        with transaction.atomic():
            if not nested:
                with connection.cursor() as cur:
                    cur.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
            m = member(user, org_id)
            _reserve(org_id)
            # Legacy nested callers may already have read in READ COMMITTED.
            # Acquire the existing organization anchor before reading any money there.
            org = locked_org(org_id) if nested else m.organization
            return fn(org, nested)
    except DatabaseError as exc:
        if getattr(exc.__cause__, "sqlstate", None) in {"40001", "40P01"}:
            raise Stale("Concurrent workspace change. Refresh and review the report.") from None
        raise


def capture(user, org_id, body, request_id):
    query_text = review_fields(body)
    return _transaction(
        user,
        org_id,
        lambda org, nested: _captured(user, org, body, request_id, query_text, nested=nested),
    )


def _uuid(value):
    try:
        return UUID(str(value))
    except (ValueError, TypeError):
        raise ValidationError("Supply a valid UUID.") from None


def _job_input(body):
    if not isinstance(body, dict):
        raise ValidationError("Invalid report export request.")
    historical = "snapshot_id" in body
    fields = EXPORT | ({"snapshot_id"} if historical else {"query", "report_token"})
    if (
        set(body) != fields
        or body["type"] not in REPORTS
        or body["format"] not in FORMATS
        or type(body["acknowledge_incomplete"]) is not bool
        or type(body["expected_data_revision"]) is not int
        or not isinstance(body["expected_fingerprint"], str)
        or len(body["expected_fingerprint"]) != 64
        or len(ev.canonical(body)) > 12000
    ):
        raise ValidationError("Invalid reviewed export request.")
    return historical


def enqueue(user, org_id, body, key, request_id):
    historical = _job_input(body)
    request_key = _uuid(key)
    payload_digest = ev.digest(body)

    def perform(org, nested):
        old = (
            Job.objects.select_related("snapshot")
            .defer("snapshot__projection_ciphertext")
            .filter(organization=org, actor=user, request_key=request_key)
            .first()
        )
        if old:
            validate_ownership(old.snapshot, user)
            if old.request_digest != payload_digest:
                raise Conflict("Use a new request identity for a different export.")
            return old
        _jobs_quota(user, org)
        if historical:
            snap = owned_snapshot(user, org.pk, _uuid(body["snapshot_id"]), payload=False)
            if (snap.fingerprint, snap.data_revision, snap.report_type) != (
                body["expected_fingerprint"],
                body["expected_data_revision"],
                body["type"],
            ):
                raise Stale("Captured report identity does not match.")
        else:
            data = {k: body[k] for k in REVIEW}
            snap = _captured(user, org, data, request_id, review_fields(data), nested=nested)
        if snap.status != "complete" and not body["acknowledge_incomplete"]:
            raise Conflict("Review the incomplete report and explicitly acknowledge its limitations.")
        final_org = _publication_anchor(org.pk, nested, user) if historical else org
        validate_ownership(snap, user)
        now = timezone.now()
        if snap.expires_at <= now:
            raise Expired()
        job = Job.objects.create(
            organization=org,
            actor=user,
            snapshot=snap,
            report_type=snap.report_type,
            format=body["format"],
            request_key=request_key,
            request_digest=payload_digest,
            acknowledged=body["acknowledge_incomplete"],
            created_at=now,
            not_before=now,
            expires_at=min(snap.expires_at, now + TTL),
        )
        log(
            final_org,
            user,
            request_id,
            "report.export_requested",
            job,
            after={"fingerprint": snap.fingerprint, "format": job.format},
        )
        from .tasks import dispatch

        transaction.on_commit(lambda: dispatch(str(org.pk), str(job.pk)))
        return job

    return _transaction(user, org_id, perform)


def effective(job):
    return "expired" if job.expires_at <= timezone.now() else job.status


def job_dto(job):
    snap = job.snapshot
    status = effective(job)
    return {
        "id": str(job.pk),
        "snapshot_id": str(snap.pk),
        "type": job.report_type,
        "format": job.format,
        "status": status,
        "attempt": job.attempt,
        "expected_data_revision": snap.data_revision,
        "fingerprint": snap.fingerprint,
        "complete": snap.status == "complete",
        "query": snap.query,
        "created_at": job.created_at.isoformat(),
        "expires_at": job.expires_at.isoformat(),
        "ready_at": job.ready_at.isoformat() if job.ready_at else None,
        "error_code": job.error_code or None,
        "size_bytes": job.size_bytes,
        "sha256": job.sha256 or None,
        "download_path": f"/api/v1/organizations/{job.organization_id}/reports/exports/{job.pk}/download"
        if status == "ready"
        else None,
    }


def snap_dto(user, snap):
    validate_ownership(snap, user)
    if snap.expires_at <= timezone.now() or snap.purged_at:
        raise Expired()
    try:
        p = ev.read_projection(snap)
    except (InvalidTag, ValueError, KeyError, TypeError):
        raise Unavailable() from None
    m = validate_ownership(snap, user)
    if snap.expires_at <= timezone.now():
        raise Expired()
    return {
        "id": str(snap.pk),
        "type": snap.report_type,
        "query": snap.query,
        "fingerprint": snap.fingerprint,
        "data_revision": snap.data_revision,
        "status": snap.status,
        "evidence_count": snap.evidence_count,
        "captured_at": snap.captured_at.isoformat(),
        "expires_at": snap.expires_at.isoformat(),
        "projection": p,
        "current_revision_changed": m.organization.data_revision != snap.data_revision
        or m.organization.updated_at > snap.captured_at,
    }


def owned_job(user, org_id, pk):
    member(user, org_id)
    j = (
        Job.objects.select_related("snapshot")
        .defer("snapshot__projection_ciphertext")
        .filter(organization_id=org_id, actor=user, pk=pk)
        .first()
    )
    if not j:
        raise NotFound("Private report export not found.")
    validate_ownership(j.snapshot, user)
    return j


def history(user, org_id, params):
    m = member(user, org_id)
    p = ev.parameter_dict(params, {"cursor", "limit"})
    try:
        limit = int(p.get("limit", "20"))
        if not 1 <= limit <= 50:
            raise ValueError
    except (TypeError, ValueError):
        raise ValidationError("Use 1–50 export jobs per page.") from None
    bind = [str(org_id), str(user.pk), limit]
    q = (
        Job.objects.select_related("snapshot")
        .defer("snapshot__projection_ciphertext")
        .filter(organization_id=org_id, actor=user)
    )
    if m:
        last_revoke = (
            AuditLog.objects.filter(
                organization_id=org_id,
                subject_id=m.pk,
                subject_type="membership",
                action="membership.revoked",
            )
            .order_by("-occurred_at")
            .values_list("occurred_at", flat=True)
            .first()
        )
        if last_revoke:
            q = q.filter(snapshot__captured_at__gt=last_revoke)
    if "cursor" in p:
        try:
            if len(p["cursor"]) > 2048:
                raise ValueError
            d = signing.loads(p["cursor"], salt="finora.export.history.v1", max_age=86400)
            if d["bind"] != bind:
                raise ValueError
            q = q.filter(Q(created_at__lt=d["time"]) | Q(created_at=d["time"], pk__lt=d["pk"]))
        except (ValueError, KeyError, TypeError, signing.BadSignature):
            raise ValidationError("Invalid export history cursor.") from None
    rows = list(q.order_by("-created_at", "-id")[: limit + 1])
    items = rows[:limit]
    latest = member(user, org_id)
    if (
        m.pk != latest.pk
        or m.organization.authorization_revision != latest.organization.authorization_revision
    ):
        raise Conflict("Workspace access changed. Refresh the export history.")
    return {
        "items": [job_dto(j) for j in items],
        "next_cursor": signing.dumps(
            {"bind": bind, "time": items[-1].created_at.isoformat(), "pk": str(items[-1].pk)},
            salt="finora.export.history.v1",
        )
        if len(rows) > limit
        else None,
    }
