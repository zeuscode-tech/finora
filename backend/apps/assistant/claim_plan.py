"""The sole model language is an ordering of turn-local typed placeholders.

Integrity rule: an unsafe claim drops the *whole* proposed plan. It never
enters prose, source URLs, financial calculations or finished answer storage.
"""
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
import json
import re

MAX_FACTS = 50
MAX_REPLY = 32 * 1024
MAX_REQUEST = 64 * 1024
STATUS = frozenset(("complete", "incomplete", "unreconciled"))
DECIMAL = re.compile(r"-?(?:0|[1-9][0-9]{0,35})(?:\.[0-9]{1,24})?\Z", re.ASCII)
SYMBOL = re.compile(r"[a-z][a-z0-9_]{0,79}\Z", re.ASCII)
KEY = re.compile(r"[a-zA-Z0-9_-]{1,128}\Z", re.ASCII)
CURRENCY = re.compile(r"[A-Z]{3}\Z", re.ASCII)
KINDS = {
    "complete": ("reported_value", "recorded"),
    "known_subtotal": ("known_subtotal", "known_only"),
    "unavailable": ("unavailable", "withheld"),
    "observed": ("observed_value", "observed"),
}
ERRORS = frozenset((
    "MODEL_OUTPUT_INVALID", "PROVIDER_REFUSAL", "PROVIDER_RATE_LIMIT",
    "PROVIDER_UNAVAILABLE", "PROVIDER_TIMEOUT", "PROVIDER_BUSY",
    "EXTERNAL_DISABLED", "EXTERNAL_SCOPE_DENIED", "EXTERNAL_BUDGET_DENIED",
    "EXTERNAL_CREDENTIALS_MISSING", "OUTBOUND_LIMIT", "INVALID_EVIDENCE",
))


class ProviderFault(Exception):
    """No model text, HTTP body, endpoint reply, credentials or financial data."""
    def __init__(self, code):
        super().__init__(code if code in ERRORS else "PROVIDER_UNAVAILABLE")
        self.code = self.args[0]


def invalid():
    return ProviderFault("MODEL_OUTPUT_INVALID")


def _pairs(pairs):
    result = {}
    for k, v in pairs:
        if k in result:
            raise ValueError
        result[k] = v
    return result


def _reject(_):
    raise ValueError


def _finite(token):
    if len(token) > 48:
        raise ValueError
    try:
        n = Decimal(token)
    except InvalidOperation:
        raise ValueError from None
    if not n.is_finite() or abs(n.adjusted()) > 100:
        raise ValueError
    return n


def read_json(raw, *, limit=MAX_REPLY, depth=15):
    """Bound input *before* parsing; reject duplicate keys, non-finite values,
    excessive nesting and invalid UTF-8; no recursive business processing."""
    if type(raw) is not bytes or not 1 <= len(raw) <= limit:
        raise invalid()
    try:
        s = raw.decode("utf-8", errors="strict")
        n = 0
        string = escape = False
        for c in s:
            if string:
                if escape:
                    escape = False
                elif c == "\\":
                    escape = True
                elif c == '"':
                    string = False
            elif c == '"':
                string = True
            elif c in "[{":
                n += 1
                if n > depth:
                    raise ValueError
            elif c in "]}":
                n -= 1
                if n < 0:
                    raise ValueError
        if n or string:
            raise ValueError
        return json.loads(s, object_pairs_hook=_pairs, parse_float=_finite, parse_constant=_reject)
    except (ValueError, UnicodeError, RecursionError, OverflowError):
        raise invalid() from None


def dump(value):
    return json.dumps(value, ensure_ascii=True, allow_nan=False, separators=(",", ":")).encode("ascii")


@dataclass(frozen=True, slots=True)
class Choice:
    alias: str
    key: str
    template: str
    relation: str
    unit_type: str


def _fact_value(unit, value, kind):
    if unit not in ("percent", "count", "rate", "date", "datetime", "state") and not CURRENCY.fullmatch(unit):
        return False
    if value is None:
        return kind == "unavailable"
    if not isinstance(value, str) or not 1 <= len(value) <= 128 or kind == "unavailable":
        return False
    if unit in ("percent", "rate") or CURRENCY.fullmatch(unit):
        return bool(DECIMAL.fullmatch(value))
    if unit == "count":
        return bool(re.fullmatch(r"(?:0|[1-9][0-9]{0,18})", value, re.ASCII))
    if unit == "state":
        return bool(SYMBOL.fullmatch(value))
    try:
        if unit == "date":
            return len(value) == 10 and date.fromisoformat(value).isoformat() == value
        if unit == "datetime":
            return bool(re.fullmatch(r"[0-9T:.+Z-]{19,40}", value)) and datetime.fromisoformat(value).tzinfo is not None
    except (ValueError, OverflowError):
        pass
    return False


