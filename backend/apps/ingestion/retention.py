"""Bounded expiry. Durable provenance is never removed."""

from datetime import timedelta
import re
import uuid
from django.db import transaction
from django.utils import timezone
from apps.accounts import services as core
from apps.organizations.services import locked_org
from . import storage, services as svc
from .models import ImportBatch as Batch, ImportRaw as Raw


def sweep(*, dry=True, limit=100, orphans=False, cursor=None):
    if not 1 <= limit <= 500:
        raise ValueError("limit must be 1..500")
    now = timezone.now()
    result = {"originals": 0, "raw_rows": 0, "orphans": 0, "dry_run": dry}
    for b in Batch.objects.filter(original_expires__lte=now, purged_at=None).order_by(
        "original_expires", "id"
    )[:limit]:
        result["originals"] += 1
        if not dry:
            with transaction.atomic():
                o = locked_org(b.organization_id)
                b = svc.find(o.pk, b.pk)
                if b.original_expires > now or b.purged_at:
                    continue
                # Permanently expire first. Deletion may be repeated until acknowledgement.
                if b.status in ("uploaded", "previewed", "failed"):
                    svc.revise(b, status="failed", error="expired")
            storage.delete(b.object_key)
            with transaction.atomic():
                o = locked_org(b.organization_id)
                b = svc.find(o.pk, b.pk)
                if not b.purged_at:
                    svc.revise(b, purged_at=timezone.now())
                    core.log(
                        o,
                        None,
                        uuid.uuid4(),
                        "import.original_purged",
                        b,
                        after={"digest": b.sha256},
                    )
    for identity, org in (
        Raw.objects.filter(
            ciphertext__isnull=False, record__batch__raw_expires__lte=now
        )
        .order_by("id")
        .values_list("id", "organization_id")[:limit]
    ):
        result["raw_rows"] += 1
        if not dry:
            with transaction.atomic():
                o = locked_org(org)
                if Raw.objects.filter(pk=identity, ciphertext__isnull=False).update(
                    ciphertext=None, purged_at=timezone.now()
                ):
                    core.log(
                        o,
                        None,
                        uuid.uuid4(),
                        "import.raw_purged",
                        Raw.objects.get(pk=identity),
                        after={"purged": True},
                    )
    if orphans:
        c = storage.client()
        kwargs = {"ContinuationToken": cursor} if cursor else {}
        for page in range(10):
            objects = c.list_objects_v2(
                Bucket=storage.BUCKET, Prefix="quarantine/", MaxKeys=limit, **kwargs
            )
            for ob in objects.get("Contents", []):
                key = ob["Key"]
                if (
                    re.fullmatch(
                        r"quarantine/[a-f0-9-]{36}/[a-f0-9-]{36}/[a-f0-9]{32}", key
                    )
                    and ob["LastModified"] < now - timedelta(hours=25)
                    and not Batch.objects.filter(object_key=key).exists()
                ):
                    result["orphans"] += 1
                    if not dry:
                        storage.delete(key)

            if not objects.get("IsTruncated"):
                result["next_cursor"] = None
                break
            result["next_cursor"] = objects["NextContinuationToken"]
            kwargs = {"ContinuationToken": result["next_cursor"]}
            if result["orphans"] >= limit:
                break
    return result
