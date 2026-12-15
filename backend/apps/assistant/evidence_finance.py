"""Adapters over approved Stage 05–07 projections. Never a second ledger."""
from decimal import Decimal, localcontext

from apps.finance import reporting

from .evidence_catalog import LIMITS
from .evidence_scope import METRICS


def _state(reasons):
    return "unreconciled" if "VARIANCE" in reasons else "incomplete" if reasons else "complete"


def _flows(p):
    if p["scope"]["display"] == "base_flow":
        if p["base_flow"] is not None:
            yield p["scope"]["base_currency"], p["base_flow"], "base_flow", p["issues"]
    else:
        for code, row in sorted(p["native"].items()):
            reasons = sorted({x for a in p["accounts"] if a["currency"] == code for x in a.get("issues", [])})
            yield code, row, "native", reasons


def _selector(metric, *, group=None, currency=None, **keys):
    # 'currency' in immutable evidence is the NATIVE posting currency. A USD
    # base-flow fact can be supplied by EUR evidence; never exclude those rows.
    return {"period": "current", **({"metric": metric} if metric else {}), **keys,
            **({"currency": currency} if currency and group == "native" else {})}


def cash_position(cat, p):
    cat.limitations.add("NATIVE_STOCK_ONLY")
    fields = ("closing", "opening", "stock_entered", "inflows", "outflows", "net")
    for k in fields:
        for code, group in sorted(p["native"].items()):
            issues = {x for a in p["accounts"] if a["currency"] == code for x in a.get("issues", [])}
            sel = "gross_" + k if k in ("inflows", "outflows") else k
            cat.add(k, group[k], code, selector=_selector(sel, group="native", currency=code),
                    context={"group": "native", "currency": code, "basis": "recorded_native_ledger"},
                    status=_state(issues), reasons=issues)
    # Make every applicable account's own closing visible before optional detail.
    for k in fields:
        for a in p["accounts"]:
            issues = a.get("issues", []) if a.get("applicable_from") else ["ACCOUNT_NOT_APPLICABLE"]
            sel = "gross_" + k if k in ("inflows", "outflows") else k
            cat.add("account." + k, a.get(k), a["currency"], status=_state(issues), reasons=issues,
                    selector=_selector(sel, account_id=a["account_id"]),
                    context={"account_id": a["account_id"], "currency": a["currency"], "group": "native",
                             "basis": "recorded_native_ledger"},
                    label=a.get("name"))


def cash_flow(cat, p):
    for code, row, grp, reasons in _flows(p):
        data = {k: row.get(k) for k in ("inflows", "outflows", "net", "internal_net")}
        data.update({"external_" + k: v for k, v in row["external_known"].items()})
        data.update({"nature." + k: v for k, v in row["nature"].items()})
        if grp == "base_flow":
            data["translation_effect"] = row.get("translation_effect")
        for k, v in data.items():
            sel = {"inflows": "gross_inflows", "outflows": "gross_outflows",
                   "external_net": "external_known"}.get(k, k)
            cat.add(k, v, code, selector=_selector(sel, group=grp, currency=code),
                    context={"group": grp, "currency": code}, status=_state(reasons), reasons=reasons)
    cat.limitations.add("ONLY_POSTED_CASH")


def operating(cat, p):
    cat.limitations.add("CASH_BASIS_NOT_ACCRUAL")
    for code, row, grp, reasons in _flows(p):
        op = row["operating_known"]
        for k in ("revenue", "expense", "surplus", "margin_percent"):
            why = list(reasons)
            if k == "margin_percent" and op[k] is None and not why:
                why.append("NONPOSITIVE_REVENUE" if op["revenue"] is not None and Decimal(op["revenue"]) <= 0
                           else "INSUFFICIENT_OPERATING_EVIDENCE")
            cat.add(k, op[k], "percent" if k == "margin_percent" else code,
                    selector=_selector(k, group=grp, currency=code), reasons=why, status=_state(reasons),
                    context={"group": grp, "currency": code})


