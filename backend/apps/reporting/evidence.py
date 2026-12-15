"""Exact, actor-scoped keyset paging over a captured manifest; never recompute on page two."""

import hashlib
import json
import re
from uuid import UUID

from django.core import signing
from django.db.models import Q
from rest_framework.exceptions import ValidationError

from apps.ingestion import storage

from .models import ReportEvidence

MAX_ROWS = 100_000
MAX_BYTES = 96 * 1024 * 1024
ROW_BYTES = 256 * 1024
PROJECTION_BYTES = 4 * 1024 * 1024
FILTERS = {
    "period",
    "bucket",
    "account_id",
    "currency",
    "category_id",
    "nature",
    "kind",
    "metric",
    "aging_band",
    "status",
    "direction",
    "transaction_id",
    "obligation_id",
    "type",
}
COMPONENT = {"category_id", "kind", "nature"}
SALT = "finora.reporting.evidence.v1"


def canonical(value):
    return json.dumps(
        value, ensure_ascii=True, allow_nan=False, separators=(",", ":"), sort_keys=True
    ).encode()


def digest(value):
    return hashlib.sha256(canonical(value)).hexdigest()


def context(org_id, actor_id, snapshot_id, position):
    return f"report-v1:{org_id}:{actor_id}:{snapshot_id}:{position}"


def _indices(row):
    # Server-emitted classifications/metric IDs, never recalculate contribution by sign here.
    keys = {f"{k}={row[k]}" for k in FILTERS - COMPONENT - {"metric"} if row.get(k) is not None}
    if not row.get("currency"):
        # A payment currency is not the denomination of a commitment. Conversely a
        # commitment denom is not a second currency for the native cash contribution.
        fallback = "obligation_currency" if row["type"].startswith("obligation") else "native_currency"
        if code := row.get(fallback):
            keys.add("currency=" + code)
    if row["type"] == "obligation" and row.get("id"):
        keys.add("obligation_id=" + row["id"])
    for metric in row.get("metric_ids", ()):
        keys.add("metric=" + metric)
    if row.get("kind"):
        keys.add("kind=" + row["kind"])
    selectors = []
    for component in row.get("components", ()):
        part = {
            "category_id": component.get("category_id") or "uncategorized",
            "kind": component["kind"],
            "nature": component["nature"],
            "metric_ids": component.get("metric_ids", []),
        }
        keys.update(f"{k}={part[k]}" for k in COMPONENT)
        selectors.append(part)
    return sorted(keys), selectors


class Writer:
    def __init__(self, org_id, actor_id, snapshot_id):
        self.org_id, self.actor_id, self.snapshot_id = org_id, actor_id, snapshot_id
        self.count = self.size = 0
        self.hash = hashlib.sha256()
        self.buffer = []

    def __call__(self, row):
        raw = canonical(row)
        self.count += 1
        self.size += len(raw)
        if self.count > MAX_ROWS or self.size > MAX_BYTES or len(raw) > ROW_BYTES:
            raise ValidationError("Report evidence exceeds the capture limit. Narrow the scope.")
        self.hash.update(raw + b"\n")
        keys, parts = _indices(row)
        self.buffer.append(
            ReportEvidence(
                organization_id=self.org_id,
                snapshot_id=self.snapshot_id,
                position=self.count,
                transaction_id=row.get("transaction_id"),
                obligation_id=row.get("obligation_id")
                or (row.get("id") if row["type"] == "obligation" else None),
                valuation_id=(row.get("valuation") or {}).get("id") or row.get("valuation_id"),
                source_id=row.get("source_id"),
                selectors=keys,
                component_selectors=parts,
                ciphertext=storage.seal(
                    raw, context(self.org_id, self.actor_id, self.snapshot_id, self.count)
                ),
            )
        )
        if len(self.buffer) == 128:
            self.flush()

    def flush(self):
        if self.buffer:
            ReportEvidence.objects.bulk_create(self.buffer, batch_size=128)
            self.buffer.clear()


def unseal(row, snapshot):
    position, ciphertext = row
    if len(ciphertext) > ROW_BYTES + 92:
        raise ValueError("Invalid captured evidence size")
    return json.loads(
        storage.unseal(
            ciphertext, context(snapshot.organization_id, snapshot.actor_id, snapshot.pk, position)
        )
    )


