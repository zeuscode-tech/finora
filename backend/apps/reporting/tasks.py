"""Fenced outbox for REPORT COPIES, not a retry of an underlying financial action."""

import hashlib
from datetime import timedelta
from uuid import uuid4

from celery import shared_task
from cryptography.exceptions import InvalidTag
from django.db import transaction
from django.db.models import Q
from django.utils import timezone
from rest_framework.exceptions import NotFound, PermissionDenied

from apps.accounts.services import log
from apps.organizations.services import locked_org

from . import objects, render
from . import services as svc
from .models import ReportArtifact as Artifact
from .models import ReportEvidence as Evidence
from .models import ReportExportJob as Job
from .models import ReportSnapshot as Snapshot

LEASE = timedelta(minutes=5)
MAX_ATTEMPTS = 3
RETRIES = {1: 2, 2: 4}


def dispatch(org, job):
    try:
        execute.apply_async(args=[org, job], retry=False, ignore_result=True)
    except Exception:
        pass  # A committed outbox row, not a broker acknowledgement, is authoritative.


@shared_task(ignore_result=True)
def recover(limit=50):
    now = timezone.now()
    due = Job.objects.filter(expires_at__gt=now).filter(
        Q(status="queued", not_before__lte=now) | Q(status="processing", lease_until__lte=now)
    )
    for org, pk in due.order_by("not_before", "pk").values_list("organization_id", "pk")[
        : max(1, min(int(limit), 200))
    ]:
        dispatch(str(org), str(pk))


def _job(org, pk):
    return (
        Job.objects.select_for_update(of=("self",))
        .select_related("actor", "snapshot")
        .defer("snapshot__projection_ciphertext")
        .filter(pk=pk, organization=org)
        .first()
    )


def _set(j, **kw):
    for key, value in kw.items():
        setattr(j, key, value)
    j.save(update_fields=list(kw))


def _expire(org, j, now):
    if j.status == "expired":
        return
    _set(j, status="expired", lease=None, lease_until=None, error_code="expired")
    log(org, None, uuid4(), "report.export_expired", j, after={"expired": True})


def _fail(org, j, reason):
    _set(j, status="failed", lease=None, lease_until=None, error_code=reason)
    log(org, None, uuid4(), "report.export_failed", j, after={"code": reason})


@transaction.atomic
def claim(org_id, job_id):
    org = locked_org(org_id)
    j = _job(org, job_id)
    now = timezone.now()
    if not j:
        return None
    if j.expires_at <= now:
        _expire(org, j, now)
        return None
    if not (
        j.status == "queued" and j.not_before <= now or j.status == "processing" and j.lease_until <= now
    ):
        return None
    try:
        svc.lock_identity(j.actor)
        svc.validate_ownership(j.snapshot, j.actor)
    except (NotFound, PermissionDenied):
        _fail(org, j, "access_revoked")
        return None
    if j.attempt >= MAX_ATTEMPTS:
        _fail(org, j, "worker_interrupted")
        return None
    fence = uuid4()
    _set(
        j,
        status="processing",
        attempt=j.attempt + 1,
        lease=fence,
        lease_until=min(j.expires_at, now + LEASE),
        render_time=j.render_time or now,
        error_code="",
    )
    a = Artifact.objects.create(
        organization=org, job=j, lease=fence, created_at=now, retire_after=j.expires_at
    )
    return j, a


@transaction.atomic
def finish(org_id, job_id, reservation, *, size=None, sha=None, reason=None, retry=False):
    org = locked_org(org_id)
    j = _job(org, job_id)
    now = timezone.now()
    if not j or j.status != "processing" or j.lease != reservation.lease or j.lease_until <= now:
        return False
    if j.expires_at <= now:
        _expire(org, j, now)
        return False
    try:
        svc.lock_identity(j.actor)
        svc.validate_ownership(j.snapshot, j.actor)
    except (NotFound, PermissionDenied):
        _fail(org, j, "access_revoked")
        return False
    if reason:
        if retry and j.attempt < MAX_ATTEMPTS:
            _set(
                j,
                status="queued",
                error_code=reason,
                not_before=now + timedelta(seconds=RETRIES[j.attempt]),
                lease=None,
                lease_until=None,
            )
            log(org, None, uuid4(), "report.export_retry_scheduled", j, after={"attempt": j.attempt})
        else:
            _fail(org, j, reason)
        return False
    _set(
        j,
        status="ready",
        lease=None,
        lease_until=None,
        ready_artifact=reservation.pk,
        ready_at=now,
        size_bytes=size,
        sha256=sha,
        error_code="",
    )
    log(org, None, uuid4(), "report.export_ready", j, after={"sha256": sha, "size": size})
    return True


