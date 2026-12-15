"""Session/CSRF-only access to private report copies. No signed bearer download URLs."""

from cryptography.exceptions import InvalidTag
from django.db import transaction
from django.http import StreamingHttpResponse
from rest_framework.exceptions import ValidationError
from rest_framework.parsers import JSONParser
from rest_framework.response import Response

from apps.accounts.services import Conflict, log
from apps.accounts.views import PrivateView
from apps.identity.services import throttle
from apps.organizations.services import locked_org

from . import evidence, objects
from . import services as svc


class CopyView(PrivateView):
    parser_classes = (JSONParser,)
    allow_query = False

    def initial(self, request, *args, **kwargs):
        super().initial(request, *args, **kwargs)
        if request.query_params and (not self.allow_query or request.method not in {"GET", "HEAD"}):
            raise ValidationError("Unexpected report query parameters.")


class SnapshotCollection(CopyView):
    def post(self, request, org_id):
        throttle(request, "report-capture", limit=30, window=60, identity=str(request.user.pk))
        snap = svc.capture(request.user, org_id, request.data, request.request_id)
        return Response(svc.snap_dto(request.user, snap), status=201)


class SnapshotDetail(CopyView):
    def get(self, request, org_id, pk):
        snap = svc.owned_snapshot(request.user, org_id, pk)
        return Response(svc.snap_dto(request.user, snap))


class SnapshotEvidence(CopyView):
    allow_query = True

    def get(self, request, org_id, pk):
        snap = svc.owned_snapshot(request.user, org_id, pk, payload=False)
        try:
            page = evidence.page(snap, request.query_params)
        except (InvalidTag, ValueError, KeyError, TypeError):
            raise svc.Unavailable() from None
        svc.validate_ownership(snap, request.user)
        if svc.effective(snap) == "expired":
            raise svc.Expired()
        return Response(page)


class ExportCollection(CopyView):
    allow_query = True

    def get(self, request, org_id):
        return Response(svc.history(request.user, org_id, request.query_params))

    def post(self, request, org_id):
        throttle(request, "report-export", limit=30, window=60, identity=str(request.user.pk))
        job = svc.enqueue(
            request.user,
            org_id,
            request.data,
            request.headers.get("Idempotency-Key"),
            request.request_id,
        )
        return Response(svc.job_dto(job), status=202)


class ExportDetail(CopyView):
    def get(self, request, org_id, pk):
        return Response(svc.job_dto(svc.owned_job(request.user, org_id, pk)))


def deliver(user, org_id, pk, request_id):
    job = svc.owned_job(user, org_id, pk)
    if svc.effective(job) == "expired":
        raise svc.Expired()
    if job.status != "ready":
        raise Conflict("The report is not ready to download.")
    try:
        data = objects.get(objects.key(org_id, job.pk, job.ready_artifact), job.size_bytes, job.sha256)
    except Exception:
        raise svc.Unavailable() from None
    # The release point serializes with membership mutations; no tenant lock while the
    # HTTP client receives bytes. Already-released bytes cannot be recalled.
    with transaction.atomic():
        org = locked_org(org_id)
        svc.lock_identity(user)
        final = svc.owned_job(user, org_id, pk)
        if svc.effective(final) == "expired":
            raise svc.Expired()
        if final.status != "ready" or (final.ready_artifact, final.sha256) != (
            job.ready_artifact,
            job.sha256,
        ):
            raise Conflict("Report state changed before download.")
        log(
            org,
            user,
            request_id,
            "report.export_downloaded",
            final,
            after={"sha256": job.sha256, "size": len(data)},
        )
    # Authenticate the complete bounded AEAD object first; chunk only verified
    # bytes, with no DB transaction or plaintext temporary file during delivery.
    buffer = memoryview(data)
    response = StreamingHttpResponse(
        (buffer[i : i + 65536] for i in range(0, len(buffer), 65536)),
        content_type="application/pdf" if job.format == "pdf" else "text/csv; charset=utf-8",
    )
    # Neither report labels, names nor uploaded filenames influence the disposition.
    filename = f"finora-{job.report_type}-{str(job.pk)}.{job.format}"
    response["Content-Disposition"] = f'attachment; filename="{filename}"'
    response["X-Content-Type-Options"] = "nosniff"
    response["Cache-Control"] = "private, no-store"
    response["Content-Length"] = str(len(data))
    return response


class ExportDownload(CopyView):
    def get(self, request, org_id, pk):
        return deliver(request.user, org_id, pk, request.request_id)