def read_projection(snapshot):
    raw = storage.unseal(
        snapshot.projection_ciphertext,
        context(snapshot.organization_id, snapshot.actor_id, snapshot.pk, 0),
    )
    if len(raw) > PROJECTION_BYTES:
        raise ValueError("Invalid report size")
    data = json.loads(raw)
    if (
        data["fingerprint"] != snapshot.fingerprint
        or data["scope"]["data_revision"] != snapshot.data_revision
    ):
        raise ValueError("Invalid report binding")
    return data


def ordered(snapshot):
    return ReportEvidence.objects.filter(
        snapshot=snapshot, organization_id=snapshot.organization_id
    ).order_by("position")


def all_rows(snapshot):
    count = 0
    hasher = hashlib.sha256()
    for row in ordered(snapshot).values_list("position", "ciphertext").iterator(chunk_size=128):
        count += 1
        if row[0] != count:
            raise ValueError("Captured evidence order changed")
        result = unseal(row, snapshot)
        hasher.update(canonical(result) + b"\n")
        yield result
    if count != snapshot.evidence_count or hasher.hexdigest() != snapshot.evidence_digest:
        raise ValueError("Captured manifest changed")


def page(snapshot, params):
    vals = parameter_dict(params, FILTERS | {"cursor", "limit"})
    try:
        limit = int(vals.pop("limit", "50"))
        if not 1 <= limit <= 50:
            raise ValueError
    except (TypeError, ValueError):
        raise ValidationError("Use 1–50 evidence items per page.") from None
    cursor = vals.pop("cursor", None)
    if any(
        not isinstance(v, str) or not re.fullmatch(r"[A-Za-z0-9_.-]{1,80}", v) for v in vals.values()
    ):
        raise ValidationError("Invalid evidence selector.")
    for name in ("account_id", "transaction_id", "category_id", "obligation_id"):
        if name in vals and not (name == "category_id" and vals[name] == "uncategorized"):
            try:
                vals[name] = str(UUID(vals[name]))
            except ValueError:
                raise ValidationError("Invalid evidence identifier.") from None
    bind = [
        str(snapshot.pk),
        str(snapshot.organization_id),
        str(snapshot.actor_id),
        snapshot.fingerprint,
        snapshot.data_revision,
        limit,
        digest(vals),
    ]
    pos, total = 0, None
    if cursor:
        try:
            if len(cursor) > 2048:
                raise ValueError
            doc = signing.loads(cursor, salt=SALT, max_age=86400)
            if doc["bind"] != bind:
                raise ValueError
            pos, total = doc["position"], doc["total"]
            if not 1 <= pos <= snapshot.evidence_count or not 0 <= total <= snapshot.evidence_count:
                raise ValueError
        except (TypeError, KeyError, ValueError, signing.BadSignature):
            raise ValidationError("Invalid, changed or expired evidence cursor.") from None
    query = ordered(snapshot)
    if vals:
        query = query.filter(selectors__contains=[f"{k}={v}" for k, v in vals.items()])
        # 'kind' also names lifecycle rows. 'category'/'nature' always names allocation
        # components; when combined, every selector must describe the SAME component.
        if vals.keys() & {"category_id", "nature"} or ("kind" in vals and "metric" in vals):
            selector = {k: v for k, v in vals.items() if k in COMPONENT}
            if "metric" in vals and vals["metric"] not in {
                "net",
                "closing",
                "gross_inflows",
                "gross_outflows",
            }:
                selector["metric_ids"] = [vals["metric"]]
            same_component = Q(component_selectors__contains=[selector])
            if not (vals.keys() & {"category_id", "nature"}):
                # Non-posting lifecycle kinds belong to the evidence row itself,
                # which has no allocation components. The top-level predicates
                # above have already required the exact requested kind + metric.
                same_component |= Q(component_selectors=[])
            query = query.filter(same_component)
    if total is None:
        total = query.count() if vals else snapshot.evidence_count
    rows = list(query.filter(position__gt=pos).values_list("position", "ciphertext")[: limit + 1])
    chunk = rows[:limit]
    return {
        "items": [{**unseal(row, snapshot), "position": row[0]} for row in chunk],
        "total": total,
        "evidence_count": snapshot.evidence_count,
        "fingerprint": snapshot.fingerprint,
        "data_revision": snapshot.data_revision,
        "next_cursor": signing.dumps({"bind": bind, "position": chunk[-1][0], "total": total}, salt=SALT)
        if len(rows) > limit
        else None,
    }


def parameter_dict(params, allowed):
    if any(k not in allowed or len(params.getlist(k)) != 1 for k in params):
        raise ValidationError("Unsupported or repeated report parameter.")
    return dict(params.items())