@shared_task(ignore_result=True)
def execute(org_id, job_id):
    claimed = claim(org_id, job_id)
    if claimed is None:
        return
    j, a = claimed
    locator = objects.key(org_id, job_id, a.pk)
    try:
        # No database/tenant lock during decryption, rendering, object writes or verification.
        snap = svc.owned_snapshot(j.actor, org_id, j.snapshot_id)
        data = render.render(snap, j.format, j.render_time)
        size = len(data)
        sha = hashlib.sha256(data).hexdigest()
        if j.format == "pdf" and not (data.startswith(b"%PDF-") and data.rstrip().endswith(b"%%EOF")):
            raise ValueError("Invalid PDF")
        if j.format == "csv" and not data.startswith((",".join(render.COLUMNS) + "\r\n").encode()):
            raise ValueError("Invalid CSV")
        objects.put(locator, data)
        del data
        verified = objects.get(
            locator, size, sha
        )  # authenticate the stored object, including exact bytes
        del verified
    except (NotFound, PermissionDenied, svc.Expired):
        finish(org_id, job_id, a, reason="access_revoked")
    except render.RenderLimit:
        finish(org_id, job_id, a, reason="output_limit")
    except render.UnsupportedText:
        finish(org_id, job_id, a, reason="unsupported_text")
    except (InvalidTag, ValueError, KeyError, TypeError):
        finish(org_id, job_id, a, reason="integrity_error")
    except Exception:
        # Do not emit storage endpoints, payloads, stack arguments or object keys.
        finish(org_id, job_id, a, reason="storage_unavailable", retry=True)
    else:
        finish(org_id, job_id, a, size=size, sha=sha)


@transaction.atomic
def purge_job(org_id, job_id):
    org = locked_org(org_id)
    j = _job(org, job_id)
    now = timezone.now()
    if j and j.expires_at <= now:
        _expire(org, j, now)


def _purge_object(a):
    # An idempotent deletion can be reattempted after an outage. No external I/O under lock.
    if a.retire_after > timezone.now():
        return False
    locator = objects.key(a.organization_id, a.job_id, a.pk)
    try:
        objects.delete(locator)
    except Exception:
        return False
    with transaction.atomic():
        org = locked_org(a.organization_id)
        n = Artifact.objects.filter(
            pk=a.pk, purged_at__isnull=True, retire_after__lte=timezone.now()
        ).update(purged_at=timezone.now())
        if n:
            log(org, None, uuid4(), "report.object_purged", a, after={"purged": True})
    return True


def _purge_snapshot(pk, org_id):
    with transaction.atomic():
        org = locked_org(org_id)
        s = (
            Snapshot.objects.defer("projection_ciphertext")
            .select_for_update()
            .get(pk=pk, organization=org)
        )
        if s.expires_at > timezone.now():
            return False
        ids = list(
            Evidence.objects.filter(snapshot=s).order_by("position").values_list("id", flat=True)[:1000]
        )
        if ids:
            Evidence.objects.filter(pk__in=ids, organization=org, snapshot=s).delete()
        if len(ids) < 1000 and not s.purged_at:
            s.projection_ciphertext = None
            s.purged_at = timezone.now()
            s.save(update_fields=["projection_ciphertext", "purged_at"])
            log(org, None, uuid4(), "report.snapshot_purged", s, after={"digest": s.evidence_digest})
        return True


@shared_task(ignore_result=True)
def purge(limit=30):
    now = timezone.now()
    limit = max(1, min(int(limit), 100))
    for pk, org_id in (
        Job.objects.filter(expires_at__lte=now)
        .exclude(status="expired")
        .order_by("expires_at")
        .values_list("pk", "organization_id")[:limit]
    ):
        purge_job(org_id, pk)
    for a in Artifact.objects.filter(retire_after__lte=now, purged_at__isnull=True).order_by(
        "retire_after"
    )[:limit]:
        _purge_object(a)
    for pk, org_id in (
        Snapshot.objects.filter(expires_at__lte=now, purged_at__isnull=True)
        .order_by("expires_at")
        .values_list("pk", "organization_id")[:limit]
    ):
        _purge_snapshot(pk, org_id)
    sweep_retired(limit=100)


def sweep_retired(limit=100):
    """Cover late PUT-after-cleanup crashes without listing non-report objects.

    Permanent attempt ownership lets the sweep re-delete ONLY an expired,
    positively identified reservation. Unknown objects are never touched.
    """
    from django.core.cache import cache

    if not Artifact.objects.filter(purged_at__isnull=False).exists():
        return
    bookmark = "report-objects:retired-sweep:v1"
    try:
        names, following = objects.listing(cache.get(bookmark), max(1, min(int(limit), 250)))
        rows = Artifact.objects.filter(
            pk__in=[n.rsplit("/", 1)[1] for n in names],
            purged_at__isnull=False,
            retire_after__lte=timezone.now(),
        )
        known = {objects.key(a.organization_id, a.job_id, a.pk) for a in rows}
        for name in names:
            if name in known:
                objects.delete(name)
        cache.set(bookmark, following, timeout=86400) if following else cache.delete(bookmark)
    except Exception:
        # Unknown/transient access failures are not proof of deletion. Restart a
        # bounded scan later; the guarded reservations make a replay idempotent.
        return
