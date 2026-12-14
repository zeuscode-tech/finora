"""Private statement import commands. Every mutation locks org before batch and actor check."""

import hashlib, re, uuid
from datetime import timedelta
from django.contrib.postgres.expressions import ArraySubquery
from django.db import transaction
from django.db.models import BigIntegerField, Case, Count, F, Func, Max, OuterRef, Subquery, When
from django.db.models.functions import JSONObject
from django.utils import timezone
from rest_framework.exceptions import (
    ValidationError,
    NotFound,
    PermissionDenied,
    APIException,
)
from apps.accounts import services as core
from apps.finance import services as finance
from apps.organizations.services import membership
from . import storage, normalization
from .parser import FILE, Reject
from .models import (
    ImportBatch as Batch,
    ImportMapping as Mapping,
    ImportPreview as Preview,
    ImportJob as Job,
    ImportRecord as Row,
    ImportOutcome as Outcome,
)


class Unavailable(APIException):
    status_code, default_code = 503, "storage_unavailable"


class TooLarge(APIException):
    status_code, default_code = 413, "file_size"


class Unsupported(APIException):
    status_code, default_code = 415, "unsupported_format"


def batch_revisions():
    # Scopes the public If-Match version to links on this batch's owned originals,
    # not all organization movements. The unchanged native worker revision stays independent.
    return Batch.objects.annotate(public_revision=F("revision") + Func(
        F("id"), function="fin56_batch_changes", output_field=BigIntegerField()))


def find(org, pk):
    b = (
        batch_revisions().select_related("organization", "account__currency", "actor")
        .filter(organization_id=org, pk=pk)
        .first()
    )
    if not b:
        raise NotFound("Import not found.")
    return b


def get_preview(b):
    return (
        b.previews.filter(version=b.preview_revision).select_related("mapping").first()
    )


def batch_snapshots():
    # A READ COMMITTED poll must not combine an earlier batch status with the worker's
    # later "done" row. Fetch both in ONE MVCC snapshot, without blocking other readers.
    latest = (
        Job.objects.filter(
            batch_id=OuterRef("pk"), organization_id=OuterRef("organization_id")
        )
        .order_by("-created_at", "-id")
        .annotate(
            detail=JSONObject(
                id="id", action="verb", phase="phase", attempt="attempt", error="error"
            )
        )
        .values("detail")[:1]
    )
    current_preview = Preview.objects.filter(
        batch_id=OuterRef("pk"), organization_id=OuterRef("organization_id"), version=OuterRef("preview_revision"),
    ).annotate(detail=JSONObject(
        digest="digest", mapping=JSONObject(id="mapping_id", name="mapping__name", version="mapping__version", config="mapping__config"),
    )).values("detail")[:1]
    from apps.finance.obligation_dependencies import PAGE_SIZE, active_links
    blocked = active_links(OuterRef("organization_id")).filter(
        transaction__source__import_record__batch_id=OuterRef("pk"),
        transaction__source__source_type="statement", transaction__reverses__isnull=True,
    )
    count = blocked.order_by().values("transaction__source__import_record__batch_id").annotate(total=Count("pk")).values("total")
    preview = blocked.order_by("pk").annotate(
        safe_link=JSONObject(transaction_id="transaction_id", obligation_id="obligation_id", settlement_id="id")
    ).values("safe_link")[:PAGE_SIZE + 1]
    return batch_revisions().annotate(
        job_snapshot=Subquery(latest), preview_snapshot=Subquery(current_preview),
        blocker_snapshot=Case(When(error="settlement_dependency", then=ArraySubquery(preview))),
        blocker_total=Case(When(error="settlement_dependency", then=Subquery(count[:1]))),
    )