def choices_for(catalog):
    if type(catalog) is not dict or type(catalog.get("status")) is not str or catalog["status"] not in STATUS:
        raise ProviderFault("INVALID_EVIDENCE")
    rows = catalog.get("facts")
    if type(rows) is not list or len(rows) > MAX_FACTS:
        raise ProviderFault("INVALID_EVIDENCE")
    out = []
    keys = set()
    for row in rows:
        if type(row) is not dict:
            raise ProviderFault("INVALID_EVIDENCE")
        key, kind, unit, status = (row.get(k) for k in ("key", "kind", "unit", "status"))
        if (type(key) is not str or not KEY.fullmatch(key) or key in keys
                or type(kind) is not str or kind not in KINDS or type(unit) is not str
                or type(status) is not str or status not in STATUS
                or (kind == "complete" and status != "complete")
                or not _fact_value(unit, row.get("value"), kind)):
            raise ProviderFault("INVALID_EVIDENCE")
        keys.add(key)
        template, relation = KINDS[kind]
        out.append(Choice(f"f{len(out)+1:02d}", key, template, relation,
                          "money" if CURRENCY.fullmatch(unit) else unit))
    return out


def alias_input(intent, status, choices):
    """Explicit projection: never serialize catalog, prompt, units of currency,
    actual values/identifiers, references, source names or actor metadata."""
    if not choices or len(choices) > MAX_FACTS or type(status) is not str or status not in STATUS:
        raise ProviderFault("INVALID_EVIDENCE")
    for i, c in enumerate(choices, start=1):
        if (type(c) is not Choice or c.alias != f"f{i:02d}"
                or c.unit_type not in ("money", "rate", "percent", "state", "count", "date", "datetime")
                or (c.template, c.relation) not in KINDS.values()):
            raise ProviderFault("INVALID_EVIDENCE")
    return {
        "intent": intent, "status": status,
        "choices": [{"alias": c.alias, "type": c.unit_type,
                     "template": c.template, "relation": c.relation} for c in choices],
    }


def plan_schema(intent, status, choices, next_ids):
    # Use only a conservative strict Structured Outputs subset (no custom
    # semantic validators, patternProperties, callbacks or unconstrained text).
    def enum(values):
        return {"type": "string", "enum": list(dict.fromkeys(values))}
    def obj(props):
        return {"type": "object", "properties": props,
                "required": list(props), "additionalProperties": False}
    return obj({
        "intent": enum([intent]), "status": enum([status]),
        "claims": {"type": "array", "items": obj({
            "alias": enum(c.alias for c in choices),
            "template": enum(c.template for c in choices),
            "relation": enum(c.relation for c in choices),
        })},
        "next": enum(next_ids),
    })


def verify_plan(plan, intent, status, choices, next_ids):
    if (type(plan) is not dict or set(plan) != {"intent", "status", "claims", "next"}
            or type(plan["intent"]) is not str or plan["intent"] != intent
            or type(plan["status"]) is not str or plan["status"] != status
            or type(plan["next"]) is not str or plan["next"] not in next_ids
            or type(plan["claims"]) is not list or not 1 <= len(plan["claims"]) <= min(6, len(choices))):
        raise invalid()
    by_alias = {c.alias: c for c in choices}
    picked = []
    for item in plan["claims"]:
        if type(item) is not dict or set(item) != {"alias", "template", "relation"}:
            raise invalid()
        alias = item["alias"]
        if type(alias) is not str or alias not in by_alias or alias in picked:
            raise invalid()
        c = by_alias[alias]
        if item["template"] != c.template or item["relation"] != c.relation:
            raise invalid()
        picked.append(alias)
    # The model may change presentation order only. Incomplete findings and
    # source/currency distinctions cannot be hidden by omission.
    order = [by_alias[a] for a in picked] + [c for c in choices if c.alias not in picked]
    return order, [plan["next"], *(n for n in next_ids if n != plan["next"])]
