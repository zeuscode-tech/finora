"""Deterministic projection. Preview has no authority to post."""

from collections import Counter, defaultdict
from datetime import datetime, time, timedelta
from decimal import Decimal, localcontext
import uuid
from django.utils import timezone
from apps.accounts.money import amount_string
from apps.finance.services import digest
from apps.fx.services import reference
from .normalization import normalize
from .parser import Reject, check, ROWS
from .models import TransactionSource, Transaction


def build(batch, m, table, decisions):
    from zoneinfo import ZoneInfo

    a, o = batch.account, batch.organization
    rows = table["rows"]
    indices = [i for i, (coord, v) in enumerate(rows) if coord == m["header"]]
    check(indices and rows[indices[0]][1], "header_not_found")
    start = indices[0]
    header = rows[start][1]
    check(max(m["columns"].values()) < len(header), "missing_header_column")
    if batch.format == "xlsx" and len(table["sheets"]) > 1:
        check(m["sheet"] == table["sheet"], "select_worksheet")
    check(len(rows) - start - 1 <= ROWS, "row_limit")
    attempts = []
    verified = defaultdict(list)
    similar = defaultdict(list)
    now = timezone.now()
    advisory = {}

    def fx_hint(currency, day):
        if currency == o.base_currency_id:
            return "identity"
        key = (currency, day)
        if key not in advisory:
            quote = reference(
                currency, o.base_currency_id, datetime.fromisoformat(day).date(), now
            )
            advisory[key] = "historical_reference" if quote else "missing_review"
        return advisory[key]

    for coord, cells in rows[start + 1 :]:
        r = {
            "coordinate": coord,
            "sheet": table["sheet"],
            "row_hash": digest(cells),
            "event_id": None,
            "fact_hash": "",
            "decision": "invalid",
            "reason_code": "",
            "evidence": {},
            "decision_digest": "",
        }
        attempts.append((r, cells))
        if not any(c.strip() for c in cells) or cells == header:
            r.update(decision="ignored", reason_code="empty_or_repeated_header")
            continue
        try:
            if "row_type" in m["columns"]:
                ci = m["columns"]["row_type"]
                check(ci < len(cells), "missing_column")
                tag = cells[ci].strip().casefold()
                if tag in (
                    "opening",
                    "closing",
                    "balance",
                    "total",
                    "subtotal",
                    "header",
                ):
                    r.update(decision="ignored", reason_code="nonmovement")
                    continue
                check(tag in ("movement", "transaction"), "unknown_row_type")
            # Exclude explicit non-movement labels on conservative default layouts.
            di = m["columns"]["description"]
            if di < len(cells) and cells[di].strip().casefold() in (
                "opening balance",
                "closing balance",
                "balance brought forward",
                "total",
                "subtotal",
            ):
                r.update(decision="ignored", reason_code="nonmovement")
                continue
            check(len(cells) == len(header), "inconsistent_columns")
            v = normalize(
                cells,
                m,
                a,
                o.timezone,
                now,
                table.get("numeric", {}).get(str(coord), []),
            )
            ext = v.pop("external")
            signature = digest(
                [
                    v[k]
                    for k in (
                        "amount",
                        "currency",
                        "effective_at",
                        "description",
                        "counterparty",
                    )
                ]
            )
            token = bool(m["scheme"] and ext)
            event = uuid.uuid5(
                a.id,
                (
                    digest(["statement-id", m["scheme"], ext])
                    if token
                    else digest(["statement-row", batch.sha256, table["sheet"], coord])
                ),
            )
            v["trusted_identity"] = token
            v["fx"] = fx_hint(v["currency"], v["business_date"])
            r.update(decision="ready", fact_hash=signature, event_id=event, evidence=v)
            if token:
                verified[event].append(r)
            else:
                similar[signature].append(r)
        except Reject as exc:
            r["reason_code"] = str(exc)
    existing = {
        s.event_id: s
        for s in TransactionSource.objects.filter(
            organization=o, account=a, event_id__in=list(verified)
        ).select_related("movement")
    }
    for event, group in verified.items():
        src = existing.get(event)
        allfacts = {r["fact_hash"] for r in group}
        for idx, r in enumerate(group):
            if len(allfacts) > 1 or (
                src
                and (
                    src.payload_digest != r["fact_hash"]
                    or src.source_type != "statement"
                    or src.movement.status != "posted"
                )
            ):
                r.update(decision="conflict", reason_code="identity_conflict")
            elif src or idx:
                r.update(decision="duplicate", reason_code="exact_id")
                if src:
                    r["evidence"]["target_id"] = str(src.movement.pk)
                else:
                    r["evidence"]["target_row"] = group[0]["coordinate"]
    trusted_sigs = Counter(
        r["fact_hash"] for r, _ in attempts if r["evidence"].get("trusted_identity")
    )
    used = set()
    for signature, group in similar.items():
        first = group[0]["evidence"]
        when = datetime.fromisoformat(first["effective_at"])
        qs = Transaction.objects.filter(
            organization=o,
            account=a,
            amount=Decimal(first["amount"]),
            description=first["description"],
            counterparty=first["counterparty"] or None,
            reverses__isnull=True,
        )
        if first["precision"] == "date_only":
            zone = ZoneInfo(first["source_zone"])
            day = when.astimezone(zone).date()
            qs = qs.filter(
                effective_at__gte=datetime.combine(day, time.min, zone),
                effective_at__lt=datetime.combine(
                    day + timedelta(days=1), time.min, zone
                ),
            )
        else:
            qs = qs.filter(effective_at=when)
        matches = list(qs.order_by("id").values_list("id", flat=True)[:21])
        peers = trusted_sigs[signature]
        for r in group:
            if not matches and len(group) == 1 and not peers:
                continue
            rowkey = str(r["coordinate"])
            decision = decisions.get(rowkey)
            r["evidence"]["candidates"] = [str(x) for x in matches[:20]]
            if not decision:
                r.update(decision="possible", reason_code="similar_events")
                continue
            check(
                isinstance(decision, dict)
                and set(decision) <= {"action", "reason", "target_id"}
                and isinstance(decision.get("reason"), str)
                and 5 <= len(decision["reason"].strip()) <= 300,
                "review_reason_required",
            )
            used.add(rowkey)
            r["decision_digest"] = digest(decision)
            if decision.get("action") == "distinct":
                r["reason_code"] = "reviewed_distinct"
            elif (
                decision.get("action") == "skip"
                and decision.get("target_id") in r["evidence"]["candidates"]
            ):
                r.update(decision="duplicate", reason_code="reviewed_skip")
                r["evidence"]["target_id"] = decision["target_id"]
            else:
                raise Reject("review_target_invalid")
    check(set(decisions) == used, "obsolete_review_decision")
    counts = Counter(r["decision"] for r, _ in attempts)
    with localcontext() as ctx:
        ctx.prec = 50
        total = sum(
            (
                Decimal(r["evidence"]["amount"])
                for r, _ in attempts
                if r["decision"] == "ready"
            ),
            Decimal(0),
        )
    summary = {
        "ready": counts["ready"],
        "duplicate": counts["duplicate"],
        "blocked": counts["conflict"] + counts["invalid"],
        "possible": counts["possible"],
        "ignored": counts["ignored"],
        "detected": len(attempts) - counts["ignored"],
        "net": amount_string(total, a.currency.minor_units),
        "currency": a.currency_id,
    }
    return attempts, summary