def serial(b, blocker_token=None):
    if not hasattr(b, "job_snapshot"):
        b = batch_snapshots().get(pk=b.pk, organization_id=b.organization_id)
    from apps.finance import obligation_dependencies as deps
    p = b.preview_snapshot
    extra = {}
    context = deps.scope(b, "imports")
    if blocker_token is not None:
        from .tasks import rollback_dependencies
        anchor, _ = deps.after(blocker_token, context)
        items, meta = deps.blocker_page(rollback_dependencies(b), context, anchor=anchor)
        extra.update(rollback_blockers=items, rollback_blockers_meta=meta)
    elif b.blocker_snapshot is not None:
        rows = b.blocker_snapshot
        items = rows[:deps.PAGE_SIZE]
        meta = deps.page_meta(context, b.blocker_total or 0, items[-1]["settlement_id"] if items else None, len(rows)>deps.PAGE_SIZE)
        extra.update(rollback_blockers=items, rollback_blockers_meta=meta)
    return {
        # Live authorized evidence, never a disclosure of statement contents. Only the wire preview is capped.
        **extra,
        "id": str(b.pk),
        "account_id": str(b.account_id),
        "filename": b.filename,
        "format": b.format,
        "status": b.status,
        "revision": b.public_revision,
        "preview_revision": b.preview_revision,
        "digest": p["digest"] if p else None,
        "counts": b.summary,
        "structure": b.structure,
        "byte_length": b.byte_length,
        "created_at": b.created_at.isoformat(),
        "expires_at": b.original_expires.isoformat(),
        "raw_expires_at": b.raw_expires.isoformat(),
        "original_purged": bool(b.purged_at),
        "error": b.error,
        "job": b.job_snapshot,
        "mapping": p["mapping"] if p else None,
        "coverage": "not_assessed",
    }


def kick(job):
    from .tasks import dispatch

    transaction.on_commit(lambda: dispatch(str(job.organization_id), str(job.id)))


def enqueue(b, user, verb, params=None):
    if b.jobs.filter(phase__in=("running", "queued")).exists():
        raise core.Conflict("A job is already active.")
    j = Job.objects.create(
        organization_id=b.organization_id,
        batch=b,
        actor=user,
        verb=verb,
        params=params or {},
    )
    kick(j)
    return j


def revise(b, **changes):
    for k, v in changes.items():
        setattr(b, k, v)
    b.revision += 1
    b.save(update_fields=["revision", *changes])


def upload(user, org_id, account_id, blob, key, rid):
    with transaction.atomic():
        org = core.writer(user, org_id)
        a = core.get_account(org_id, finance.uid(account_id))
        finance.active(a)
    name = (getattr(blob, "name", "") or "").replace("\\", "/").split("/")[-1]
    clean = re.sub(r"[^\w .()-]", "_", name)[:128]
    fmt = clean.rsplit(".", 1)[-1].lower()
    if not blob or fmt not in ("csv", "xlsx"):
        raise Unsupported("Choose a CSV or macro-free XLSX.")
    mime = getattr(blob, "content_type", "")
    if mime not in (
        {
            "text/csv",
            "text/plain",
            "application/csv",
            "application/vnd.ms-excel",
            "application/octet-stream",
            "",
        }
        if fmt == "csv"
        else {
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            "application/octet-stream",
            "",
        }
    ):
        raise Unsupported("File type does not match the extension.")
    data = bytearray()
    sha = hashlib.sha256()
    for part in blob.chunks(65536):
        if len(data) + len(part) > FILE:
            raise TooLarge("Maximum file size is 10 MiB.")
        sha.update(part)
        data.extend(part)
    if (
        not data
        or (fmt == "xlsx") != data.startswith(b"PK\x03\x04")
        or (fmt == "csv" and b"\x00" in data)
    ):
        raise Unsupported("Unsupported or mismatched content.")
    # CSV encoding validated asynchronously; nothing can post before approval.
    h = sha.hexdigest()
    payload = {"sha256": h, "account_id": str(a.pk), "format": fmt}
    pk = uuid.uuid4()
    object_key = f"quarantine/{org_id}/{pk}/{uuid.uuid4().hex}"
    if not Batch.objects.filter(organization_id=org_id, account=a, sha256=h).exists():
        try:
            storage.put(object_key, bytes(data))
        except Exception:
            raise Unavailable("Private storage is unavailable. Retry later.") from None
        uploaded = True
    else:
        uploaded = False
    retain = False
    try:
        with transaction.atomic():
            org = core.writer(user, org_id)
            a = core.get_account(org_id, a.pk)
            finance.active(a)

            def perform():
                nonlocal retain
                old = Batch.objects.filter(
                    organization=org, account=a, sha256=h
                ).first()
                if old:
                    return {"id": str(old.pk)}
                if not uploaded:
                    raise core.Conflict("Upload state changed; retry safely.")
                now = timezone.now()
                b = Batch.objects.create(
                    pk=pk,
                    organization=org,
                    account=a,
                    actor=user,
                    filename=clean,
                    object_key=object_key,
                    sha256=h,
                    byte_length=len(data),
                    format=fmt,
                    original_expires=now + timedelta(hours=24),
                    raw_expires=now + timedelta(days=90),
                )
                core.log(
                    org,
                    user,
                    rid,
                    "import.uploaded",
                    b,
                    after={"file_digest": h, "bytes": len(data)},
                )
                enqueue(b, user, "inspect")
                retain = True
                return {"id": str(b.pk)}

            out = core.receipt(org, user, "imports", key, payload, perform)
        return serial(find(org_id, out["id"]))
    finally:
        if uploaded and (
            not retain
            or not Batch.objects.filter(pk=pk, object_key=object_key).exists()
        ):
            try:
                storage.delete(object_key)
            except Exception:
                pass  # age-gated orphan sweep handles unreachable storage


