"""Small, typed, non-authorizing scope and citation vocabulary for Stage 08."""
from datetime import date
from uuid import UUID

from rest_framework.exceptions import ValidationError

from apps.finance.report_period import normalize

FINANCIAL = {
    "cash_position": "cash-flow", "cash_flow": "cash-flow",
    "operating_performance": "operating-result", "compare_periods": "cash-flow",
    "category_analysis": "operating-result", "obligations": "obligations",
    "data_quality": "cash-flow", "reconciliation": "cash-flow", "fx": "cash-flow",
    "attention": "dashboard",
}
OPERATIONAL = {"banking_status", "rule_suggestion"}
METRICS = ("net", "revenue", "expense", "surplus")
IDS = {"snapshot_id", "transaction_id", "category_id", "suggestion_id"}
DATES = {"from", "to_exclusive", "as_of"}
FILTERS = DATES | {"account_id", "display"}
SCOPE_KEYS = IDS | FILTERS | {"metric"}


def uuid_text(v):
    try:
        if not isinstance(v, str) or len(v) != 36 or str(UUID(v)) != v.lower():
            raise ValueError
        return str(UUID(v))
    except (TypeError, ValueError):
        raise ValidationError("Use a canonical source identifier.") from None


def normalize_scope(scope, intent=None):
    """No data access: suitable before enqueue AND repeated at evidence retrieval."""
    if not isinstance(scope, dict) or not set(scope) <= SCOPE_KEYS:
        raise ValidationError("Unsupported assistant scope.")
    out = dict(scope)
    for key in IDS & out.keys():
        out[key] = uuid_text(out[key])
    for key in DATES & out.keys():
        try:
            d = date.fromisoformat(out[key])
            if not isinstance(out[key], str) or d.isoformat() != out[key] or not 2 <= d.year <= 9998:
                raise ValueError
        except (ValueError, TypeError, OverflowError):
            raise ValidationError({key: "Use a local ISO calendar date."}) from None
    if ("from" in out) != ("to_exclusive" in out):
        raise ValidationError("Provide both local date boundaries.")
    if "from" in out and not 1 <= (date.fromisoformat(out["to_exclusive"]) - date.fromisoformat(out["from"])).days <= 366:
        raise ValidationError("Select 1–366 local days.")
    if "display" in out and out["display"] not in ("native", "base_flow"):
        raise ValidationError("Use native currencies or historical base flows.")
    if "account_id" in out:
        ids = out["account_id"]
        if not isinstance(ids, list) or not 1 <= len(ids) <= 50:
            raise ValidationError("Select 1–50 distinct accounts.")
        ids = [uuid_text(a) for a in ids]
        if len(ids) != len(set(ids)):
            raise ValidationError("Select distinct accounts.")
        out["account_id"] = sorted(ids)
    if "metric" in out and out["metric"] not in METRICS:
        raise ValidationError("Unsupported comparison metric.")
    if "snapshot_id" in out and FILTERS.intersection(out):
        raise ValidationError("A captured source already fixes its report filters.")
    if intent:
        if intent not in FINANCIAL and intent not in OPERATIONAL:
            raise ValidationError("Unknown financial evidence intent.")
        if "metric" in out and intent not in {"compare_periods", "attention"}:
            raise ValidationError("The selected comparison metric does not apply here.")
        if "transaction_id" in out and intent not in {"fx", "rule_suggestion"}:
            raise ValidationError("A transaction selection is not applicable to this intent.")
        if "category_id" in out and intent != "category_analysis":
            raise ValidationError("A category selection is not applicable to this intent.")
        if "suggestion_id" in out and intent != "rule_suggestion":
            raise ValidationError("A rule selection is not applicable to this intent.")
        if "snapshot_id" in out and intent in OPERATIONAL:
            raise ValidationError("Bank and rule status require a current authorized read.")
        if "as_of" in out and intent != "obligations":
            raise ValidationError("As-of date is a commitment, not a historical knowledge filter.")
        if intent == "obligations" and ("account_id" in out or out.get("display") == "base_flow"):
            raise ValidationError("Commitments require organization-wide native scope.")
    return out


def report_query(intent, scope):
    q = {k: v for k, v in scope.items() if k in FILTERS}
    # User asks for the Stage 06 comparable season; its exact absolute/relative
    # deltas are defined on frozen base flows, never converted closing stocks.
    if intent == "compare_periods":
        q["comparison"] = "previous"
        q.setdefault("display", "base_flow")
    elif intent == "attention":
        q["comparison"] = "previous"
    return normalize(FINANCIAL[intent], q)