def comparison(cat, p, scope):
    prev = p.get("comparison")
    if not prev:
        cat.limitations.add("COMPARISON_NOT_IN_CAPTURE")
        return
    s = p["scope"]
    dims = ("from", "to_exclusive", "start", "end_exclusive")
    ranges = [{k: src.get(k) for k in dims} for src in (s, prev)]
    current_status, prior_status = p["status"], prev["status"]
    compare_reasons = sorted(set(p["issues"]) | set(prev["issues"]))
    cat.scope["comparison_scopes"] = [
        {**r, "period": period, "known_at": s["known_at"], "status": state, "reason_codes": rs}
        for r, period, state, rs in zip(ranges, ("current", "previous"), (current_status, prior_status),
                                        (p["issues"], prev["issues"]), strict=True)
    ]
    base = s["display"] == "base_flow"
    groups = [s["base_currency"]] if base else sorted(set(p["native"]) | set(prev["native"]))
    for code in groups:
        cur = p["base_flow"] if base else p["native"].get(code)
        past = prev["base_flow"] if base else prev["native"].get(code)
        if base:
            deltas = prev.get("delta", {})
        elif cur and past:
            # Reuse Stage 06 Decimal/half-even and denominator policy; never JS/LLM arithmetic.
            with localcontext() as ctx:
                ctx.prec = 90
                deltas = reporting._deltas({"base_flow": cur, "status": current_status},
                                            {"base_flow": past, "status": prior_status}, cur["minor_units"])
                # Earlier-period native summaries precede rendering precision metadata;
                # use the current ISO group's exact native exponent.
        else:
            deltas = {}
        for name in ([scope["metric"]] if scope.get("metric") else METRICS):
            ctx = {"group": "base_flow" if base else "native", "currency": code}
            vals = []
            for side, flow, status, issues, r in zip(("current", "previous"), (cur, past),
                    (current_status, prior_status), (p["issues"], prev["issues"]), ranges, strict=True):
                v = None if flow is None else (flow["net"] if name == "net" else flow["operating_known"][name])
                vals.append(v)
                sel = _selector(name, group=ctx["group"], currency=code, period=side)
                cat.add(side + "." + name, v, code, status=status, reasons=issues,
                        selector=sel, context={**ctx, **r, "period": side})
            d = deltas.get(name, {})
            reason = d.get("reason") or (None if d else "COMPARISON_UNAVAILABLE")
            for prefix, key, unit in (("change.", "amount", code), ("percent_change.", "percent", "percent")):
                why = compare_reasons + ([reason] if reason and d.get(key) is None else [])
                status = _state(compare_reasons) if compare_reasons else (
                    "complete" if d.get(key) is not None else "incomplete")
                cat.add(prefix + name, d.get(key), unit, context={**ctx, "period": "comparison"},
                        selector={"metric": name, **({"currency": code} if not base else {})},
                        status=status, reasons=why)
    if not groups:
        cat.limitations.add("COMPARISON_UNAVAILABLE")


def category(cat, p, scope):
    group = p["scope"]["display"]
    specified = scope.get("category_id")
    rows = [r for r in p["categories"] if r["group"] == group
            and (not specified or r["category_id"] == specified)]
    if not rows:
        cat.limitations.add("NO_APPROVED_CATEGORY_IN_SCOPE")
        cat.status = "unreconciled" if cat.status == "unreconciled" else "incomplete"
        cat.reasons = sorted(set(cat.reasons) | {"NO_APPROVED_CATEGORY_IN_SCOPE"})
    cat.limitations.add("NO_RANK_ACROSS_CURRENCIES")
    for r in rows:
        sel = _selector(None, group=group, currency=r["currency"], kind=r["kind"],
                        category_id=r["category_id"] or "uncategorized")
        ctx = {"group": group, "currency": r["currency"], "category_id": r["category_id"],
               "category_kind": r["kind"], "category_revision": r["revision"]}
        for metric, val, unit in (("category.signed_amount", r["signed_amount"], r["currency"]),
                                  ("category.posting_count", r["posting_count"], "count"),
                                  ("category.missing_count", r["missing_count"], "count")):
            cat.add(metric, val, unit, context=ctx, selector=sel, label=r.get("name") or "Uncategorized")


def commitments(cat, p):
    cat.limitations.update(("REGISTER_NOT_CERTIFIED_COMPLETE", "COMMITMENT_IS_NOT_CASH"))
    o = p["obligations"]
    if not o:
        cat.limitations.add("COMMITMENTS_NOT_IN_CAPTURE")
        return
    def context(g):
        return {"currency": g["currency"], "direction": g["direction"], "account_scope": "organization", "as_of": o["as_of"]}

    for k in ("outstanding_amount", "overdue_amount", "face_amount", "settled_amount",
              "cancelled_face_amount", "upcoming_amount"):
        for group in o["groups"]:
            code, direction = group["currency"], group["direction"]
            ctx = context(group)
            cat.add(k, group[k], code, selector=_selector(k, group="native", currency=code, direction=direction),
                    context=ctx)
    cells = [(g, b) for g in o["groups"] for b in g["aging"]]
    # Positive cells across every native direction precede zero-valued bands.
    for group, band in sorted(cells, key=lambda pair: pair[1]["count"] == 0):
        code, direction = group["currency"], group["direction"]
        ctx = context(group)
        k = "aging." + band["band"]
        sel = _selector(k, group="native", currency=code, direction=direction, aging_band=band["band"])
        cat.add(k, band["amount"], code, selector=sel, context={**ctx, "aging_band": band["band"]})
        cat.add(k + ".count", band["count"], "count", selector=sel,
                context={**ctx, "aging_band": band["band"]})