@transaction.atomic
def action(user, org_id, pk, verb, data, key, tag, rid):
    org = core.writer(user, org_id)
    b = find(org_id, pk)
    a = b.account
    if not isinstance(data, dict):
        raise ValidationError("Expected an object.")
    if verb == "rollback":
        membership(user, org_id, owner=True)
        from django.contrib.auth import authenticate

        if (
            not isinstance(data.get("password"), str)
            or authenticate(username=user.email, password=data["password"]) is None
        ):
            raise PermissionDenied("Reauthentication failed.")
    clean = {k: v for k, v in data.items() if k != "password"}

    def perform():
        if verb == "rollback" and b.status == "rolled_back":
            return {"id": str(b.pk)}
        if (
            verb == "confirm"
            and b.confirmed_digest
            and b.confirmed_digest == clean.get("digest")
            and b.status
            in (
                "confirmed",
                "processing",
                "completed",
                "completed_with_errors",
                "rolled_back",
            )
        ):
            return {"id": str(b.pk)}
        finance.guard(b, tag)
        finance.active(a)
        if verb in ("preview", "confirm") and (
            b.original_expires <= timezone.now() or b.purged_at
        ):
            raise core.Conflict("Quarantine expired. No posting is possible.")
        if verb == "preview":
            core.fields(
                clean, {"inline_mapping", "mapping_id", "decisions", "archive_template"}
            )
            if bool("inline_mapping" in clean) == bool("mapping_id" in clean):
                raise ValidationError("Choose exactly one mapping source.")
            if (
                b.status not in ("uploaded", "previewed", "failed")
                or b.confirmed_digest
            ):
                raise core.Conflict("Confirmed statements cannot be remapped.")
            if "mapping_id" in clean:
                m = Mapping.objects.filter(
                    organization=org,
                    pk=finance.uid(clean["mapping_id"]),
                    format=b.format,
                    archived_at=None,
                ).first()
                if not m:
                    raise NotFound("Mapping not found.")
            else:
                try:
                    cfg = normalization.config(clean["inline_mapping"])
                except Reject as exc:
                    raise ValidationError(str(exc)) from None
                v = (
                    Mapping.objects.filter(
                        organization=org, name=cfg["name"], format=b.format
                    ).aggregate(v=Max("version"))["v"]
                    or 0
                ) + 1
                m = Mapping.objects.create(
                    organization=org,
                    name=cfg["name"],
                    format=b.format,
                    config=cfg,
                    version=v,
                )
            decisions = clean.get("decisions", {})
            if not isinstance(decisions, dict) or len(decisions) > 20000:
                raise ValidationError("Invalid review decisions.")
            for coord, d in decisions.items():
                if (
                    not re.fullmatch(r"[1-9][0-9]{0,4}", str(coord))
                    or not isinstance(d, dict)
                    or set(d) - {"action", "reason", "target_id"}
                    or d.get("action") not in ("skip", "distinct")
                    or not isinstance(d.get("reason"), str)
                    or not 5 <= len(d["reason"].strip()) <= 300
                ):
                    raise ValidationError("Invalid review decision or reason.")
                if d["action"] == "skip":
                    finance.uid(d.get("target_id"))
            if clean.get("archive_template") is True:
                m.archived_at = timezone.now()
                m.save(update_fields=["archived_at"])
            enqueue(
                b, user, "preview", {"mapping_id": str(m.id), "decisions": decisions}
            )
            revise(b, status="uploaded", error="")
        elif verb == "confirm":
            core.fields(
                clean,
                {"digest", "expected_rows", "accept_errors"},
                {"digest", "expected_rows", "accept_errors"},
            )
            p = get_preview(b)
            if (
                b.status != "previewed"
                or not p
                or clean["digest"] != p.digest
                or p.account_revision != a.revision
                or p.org_revision != org.data_revision
            ):
                raise core.Stale("Stale preview; review a new version.")
            counts = p.summary
            if (
                type(clean["expected_rows"]) != int
                or counts["ready"] != clean["expected_rows"]
                or counts["possible"]
                or type(clean["accept_errors"]) != bool
                or (counts["blocked"] and not clean["accept_errors"])
            ):
                raise core.Conflict(
                    "Resolve potential duplicates and explicitly exclude invalid rows."
                )
            now = timezone.now()
            revise(
                b,
                status="confirmed",
                confirmed_digest=p.digest,
                confirmed_by=user,
                confirmed_at=now,
                original_expires=now + timedelta(days=30),
            )
            enqueue(b, user, "post", {"digest": p.digest})
        elif verb == "retry":
            core.fields(clean, {"confirm"}, {"confirm"})
            if clean["confirm"] is not True:
                raise ValidationError("Retry requires confirmation.")
            last = b.jobs.order_by("-created_at", "-id").first()
            if (
                not last
                or last.phase != "failed"
                or last.verb == "rollback"
                or b.status != "failed"
                or last.error != "infrastructure_failure"
            ):
                raise core.Conflict(
                    "A fresh preview or owner rollback review is required."
                )
            if last.verb in ("inspect", "preview") and (
                b.original_expires <= timezone.now() or b.purged_at
            ):
                raise core.Conflict("File expired.")
            if last.verb == "post":
                p = get_preview(b)
                if (
                    not p
                    or b.confirmed_digest != p.digest
                    or b.confirmed_by_id != user.pk
                    or a.revision != p.account_revision
                    or org.data_revision != p.org_revision
                ):
                    raise core.Stale("Posting approval is no longer valid.")
                revise(b, status="processing", error="")
            else:
                revise(b, status="uploaded", error="")
            enqueue(b, user, last.verb, last.params)
        elif verb == "rollback":
            core.fields(clean, {"reason", "confirm"}, {"reason", "confirm"})
            if clean["confirm"] is not True:
                raise ValidationError("Explicit rollback confirmation required.")
            reason = finance.string(clean["reason"], "reason", 300)
            if len(reason) < 10:
                raise ValidationError(
                    "Explain the rollback in at least ten characters."
                )
            if b.status not in ("completed", "completed_with_errors"):
                raise core.Conflict("Only completed batches can be rolled back.")
            from .tasks import eligible

            eligible(b)
            enqueue(b, user, "rollback", {"reason": reason, "settlement_epoch": b.public_revision - b.revision})
            revise(b, error="")
        else:
            raise ValidationError("Unsupported action.")
        core.log(
            org,
            user,
            rid,
            "import." + verb + "_requested",
            b,
            after={"revision": b.revision, "request_digest": finance.digest(clean)},
        )
        return {"id": str(b.id)}

    ref = core.receipt(
        org,
        user,
        "import:" + verb + ":" + str(pk),
        key,
        {"body": clean, "tag": tag},
        perform,
    )
    return serial(find(org_id, ref["id"]))
