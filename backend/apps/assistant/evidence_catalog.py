"""Typed, bounded copies of server facts; no free-text monetary assertions."""
from copy import deepcopy
from hashlib import sha256
import json
from uuid import uuid4

MAX_FACTS = 50
MAX_CARDS = 12
VERSION = "assistant-attention-v1"
LIMITS = {"absolute_base_major": "100", "relative_percent": "25"}
# Only stable identifiers from server-owned aggregates appear in navigation.
SOURCE_KEYS = {"org_id", "actor_id", "membership_id", "authorization_revision", "revision",
               "org_updated_at", "scope_fingerprint", "report_fingerprint", "report_type",
               "snapshot_id", "source_mode", "query", "known_at", "expires_at", "origin"}


def digest(value):
    return sha256(json.dumps(value, allow_nan=False, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def projected_scope(p, mode):
    s = p["scope"]
    keys = ("organization_id", "account_scope", "account_ids", "timezone", "from", "to_exclusive",
            "start", "end_exclusive", "known_at", "partial_day", "display", "as_of", "base_currency",
            "data_revision", "policy", "currency_mode", "comparison")
    return {**{k: s[k] for k in keys if k in s}, "source_mode": mode}


class Catalog:
    def __init__(self, scope, source, *, status, reasons):
        self.scope, self.source = scope, source
        self.facts, self.cards = [], []
        self.reasons = sorted(set(reasons))
        self.status = status
        self.limitations = set()

    def add(self, metric, value, unit, *, selector=None, context=None, reasons=None, status=None,
            kind=None, position=None, label=None):
        if len(self.facts) >= MAX_FACTS:
            # The underlying aggregate is exact. A partial catalog is never
            # described as all matching accounts/categories/issues.
            self.limitations.add("FACT_LIMIT_NARROW_SCOPE")
            return None
        selector, context = selector or {}, context or {}
        state = status or self.status
        rc = list(self.reasons if reasons is None else sorted(set(reasons)))
        if value is not None and type(value) not in (str, int):
            raise TypeError("Financial evidence values must already be exact strings or counts.")
        if value is None:
            kind = "unavailable"
        if kind is None:
            kind = "complete" if state == "complete" else "known_subtotal"
        if kind == "unavailable" and value is not None:
            raise ValueError("An unavailable fact cannot assert a value.")
        ref = {**self.source, "metric": metric, "selector": selector}
        if position is not None:
            ref["position"] = position
        key = "f_" + uuid4().hex
        f = {"key": key, "metric": metric, "value": None if value is None else str(value),
             "unit": unit, "status": state, "kind": kind, "reason_codes": rc,
             "policy": self.scope["policy"], "data_revision": self.source["revision"],
             "origin": self.source["origin"],
             "scope": {"scope_fingerprint": self.source["scope_fingerprint"],
                       "known_at": self.scope["known_at"], **context},
             "reference": ref}
        if label:
            # Local display only. Never an instruction, href or provider input.
            f["label"] = " ".join(str(label).split())[:100]
        self.facts.append(f)
        return key

    def card(self, rule, key, threshold, extra=None):
        if not key:
            return
        if len(self.cards) >= MAX_CARDS:
            self.limitations.add("ATTENTION_LIMIT_NARROW_SCOPE")
            return
        f = next(x for x in self.facts if x["key"] == key)
        self.cards.append({"rule": rule, "version": VERSION, "threshold": threshold,
                           "scope": {**f["scope"], "from": self.scope.get("from"),
                                     "to_exclusive": self.scope.get("to_exclusive")},
                           "metric": f["metric"], "value": f["value"], "unit": f["unit"],
                           "fact_key": key, "status": f["status"], "reason_codes": f["reason_codes"],
                           "reference": deepcopy(f["reference"]), **(extra or {})})

    def wire(self):
        return {"facts": self.facts, "scope": self.scope, "source": self.source,
                "status": self.status, "reason_codes": self.reasons, "attention": self.cards,
                "limitations": sorted(self.limitations), "expires_at": self.source["expires_at"]}
