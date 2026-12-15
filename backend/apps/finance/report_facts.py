"""One bounded scan of the engine's *classified, valued* facts, not another ledger."""

from bisect import bisect_right
from datetime import datetime
from decimal import Decimal
from hashlib import sha256
from heapq import heappush, heapreplace

from rest_framework.exceptions import ValidationError

from apps.accounts.money import amount_string
from . import financial_engine as engine
from .financial_engine_metrics import Flows, ZERO

MAX_EVIDENCE = 100_000
MAX_EVENT_BYTES = 256 * 1024
MAX_MANIFEST_BYTES = 96 * 1024 * 1024
MAX_CATEGORIES = 2048
MAX_BUCKET_CELLS = 4096


class Evidence:
    """Length-bounded stream; the renderer receives the same order used by the digest."""

    def __init__(self, emit):
        self.count = self.size = 0
        self.digest = sha256(b"finora/report/v1\n")
        self.emit = emit

    def write(self, row):
        data = engine._canonical(row)
        # _canonical appends a framing newline; the per-record storage limit is
        # measured on canonical JSON bytes, without framing.
        event_bytes = len(data) - 1
        if event_bytes > MAX_EVENT_BYTES:
            raise ValidationError("A source record exceeds the 256 KiB report evidence limit.")
        self.count += 1
        self.size += event_bytes
        if self.count > MAX_EVIDENCE or self.size > MAX_MANIFEST_BYTES:
            raise ValidationError(
                "Report evidence limit exceeded. Select fewer accounts or a shorter interval."
            )
        self.digest.update(data)
        if self.emit is not None:
            self.emit(row)

    def finish(self, result):
        # The review token binds the wall clock separately; every economic/issue/
        # label decision and all ordered facts are bound here. Capturing at an
        # earlier reviewed anchor is safe only if these exact facts still match.
        scope = {k: v for k, v in result["scope"].items() if k != "known_at"}
        self.digest.update(engine._canonical({**result, "scope": scope}))
        return self.digest.hexdigest()


def _money(s):
    return Decimal(s) if s is not None else None


def _summary(flow, complete):
    return {**flow.summary(complete), "minor_units": flow.units}


def _metric_ids(component, internal):
    kind, nature = component["kind"], component["nature"]
    # Aliased nature names preserve the simple list used by earlier clients;
    # prefixed names are unambiguous when used as metric selectors.
    ids = {nature, "nature." + nature, "valuation"}
    if nature == "unresolved":
        ids.add("unresolved")
    elif nature == "transfer" and internal:
        ids.update(("internal_net", "translation_effect"))
    else:
        ids.update(
            (
                "external_known",
                "external_inflows"
                if Decimal(component["native_amount"]) > 0
                else "external_outflows",
            )
        )
        if nature == "operating":
            ids.update(
                (
                    "surplus",
                    "margin_percent",
                    "revenue" if kind in ("operating_revenue", "refund_revenue") else "expense",
                )
            )
    return sorted(ids)


