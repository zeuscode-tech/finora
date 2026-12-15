"""Report-only private objects. An opaque reserved key is NEVER accepted from HTTP."""

import hashlib
import re
from uuid import UUID

from apps.ingestion import storage

from .render import CSV_LIMIT

KEY = re.compile(r"reports/[0-9a-f]{32}/[0-9a-f]{32}/[0-9a-f]{32}\Z")


def key(org_id, job_id, artifact_id):
    return "/".join(("reports", *(UUID(str(v)).hex for v in (org_id, job_id, artifact_id))))


def put(locator, data):
    if not KEY.fullmatch(locator) or not 0 < len(data) <= CSV_LIMIT:
        raise ValueError("Invalid report object")
    storage.put(locator, data)  # Uses an independent DEK and authenticates the exact locator.


def get(locator, size, sha):
    if not KEY.fullmatch(locator) or not 0 < size <= CSV_LIMIT:
        raise ValueError("Invalid report size")
    obj = storage.client().get_object(Bucket=storage.BUCKET, Key=locator)
    with obj["Body"] as stream:
        if obj.get("ContentLength") != size + 92:
            raise ValueError("Invalid report envelope size")
        blob = stream.read(size + 93)
    if len(blob) != size + 92:
        raise ValueError("Incomplete report")
    data = storage.unseal(blob, locator)
    if len(data) != size or hashlib.sha256(data).hexdigest() != sha:
        raise ValueError("Report checksum mismatch")
    return data


def delete(locator):
    if not KEY.fullmatch(locator):
        raise ValueError("Invalid report object")
    storage.delete(locator)


def listing(cursor, limit):
    """Internal, bounded typed namespace only. Never accepts an HTTP locator."""
    args = {"Bucket": storage.BUCKET, "Prefix": "reports/", "MaxKeys": limit}
    if cursor:
        args["ContinuationToken"] = cursor
    page = storage.client().list_objects_v2(**args)
    return [i["Key"] for i in page.get("Contents", ()) if KEY.fullmatch(i["Key"])], page.get(
        "NextContinuationToken"
    )
