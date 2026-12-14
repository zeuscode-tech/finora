from datetime import datetime, time
from zoneinfo import ZoneInfo
from django.utils import timezone
from django.db import transaction
from rest_framework.exceptions import ValidationError
from rest_framework.parsers import JSONParser, MultiPartParser
from rest_framework.response import Response
from io import BytesIO
from django.core.files.uploadhandler import FileUploadHandler
from django.core.files.uploadedfile import InMemoryUploadedFile
from apps.accounts.views import PrivateView, with_revision
from apps.accounts import services as core
from apps.finance.services import uid
from apps.organizations.services import membership
from apps.organizations.views import page
from . import services as svc
from .models import ImportBatch as Batch, ImportMapping as Mapping, STATES
from .parser import FILE


class UploadLimiter(FileUploadHandler):
    def new_file(self, *args, **kwargs):
        super().new_file(*args, **kwargs)
        if getattr(self, "seen", False):
            raise svc.Unsupported("One file per upload.")
        self.seen = True
        self.n = 0
        self.buffer = BytesIO()

    def receive_data_chunk(self, raw_data, start):
        self.n += len(raw_data)
        if self.n > FILE:
            raise svc.TooLarge("Maximum file size is 10 MiB.")
        self.buffer.write(raw_data)
        return None

    def file_complete(self, file_size):
        self.buffer.seek(0)
        return InMemoryUploadedFile(
            self.buffer,
            self.field_name,
            self.file_name,
            self.content_type,
            file_size,
            self.charset,
            self.content_type_extra,
        )


class Imports(PrivateView):
    parser_classes = [MultiPartParser]

    @transaction.atomic
    def get(self, r, org_id):
        from apps.finance.obligation_reads import authorized_org

        o = authorized_org(r.user, org_id)
        q = svc.batch_snapshots().filter(organization=o)
        if set(r.query_params) - {
            "account_id",
            "status",
            "from",
            "to_exclusive",
            "limit",
            "cursor",
        }:
            raise ValidationError("Unknown history filter.")
        if "account_id" in r.query_params:
            q = q.filter(
                account=core.get_account(org_id, uid(r.query_params["account_id"]))
            )
        if "status" in r.query_params:
            q = q.filter(status=core.choice(r.query_params, "status", STATES))
        for key, sign in (("from", "gte"), ("to_exclusive", "lt")):
            if key in r.query_params:
                q = q.filter(
                    **{
                        "created_at__"
                        + sign: datetime.combine(
                            core.localdate(r.query_params[key], key),
                            time.min,
                            ZoneInfo(o.timezone),
                        )
                    }
                )
        return Response(page(r, q, svc.serial))

    def initialize_request(self, request, *args, **kwargs):
        if request.method == "POST":
            request.upload_handlers = [UploadLimiter(request)]
        return super().initialize_request(request, *args, **kwargs)

    def post(self, r, org_id):
        with transaction.atomic():
            core.writer(r.user, org_id)
        if int(r.META.get("CONTENT_LENGTH") or 0) > FILE + 65536:
            raise svc.TooLarge("Maximum file size is 10 MiB.")
        if set(r.data) != {"account_id", "file"}:
            raise ValidationError("Provide one account and one file.")
        return with_revision(
            svc.upload(
                r.user,
                org_id,
                r.data["account_id"],
                r.FILES.get("file"),
                r.headers.get("Idempotency-Key"),
                r.request_id,
            ),
            202,
        )


class Import(PrivateView):
    @transaction.atomic
    def get(self, r, org_id, pk):
        from apps.finance.obligation_reads import authorized_org

        from apps.finance.obligation_dependencies import read_token
        authorized_org(r.user, org_id)
        return with_revision(svc.serial(svc.find(org_id, pk), read_token(r.query_params, "imports")))


class ImportAction(PrivateView):
    verb = "preview"
    parser_classes = [JSONParser]

    def post(self, r, org_id, pk):
        if self.verb == "rollback":
            from apps.identity.services import throttle

            throttle(r, "import-rollback-reauth", limit=8, identity=str(r.user.pk))
        return with_revision(
            svc.action(
                r.user,
                org_id,
                pk,
                self.verb,
                r.data,
                r.headers.get("Idempotency-Key"),
                r.headers.get("If-Match"),
                r.request_id,
            ),
            202,
        )


class Preview(ImportAction):
    def get(self, r, org_id, pk):
        membership(r.user, org_id)
        b = svc.find(org_id, pk)
        p = svc.get_preview(b)
        if set(r.query_params) - {"decision", "cursor", "limit", "revision"}:
            raise ValidationError("Unknown row filter.")
        try:
            n = int(r.query_params.get("limit", 50))
            after = int(r.query_params.get("cursor", 0))
            if not 1 <= n <= 100 or not 0 <= after <= 20021:
                raise ValueError
            if "revision" in r.query_params:
                p = b.previews.filter(version=int(r.query_params["revision"])).first()
        except ValueError:
            raise ValidationError("Invalid cursor, revision or limit.")
        if not p:
            raise svc.NotFound("No such reviewed preview.")
        q = (
            p.records.filter(coordinate__gt=after)
            .select_related("outcome", "outcome__movement")
            .order_by("coordinate")
        )
        if "decision" in r.query_params:
            q = q.filter(decision=r.query_params["decision"])
        rows = list(q[: n + 1])

        def item(x):
            out = getattr(x, "outcome", None)
            return {
                "id": str(x.pk),
                "coordinate": x.coordinate,
                "worksheet": x.sheet,
                "decision": x.decision,
                "reason": x.reason_code,
                "evidence": x.evidence,
                "outcome": out.result if out else None,
                "transaction_id": (
                    str(out.movement_id) if out and out.movement_id else None
                ),
            }

        return Response(
            {
                "revision": p.version,
                "digest": p.digest,
                "counts": p.summary,
                "items": [item(x) for x in rows[:n]],
                "meta": (
                    {"next_cursor": str(rows[n - 1].coordinate)}
                    if len(rows) > n
                    else {}
                ),
            }
        )


class Templates(PrivateView):
    def get(self, r, org_id):
        membership(r.user, org_id)
        return Response(
            page(
                r,
                Mapping.objects.filter(organization_id=org_id, archived_at=None),
                lambda m: {
                    "id": str(m.id),
                    "name": m.name,
                    "version": m.version,
                    "format": m.format,
                    "config": m.config,
                },
            )
        )

    @transaction.atomic
    def post(self, r, org_id):
        org = core.writer(r.user, org_id)
        core.fields(r.data, {"format", "config"}, {"format", "config"})
        fmt = core.choice(r.data, "format", ("csv", "xlsx"))
        from .normalization import config
        from .parser import Reject

        try:
            cfg = config(r.data["config"])
        except Reject as exc:
            raise ValidationError(str(exc)) from None

        def perform():
            from django.db.models import Max

            v = (
                Mapping.objects.filter(
                    organization=org, name=cfg["name"], format=fmt
                ).aggregate(v=Max("version"))["v"]
                or 0
            ) + 1
            m = Mapping.objects.create(
                organization=org, name=cfg["name"], format=fmt, config=cfg, version=v
            )
            core.log(
                org,
                r.user,
                r.request_id,
                "import.mapping_saved",
                m,
                after={"version": v},
            )
            return {
                "id": str(m.id),
                "name": m.name,
                "version": m.version,
                "format": m.format,
                "config": m.config,
            }

        return Response(
            core.receipt(
                org,
                r.user,
                "import-mappings",
                r.headers.get("Idempotency-Key"),
                r.data,
                perform,
            ),
            status=201,
        )