class Trace:
    """Bucket and category reductions reuse Flows and the approved allocations."""

    def __init__(self, evidence, period, windows, units, base, collect=True):
        self.evidence, self.period = evidence, period
        self.windows, self.starts = windows, [w.start for w in windows]
        self.units, self.base = units, base
        self.collect = collect
        self.flows, self.categories, self.activity = {}, {}, []

    def add(self, row):
        if row["type"] == "settlement":
            # This links a real posting to a separate commitment. It is not a
            # second contributor to inflows, revenue or stock.
            i = self._position(row["effective_at"])
            row = {
                **row,
                "currency": row["native_currency"],
                "bucket": self.windows[i].left.isoformat(),
                "metric_ids": ["settlements"],
            }
        self.evidence.write({**row, "period": self.period})

    def _position(self, effective_at):
        position = bisect_right(self.starts, datetime.fromisoformat(effective_at)) - 1
        assert 0 <= position < len(self.windows)
        return position

    def add_report_posting(self, row, parts):
        position = self._position(row["effective_at"])
        bucket = self.windows[position].left.isoformat()
        currency = row["currency"]
        units = self.units[currency]
        native_amount = Decimal(row["native_amount"])
        base_amount = _money(row["base_amount"])
        internal = row.get("transfer", {}).get("both_legs_in_scope", False)
        bucket_flows = self.flows.setdefault(position, {}) if self.collect else None
        if bucket_flows is not None:
            key = ("native", currency)
            if key not in bucket_flows:
                bucket_flows[key] = Flows(units)
            base_key = ("base_flow", self.base.pk)
            if base_key not in bucket_flows:
                bucket_flows[base_key] = Flows(self.base.minor_units)
            native_bucket, base_bucket = bucket_flows[key], bucket_flows[base_key]
            native_bucket.posting(native_amount)
            base_bucket.posting(base_amount)
        metrics = {"closing", "net", "gross_inflows" if native_amount > 0 else "gross_outflows"}
        for part, item in zip(parts, row["components"], strict=True):
            category = part.category
            item.update(
                category_id=str(category.pk) if category else None,
                category_name=category.name if category else None,
                category_revision=category.revision if category else None,
                metric_ids=_metric_ids(item, internal),
            )
            metrics.update(item["metric_ids"])
        self.add({**row, "bucket": bucket, "metric_ids": sorted(metrics)})
        if not self.collect:
            return
        by_posting = set()
        for item in row["components"]:
            n, b = Decimal(item["native_amount"]), _money(item["base_amount"])
            nature, kind = item["nature"], item["kind"]
            native_bucket.component(kind, nature, n, internal=internal)
            base_bucket.component(kind, nature, b, internal=internal)
            if nature != "operating":
                continue
            for space, code, prec, amount in (
                ("native", currency, units, n),
                ("base_flow", self.base.pk, self.base.minor_units, b),
            ):
                key = (space, code, item["category_id"] or "", kind)
                if key not in self.categories:
                    if len(self.categories) >= MAX_CATEGORIES:
                        raise ValidationError(
                            "Too many distinct categories for this scope; narrow the query."
                        )
                    self.categories[key] = {
                        "category_id": item["category_id"],
                        "name": item["category_name"],
                        "revision": item["category_revision"],
                        "kind": kind,
                        "group": space,
                        "currency": code,
                        "minor_units": prec,
                        "posting_count": 0,
                        "missing_count": 0,
                        "known": 0,
                        "amount": ZERO,
                    }
                dest = self.categories[key]
                if key not in by_posting:
                    dest["posting_count"] += 1
                    dest["missing_count"] += amount is None
                    by_posting.add(key)
                if amount is not None:
                    dest["known"] += 1
                    dest["amount"] += amount
        recent = {
            k: row[k]
            for k in (
                "transaction_id",
                "account_id",
                "effective_at",
                "native_amount",
                "currency",
                "source_type",
            )
        }
        if "provider_lineage" in row:
            recent["provider_lineage"] = row["provider_lineage"]
        entry = (datetime.fromisoformat(recent["effective_at"]), recent["transaction_id"], recent)
        if len(self.activity) < 10:
            heappush(self.activity, entry)
        elif entry[:2] > self.activity[0][:2]:
            heapreplace(self.activity, entry)

    def breakdown(self, result, opened):
        # Parent-interval evidence only; no claim of separate daily bank review.
        # An empty bucket can inherit a complete attestation only if an applicable
        # account exists then. Never backfill a stock or FX across opening.
        group_earliest = {}
        for code, start in opened:
            group_earliest[code] = min(start, group_earliest.get(code, start))
        if len(self.windows) * (len(group_earliest) + 1) > MAX_BUCKET_CELLS:
            raise ValidationError(
                "Too many currency and time groups; use weekly/monthly buckets or select fewer accounts."
            )
        buckets = []
        for i, w in enumerate(self.windows):
            grouped = self.flows.get(i, {})
            native = {}
            for code, opening in sorted(group_earliest.items()):
                if opening >= w.end:
                    continue
                f = grouped.get(("native", code)) or Flows(self.units[code])
                native[code] = _summary(f, result["native"][code]["operating_known"]["complete"])
            f = grouped.get(("base_flow", self.base.pk)) or Flows(self.base.minor_units)
            status = result["status"] if native else "incomplete"
            buckets.append(
                {
                    "key": w.left.isoformat(),
                    **w.wire(),
                    "status": status,
                    "coverage_basis": "parent_period_only" if native else "not_applicable",
                    "native": native,
                    "base_flow": _summary(f, status == "complete") | {"currency": self.base.pk}
                    if native
                    else None,
                }
            )
        cats = []
        for key in sorted(self.categories):
            d = self.categories[key]
            cats.append(
                {
                    **{k: v for k, v in d.items() if k not in {"amount", "known"}},
                    "signed_amount": amount_string(d["amount"], d["minor_units"])
                    if d["known"]
                    else None,
                }
            )
        return buckets, cats, [entry[2] for entry in sorted(self.activity, reverse=True)]