def quality(cat, p, *, reconcile):
    for a in p["accounts"]:
        ctx = {"account_id": a["account_id"], "currency": a["currency"], "group": "native"}
        code = a["currency"]
        check, coverage = a.get("check") or {}, a.get("coverage_detail") or {}
        issues = a.get("issues", []) if a.get("applicable_from") else ["ACCOUNT_NOT_APPLICABLE"]
        state = _state(issues)
        if reconcile:
            cat.limitations.add("VARIANCE_IS_NOT_A_POSTING")
            # Stale check's observed/variance belong to that old check. Never relabel
            # the stored mismatch as the variance against today's expected closing.
            stale = check.get("stale", False)
            for k, value, unit in (
                ("expected_closing", a.get("closing"), code),
                ("observed_closing", check.get("observed_closing"), code),
                ("variance", None if stale else check.get("variance"), code),
                ("coverage", coverage.get("state"), "state"),
                ("review_state", check.get("status"), "state"),
            ):
                cat.add(k, value, unit, context={**ctx, "check_id": check.get("id"),
                                "basis": "recorded_native_ledger" if k == "expected_closing" else "saved_check"},
                        selector=_selector("closing" if k == "expected_closing" else "reconciliation", account_id=a["account_id"]),
                        status=state, reasons=issues, kind="observed")
        else:
            for issue in sorted(issues):
                n = a.get("affected_postings", {}).get(issue)
                # The engine distinguishes account-level findings with no posting
                # count from zero affected postings. Never manufacture a count.
                cat.add("affected_postings", n, "count", context={**ctx, "issue": issue},
                        selector=_selector(None, account_id=a["account_id"]), reasons=[issue], status=state,
                        kind="observed")
            if coverage:
                codes = sorted(set(issues) | set(coverage.get("reason_codes", [])))
                sel = _selector("coverage", account_id=a["account_id"])
                cat.add("coverage.gap_count", coverage["gap_count"], "count", context=ctx,
                        selector=sel, reasons=codes, status=state, kind="observed")
                for i, gap in enumerate(coverage.get("gaps", []), start=1):
                    for label, field in (("start", "period_start"), ("end_exclusive", "period_end")):
                        cat.add("coverage.gap_" + label, gap[field], "datetime",
                                context={**ctx, "gap_number": i, "check_id": check.get("id")},
                                selector=sel, reasons=codes, status=state, kind="observed")
    if not p["accounts"] or not p["issues"]:
        cat.add("report.issue_count", len(p["issues"]), "count", selector={}, kind="observed")


def fx_details(cat, p, examples, requested):
    b = p["base_flow"]
    base = p["scope"]["base_currency"]
    cat.limitations.update(("FROZEN_POSTING_FX_ONLY", "NATIVE_STOCK_ONLY"))
    if b:
        for metric, key, unit in (("fx.known_net", "net", base), ("fx.missing_count", "missing_count", "count"),
                                  ("fx.known_count", "known_count", "count")):
            cat.add(metric, b[key], unit, selector=_selector("valuation"), context={"group": "base_flow", "currency": base})
    if not requested:
        cat.limitations.add("FX_EXAMPLES_BOUNDED")
    for position, row in examples:
        val = row.get("valuation") or {}
        ncode = row["currency"]
        ctx = {"transaction_id": row["transaction_id"], "account_id": row["account_id"], "currency": ncode,
               "native_currency": ncode, "base_currency": base, "rate_direction": "base_per_native",
               "valuation_revision": val.get("revision"), "valuation_kind": val.get("kind")}
        rs = row.get("issues", [])
        for metric, value, unit in (("posting.native_amount", row["native_amount"], ncode),
                                   ("posting.base_amount", row["base_amount"], base),
                                   ("fx.rate", val.get("rate"), "rate"),
                                   ("fx.rate_date", val.get("rate_on"), "date"),
                                   ("fx.posting_business_date", val.get("business_date"), "date"),
                                   ("fx.rate_method", val.get("method"), "state"),
                                   ("fx.rate_source", val.get("kind"), "state"),
                                   ("fx.valuation_revision", val.get("revision"), "count")):
            cat.add(metric, value, unit, selector=_selector("valuation", transaction_id=row["transaction_id"]),
                    reasons=rs, status=_state(rs), kind="observed", context=ctx, position=position)
        if val.get("public_reference_provider"):
            cat.add("fx.public_reference_provider", val["public_reference_provider"], "state",
                    selector=_selector("valuation", transaction_id=row["transaction_id"]), reasons=rs,
                    status=_state(rs), kind="observed", context=ctx, position=position)
        if requested:
            cat.add("posting.classification_revision", row["classification_revision"], "count",
                    selector=_selector("valuation", transaction_id=requested), reasons=rs, status=_state(rs),
                    kind="observed", context=ctx, position=position)
            for c in row["components"]:
                for suffix, value, unit in (("kind", c["kind"], "state"), ("nature", c["nature"], "state"),
                        ("native_amount", c["native_amount"], ncode), ("base_amount", c["base_amount"], base)):
                    cat.add("posting.component." + suffix, value, unit,
                            selector=_selector(None, transaction_id=requested, kind=c["kind"]),
                            reasons=rs, status=_state(rs), kind="observed",
                            context={**ctx, "component_no": c["component_no"]}, position=position)


