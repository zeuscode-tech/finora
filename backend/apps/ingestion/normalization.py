"""Financial input uses explicit field/locale/zone policies, never guessed amounts."""

import re
from datetime import datetime, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
from apps.accounts.money import parse_amount, amount_string
from .parser import Reject, check

FORMATS = {
    "iso_date": "%Y-%m-%d",
    "day_first": "%d/%m/%Y",
    "month_first": "%m/%d/%Y",
    "local_datetime": "%Y-%m-%d %H:%M:%S",
}
PATTERNS = {
    "iso_date": r"\d{4}-\d{2}-\d{2}",
    "day_first": r"\d{2}/\d{2}/\d{4}",
    "month_first": r"\d{2}/\d{2}/\d{4}",
    "local_datetime": r"\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}",
}
COLS = {
    "date",
    "amount",
    "debit",
    "credit",
    "description",
    "counterparty",
    "currency",
    "external_id",
    "row_type",
}


def config(d):
    check(
        isinstance(d, dict)
        and not set(d)
        - {
            "name",
            "columns",
            "delimiter",
            "encoding",
            "sheet",
            "header",
            "date_format",
            "timezone",
            "decimal",
            "grouping",
            "sign",
            "scheme",
            "assume_currency",
        },
        "mapping_fields",
    )
    m = {
        "name": "Statement",
        "delimiter": ",",
        "encoding": "utf-8",
        "sheet": "",
        "header": 1,
        "date_format": "iso_date",
        "decimal": ".",
        "grouping": "",
        "sign": "normal",
        "scheme": "",
        "assume_currency": False,
        **d,
    }
    c = m.get("columns")
    check(
        isinstance(c, dict)
        and not set(c) - COLS
        and {"date", "description"} <= set(c)
        and (
            ("amount" in c and "debit" not in c and "credit" not in c)
            or ("amount" not in c and "credit" in c and "debit" in c)
        ),
        "mapping_columns",
    )
    check(
        all(type(i) is int and 0 <= i < 20 for i in c.values())
        and len(set(c.values())) == len(c),
        "mapping_indices",
    )
    check(
        type(m["header"]) is int
        and 1 <= m["header"] <= 20
        and m["delimiter"] in (",", ";", "\t")
        and m["encoding"] in ("utf-8", "utf-8-sig"),
        "mapping_dialect",
    )
    check(
        m["decimal"] in (".", ",")
        and m["grouping"] in ("", ",", ".", " ")
        and m["decimal"] != m["grouping"]
        and m["sign"] in ("normal", "inverted"),
        "mapping_locale",
    )
    check(
        isinstance(m["name"], str)
        and 0 < len(m["name"].strip()) <= 80
        and isinstance(m["sheet"], str)
        and len(m["sheet"]) <= 31,
        "mapping_name",
    )
    check(
        isinstance(m["scheme"], str)
        and (not m["scheme"] or re.fullmatch(r"[a-z][a-z0-9._-]{1,39}", m["scheme"]))
        and (not m["scheme"] or "external_id" in c),
        "identity_scheme",
    )
    check(
        type(m["assume_currency"]) is bool
        and ("currency" in c or m["assume_currency"]),
        "choose_native_currency",
    )
    check(m["date_format"] in {*FORMATS, "offset"}, "date_format")
    try:
        ZoneInfo(m["timezone"])
    except (KeyError, ValueError, TypeError, ZoneInfoNotFoundError):
        raise Reject("invalid_timezone") from None
    return m


def decimal(raw, m, units, signed=True):
    sign = "-?" if signed else ""
    group = re.escape(m["grouping"])
    integer = (
        (r"(?:[0-9]{1,3}(?:" + group + r"[0-9]{3})+|[0-9]+)") if group else r"[0-9]+"
    )
    check(
        isinstance(raw, str)
        and re.fullmatch(
            sign + integer + "(?:" + re.escape(m["decimal"]) + r"[0-9]+)?", raw
        ),
        "invalid_amount",
    )
    s = (raw.replace(m["grouping"], "") if group else raw).replace(m["decimal"], ".")
    try:
        return parse_amount(s, units, allow_negative=signed, allow_zero=False)
    except ValueError:
        raise Reject("invalid_amount_or_precision") from None


def instant(s, m):
    if m["date_format"] == "offset":
        check(
            re.fullmatch(
                r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?(?:Z|[+-]\d{2}:\d{2})",
                s,
            ),
            "offset_required",
        )
        try:
            return datetime.fromisoformat(s).astimezone(timezone.utc), "timestamp"
        except ValueError:
            raise Reject("invalid_date") from None
    check(re.fullmatch(PATTERNS[m["date_format"]], s), "invalid_date")
    try:
        local = datetime.strptime(s, FORMATS[m["date_format"]])
    except ValueError:
        raise Reject("invalid_date") from None
    z = ZoneInfo(m["timezone"])
    utc = {
        k.astimezone(timezone.utc)
        for k in (local.replace(tzinfo=z, fold=i) for i in (0, 1))
        if k.astimezone(timezone.utc).astimezone(z).replace(tzinfo=None) == local
    }
    check(len(utc) == 1, "ambiguous_or_missing_local_time")
    return utc.pop(), (
        "local_datetime" if m["date_format"] == "local_datetime" else "date_only"
    )


def normalize(row, m, account, org_tz, now, numeric_cols=()):
    c = m["columns"]
    check(all(i < len(row) for i in c.values()), "missing_column")
    get = lambda k: row[c[k]].strip() if k in c else ""
    cur = get("currency") if "currency" in c else account.currency_id
    check(cur == account.currency_id and account.currency.enabled, "currency_mismatch")
    u = account.currency.minor_units

    def number(key, signed=True):
        layout = {**m, "decimal": ".", "grouping": ""} if c[key] in numeric_cols else m
        return decimal(get(key), layout, u, signed)

    if "amount" in c:
        v = number("amount")
    else:
        debit, credit = get("debit"), get("credit")
        check(bool(debit) != bool(credit), "choose_debit_or_credit")
        v = number("credit" if credit else "debit", False) * (1 if credit else -1)
    if m["sign"] == "inverted":
        v = -v
    when, precision = instant(get("date"), m)
    check(
        when <= now
        and when.astimezone(ZoneInfo(account.opening_timezone)).date()
        >= account.opened_at,
        "outside_posting_window",
    )
    desc = " ".join(get("description").splitlines()).strip()
    check(
        0 < len(desc) <= 500 and len(get("counterparty")) <= 160, "invalid_description"
    )
    counterparty = " ".join(get("counterparty").split())
    check(len(counterparty) <= 160, "invalid_counterparty")
    ext = get("external_id")
    check(len(ext) <= 160 and all(ord(ch) >= 32 for ch in ext), "invalid_external_id")
    return {
        "amount": amount_string(v, u),
        "currency": cur,
        "effective_at": when.isoformat(),
        "description": desc,
        "counterparty": counterparty,
        "external": ext,
        "precision": precision,
        "source_zone": m["timezone"],
        "business_date": when.astimezone(ZoneInfo(org_tz)).date().isoformat(),
        "reporting_timezone": org_tz,
    }