def attention_cards(cat, p):
    # Counts are over the WHOLE authorized projection, never its recent-activity or register preview.
    for issue in p["issues"]:
        affected = [a for a in p["accounts"] if issue in a.get("issues", [])]
        if not affected:
            continue
        hits = [a.get("affected_postings", {}).get(issue) for a in affected]
        all_counted = all(x is not None for x in hits)
        # Counts for a single issue are disjoint by account (one posting, one account).
        value = sum(hits) if all_counted else len(affected)
        metric = "affected_postings" if all_counted else "affected_accounts"
        key = cat.add(metric, value, "count", reasons=[issue], context={"issue": issue},
                      selector=_selector(None), kind="observed")
        cat.card(issue, key, {"operator": "at_least", "count": "1"})
    for a in p["accounts"]:
        ck = a.get("check") or {}
        if "VARIANCE" in a.get("issues", []) and ck.get("variance") is not None and not ck.get("stale"):
            v = ck["variance"]
            k = cat.add("variance", v, a["currency"], selector=_selector("reconciliation", account_id=a["account_id"]),
                        context={"account_id": a["account_id"], "check_id": ck.get("id")},
                        reasons=["VARIANCE"], status="unreconciled", kind="observed")
            cat.card("SIGNED_VARIANCE", k, {"operator": "not_equal", "amount": "0", "currency": a["currency"]})
    o = p.get("obligations") or {}
    for g in o.get("groups", []):
        if Decimal(g["overdue_amount"]) <= 0:
            continue
        ctx = {"currency": g["currency"], "direction": g["direction"], "as_of": o["as_of"],
               "account_scope": "organization"}
        key = cat.add("overdue_amount", g["overdue_amount"], g["currency"], context=ctx,
                      selector=_selector("overdue_amount", group="native", currency=g["currency"],
                                         direction=g["direction"]), status="complete", reasons=[])
        cat.card("OVERDUE_REGISTERED", key, {"operator": "greater_than", "amount": "0", "currency": g["currency"]})
    prev = p.get("comparison") or {}
    if p["status"] != "complete" or prev.get("status") != "complete":
        cat.limitations.add("COMPARATIVE_ATTENTION_REQUIRES_COMPLETE_PERIODS")
        return
    for metric in ("net", "expense"):
        d = prev.get("delta", {}).get(metric, {})
        if d.get("amount") is None or d.get("percent") is None:
            continue
        if Decimal(d["amount"]).copy_abs() >= Decimal(LIMITS["absolute_base_major"]) and Decimal(d["percent"]).copy_abs() >= Decimal(LIMITS["relative_percent"]):
            ctx = {"period": "comparison", "group": "base_flow", "currency": p["scope"]["base_currency"],
                   "previous_from": prev["from"], "previous_to_exclusive": prev["to_exclusive"]}
            key = cat.add("change." + metric, d["amount"], p["scope"]["base_currency"], context=ctx,
                          selector={"metric": metric}, status="complete", reasons=[])
            def side(report, interval):
                flow = report["base_flow"]
                val = flow["net"] if metric == "net" else flow["operating_known"][metric]
                return {**{k: interval[k] for k in ("from", "to_exclusive", "start", "end_exclusive")},
                        "value": val, "status": report["status"], "reason_codes": report["issues"],
                        "known_at": p["scope"]["known_at"]}
            cat.card("COMPARABLE_CHANGE", key, {"operator": "both_absolute_at_least", **LIMITS,
                     "currency": p["scope"]["base_currency"]}, {"observed_percent": d["percent"],
                     "comparison": {"current": side(p, p["scope"]), "previous": side(prev, prev)}})
