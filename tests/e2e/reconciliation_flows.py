"""Twelve independent acceptance journeys on the isolated, production-built test stack.

Only synthetic sources and real authenticated endpoints; no intercepted successes.
Diagnostics are deliberately limited to case names, local source lines and error
classes. Credentials, response bodies, statement data and auth traces never ship.
"""

import json
import os
import re
import traceback
from pathlib import Path
from urllib.parse import quote

from foundation_support import (
    BASE,
    PASSWORD,
    SCREENSHOTS,
    accept,
    company,
    invite,
    register,
)
from fx_flows import edit, open_tx
from import_flows import CANON, HDR, confirm, ledger, poll, preview, upload
from obligation_flows import attach, classify, create, release, source
from playwright.sync_api import expect, sync_playwright
from relationship_flows import acct, api, loan, matching, principal, record, refund
from transaction_flows import button, loc

START, END = "2024-04-01", "2024-04-05"
ROUTE = "reconciliations"
CASE = "setup"
CASES = []


def start(case):
    global CASE
    CASE = case


def passed():
    assert CASE not in CASES
    CASES.append(CASE)
    print(f"RECONCILIATION FLOW {len(CASES)} passed: {CASE}", flush=True)


def shot(p, name):
    modal = p.get_by_role("dialog").count() > 0
    previous = p.viewport_size
    for width in (1440, 1280, 768, 390):
        p.set_viewport_size({"width": width, "height": 844 if width == 390 else 900})
        assert p.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
        assert not p.locator(
            ".rec-number, .rec-page dd, .rec-page .btn, .rec-page .rec-money, .rec-page .rec-badge"
        ).evaluate_all(
            "(nodes)=>nodes.some(e=>e.getClientRects().length&&e.clientWidth&&e.scrollWidth>e.clientWidth+2)"
        )
        p.screenshot(
            path=str(SCREENSHOTS / f"reconciliation-{name}-{width}.png"),
            full_page=not modal,
            animations="disabled",
        )
    p.set_viewport_size(previous)


def field(p, name):
    return p.get_by_label(name, exact=True)


def data(p, org, row):
    return api(p, org, ROUTE + "/" + row["id"])


def saved(p, org, row):
    loc(p, org, "reconciliation/" + row["id"])
    expect(p.get_by_test_id("rec-expected")).to_be_visible(timeout=15000)
    expect(field(p, "Evidence type")).to_be_visible()


def review_range(p, account, left=START, right=END):
    field(p, "Financial account").select_option(account["id"])
    field(p, "Start (inclusive)").fill(left)
    field(p, "End (exclusive)").fill(right)
    button(p, "Review period").click()
    expect(p.get_by_test_id("rec-expected")).to_be_visible(timeout=15000)
    expect(button(p, "Declare coverage")).to_be_visible(timeout=15000)


def begin(p, org, account, left=START, right=END):
    loc(p, org, "reconciliation?new=1")
    review_range(p, account, left, right)


def submit(p, suffix, *, expected=201, keyboard=False, picture=None):
    dlg = p.get_by_role("dialog")
    expect(dlg).to_be_visible()
    if keyboard:
        if suffix == "/review":
            dlg.get_by_role("button", name="Confirm", exact=True).focus()
            p.keyboard.press("Shift+Tab")
            summary = dlg.locator("summary").filter(has_text="Exact cutoffs")
            expect(summary).to_be_focused()
            p.keyboard.press("Enter")
            expect(
                dlg.get_by_text("Closing observation as of", exact=False)
            ).to_be_visible()
            p.keyboard.press("Enter")
        for key in ("Tab", "Tab", "Shift+Tab"):
            p.keyboard.press(key)
            assert dlg.evaluate("d => d.contains(document.activeElement)")
    if picture:
        shot(p, picture)
    with p.expect_response(
        lambda res: res.url.endswith(suffix) and res.request.method == "POST",
        timeout=20000,
    ) as req:
        dlg.get_by_role("button", name="Confirm", exact=True).click()
    assert req.value.status == expected
    expect(dlg).to_have_count(0)
    return req.value.json()


def declared(p, *, batch=None, invalid=False, correction=False, capture=False):
    action = "Correct declaration" if correction else "Declare coverage"
    button(p, action).click()
    if not correction:
        field(p, "Coverage source").select_option("statement" if batch else "manual")
        if batch:
            field(p, "Statement batch").select_option(batch)
        field(p, "Source reference").fill("Reviewed synthetic April evidence")
    if invalid:
        field(p, "Why excluded rows are not movements").fill(
            "Synthetic invalid footer reviewed against original; no cash event."
        )
    field(p, "Coverage reason").fill(
        "Rechecked all daily source records."
        if correction
        else "Reviewed all source days and entries."
    )
    p.get_by_label("I reviewed this account").check()
    if capture:
        shot(p, "coverage")
    button(p, "Review coverage").click()
    result = submit(p, "/reconciliations/coverage")
    assert result["id"]
    expect(p.get_by_text("Coverage decision saved.", exact=False)).to_be_visible()
    expect(button(p, "Declare coverage")).to_be_visible(timeout=15000)
    return result


def prepare_observation(p, amount, *, code="USD", mode="manual"):
    field(p, "Observation source").select_option(mode)
    if mode != "none":
        if mode in {"manual", "correct"}:
            field(p, f"Observed closing ({code})").fill(amount)
        field(
            p,
            "Source and correction reason"
            if mode == "correct"
            else "Source and reason",
        ).fill("Reviewed synthetic closing advice and date.")
        p.get_by_label("I checked the source balance").check()
    button(p, "Review check").click()
    expect(p.get_by_role("dialog")).to_be_visible()


def finish(p, row):
    p.wait_for_url("**/reconciliation/" + row["id"])
    expect(p.get_by_test_id("rec-expected")).to_be_visible(timeout=15000)
    expect(field(p, "Evidence type")).to_be_visible()
    return row


def observe(p, amount=None, *, code="USD", mode="manual"):
    prepare_observation(p, amount, mode=mode, code=code)
    return finish(p, submit(p, "/reconciliations"))


def approve(p, *, capture=False):
    field(p, "Review reason").fill(
        "Reviewed period, source coverage and independent balance."
    )
    button(p, "Review reconciliation").click()
    row = finish(
        p, submit(p, "/review", keyboard=True, picture="review" if capture else None)
    )
    assert row["reviewed"] and row["status"] == "reconciled" and not row["stale"]
    expect(p.locator(".rec-badge.rec-ok")).to_have_text("Reconciled")
    return row


def check_owner(p, org):
    start("owner-saved-observation-and-explicit-review")
    bank = acct(p, org, "Operating bank", opening="1000")
    record(p, org, bank, "200", "Synthetic revenue", "operating_revenue")
    record(p, org, bank, "-80", "Synthetic expense", "operating_expense")
    snapshot = api(
        p,
        org,
        "accounts/" + bank["id"] + "/balance-snapshots",
        {
            "amount": "1120",
            "source_kind": "manual",
            "as_of": "2024-04-04T23:59:59.999999Z",
        },
    )
    loc(p, org, "accounts/" + bank["id"])
    p.get_by_role("link", name="Reconcile account", exact=True).click()
    expect(field(p, "Financial account")).to_have_value(bank["id"])
    review_range(p, bank)
    expect(p.get_by_test_id("rec-expected")).to_have_text("USD 1,120.00")
    declared(p, capture=True)
    preliminary = observe(p, mode="select")
    assert preliminary["snapshot_id"] == snapshot["id"]
    assert (
        preliminary["coverage"] == "attested" and preliminary["status"] == "incomplete"
    )
    complete = approve(p, capture=True)
    assert complete["previous_id"] == preliminary["id"]
    p.reload()
    expect(p.get_by_test_id("rec-variance")).to_have_text("USD 0.00", timeout=15000)
    expect(p.locator(".rec-badge.rec-ok")).to_have_text("Reconciled")
    expect(
        p.get_by_role("link", name="Source transaction", exact=True).first
    ).to_be_visible()
    assert data(p, org, complete)["fingerprint"] == complete["fingerprint"]
    assert ledger(p, org, bank) == "1120.00"
    shot(p, "matched")
    passed()
    return bank, complete


def check_editor(p, ed, org):
    start("editor-manual-match-no-coverage")
    bank = acct(p, org, "Studio receipts")
    record(p, org, bank, "40", "Synthetic deposit", "operating_revenue")
    begin(ed, org, bank)
    row = observe(ed, "40")
    assert (row["arithmetic"], row["coverage"], row["status"]) == (
        "matched",
        "not_assessed",
        "incomplete",
    )
    expect(
        ed.get_by_text("Balance matched, but coverage is incomplete.", exact=False)
    ).to_be_visible()
    expect(button(ed, "Review reconciliation")).to_have_count(0)
    expect(ed.locator(".rec-ok")).to_have_count(0)
    shot(ed, "incomplete")
    passed()


def variance(p, org):
    start("variance-investigation-no-adjustment")
    bank = acct(p, org, "Variance example", opening="1000")
    record(p, org, bank, "200", "Independent receipt", "operating_revenue")
    record(p, org, bank, "-80", "Independent expense", "operating_expense")
    begin(p, org, bank)
    row = observe(p, "1100")
    assert row["variance"] == "-20.00" and row["status"] == "unreconciled"
    expect(p.get_by_test_id("rec-variance")).to_have_text("−USD 20.00")
    expect(p.get_by_text("Observed below ledger", exact=True)).to_be_visible()
    expect(p.get_by_text("Investigate the difference", exact=True)).to_be_visible()
    expect(p.get_by_role("link", name="Source transaction", exact=True)).to_have_count(
        2
    )
    shot(p, "variance")
    p.get_by_role("link", name="Source transaction", exact=True).first.click()
    expect(p.get_by_role("heading", name="Source evidence", exact=True)).to_be_visible()
    assert ledger(p, org, bank) == "1120.00" and data(p, org, row)["posting_count"] == 2
    passed()


def missing(p, org):
    start("missing-closing-followed-by-genuine-zero")
    drawer = acct(p, org, "Quiet cash drawer", "cash")
    begin(p, org, drawer)
    first = observe(p, mode="none")
    assert (
        first["status"] == "incomplete"
        and first["observed_closing"] is None
        and first["variance"] is None
    )
    expect(p.get_by_test_id("rec-variance")).to_have_text("—")
    p.get_by_role("link", name="Start fresh check").click()
    button(p, "Review period").click()
    declared(p)
    second = observe(p, "0")
    assert second["previous_id"] == first["id"] and second["posting_count"] == 0
    assert second["observed_closing"] == second["variance"] == "0.00"
    expect(p.get_by_test_id("rec-observed")).to_have_text("USD 0.00")
    approve(p)
    assert data(p, org, first)["variance"] is None
    passed()


def exclusion(p, org):
    start("invalid-row-gap-reasoned-coverage-and-correction")
    bank = acct(p, org, "Evidence gap bank")
    batch = upload(
        p, org, bank, HDR + b"2024-04-02,Sale,10,G1\n2024-04-04,End-of-file,invalid,G2"
    )
    assert preview(p, org, batch)["counts"]["blocked"] == 1
    assert confirm(p, org, batch, excluded=True)["counts"]["posted"] == 1
    begin(p, org, bank)
    expect(
        p.get_by_text("Excluded rows need a documented resolution.", exact=True)
    ).to_be_visible()
    first = observe(p, "10")
    assert first["coverage"] == "partial" and first["status"] == "incomplete"
    assert first["coverage_summary"]["gap_count"] > 0
    begin(p, org, bank)
    d1 = declared(p, batch=batch, invalid=True)
    expect(p.get_by_text("Excluded rows reviewed", exact=True)).to_be_visible()
    d2 = declared(p, batch=batch, invalid=True, correction=True)
    assert d1["id"] != d2["id"]
    second = observe(p, mode="select")
    assert second["coverage"] == "attested"
    assert second["coverage_summary"]["declarations"][0]["supersedes_id"] == d1["id"]
    approve(p)
    assert ledger(p, org, bank) == "10.00"
    passed()


def stale(p, org, bank, complete):
    start("backdated-posting-retained-history-and-fresh-check")
    record(p, org, bank, "30", "Late synthetic entry", "operating_revenue", day="02")
    saved(p, org, complete)
    expect(p.get_by_text("Historical check.", exact=False)).to_be_visible()
    expect(p.get_by_test_id("rec-expected")).to_have_text("USD 1,120.00")
    expect(p.locator(".rec-ok")).to_have_count(0)
    old = data(p, org, complete)
    assert old["stale"] and old["fingerprint"] == complete["fingerprint"]
    shot(p, "stale")
    p.get_by_role("link", name="Start fresh check").click()
    button(p, "Review period").click()
    expect(p.get_by_test_id("rec-expected")).to_have_text("USD 1,150.00")
    fresh = observe(p, mode="select")
    assert fresh["variance"] == "-30.00" and fresh["previous_id"] == old["id"]
    assert fresh["coverage"] != "attested"
    p.get_by_role("link", name="Check history", exact=True).click()
    expect(p.locator(".rec-list .rec-row")).to_have_count(3)
    shot(p, "history")
    passed()


def switching(p):
    start("switch-account-native-currency-and-business-midnight")
    p.goto(BASE + "/onboarding")
    field(p, "Company name").fill("Sample calendar boundary")
    field(p, "IANA timezone").fill("Asia/Bishkek")
    button(p, "Create company").click()
    p.wait_for_url(re.compile(r"/o/[0-9a-f-]+/overview$"))
    org = p.url.split("/o/")[1].split("/")[0]
    first = acct(p, org, "Calendar USD", opening="15")
    second = acct(p, org, "Calendar JPY", ccy="JPY", opening="11")
    for instant, amount in [
        ("2024-03-31T18:00:00Z", "10"),
        ("2024-04-01T18:00:00Z", "20"),
    ]:
        api(
            p,
            org,
            "transactions",
            {
                "account_id": first["id"],
                "currency": "USD",
                "description": "Synthetic calendar boundary",
                "effective_at": instant,
                "amount": amount,
            },
        )
    begin(p, org, first, START, "2024-04-02")
    expect(p.get_by_test_id("rec-expected")).to_have_text("USD 25.00")
    expect(p.get_by_text("End excluded · Asia/Bishkek", exact=True)).to_be_visible()
    field(p, "Observation source").select_option("manual")
    field(p, "Observed closing (USD)").fill("25")
    field(p, "Financial account").select_option(second["id"])
    expect(p.get_by_test_id("rec-expected")).to_have_count(0)
    button(p, "Review period").click()
    expect(p.get_by_test_id("rec-expected")).to_have_text("JPY 11")
    expect(field(p, "Observation source")).to_have_value("")
    expect(field(p, "Observed closing (USD)")).to_have_count(0)
    review_range(p, first, "2024-04-02", "2024-04-03")
    expect(p.get_by_test_id("rec-expected")).to_have_text("USD 45.00")
    row = observe(p, "45")
    assert (row["opening"], row["net"], row["posting_count"]) == ("25.00", "20.00", 1)
    passed()
    return org


def euro(p, org):
    start("native-eur-versus-missing-and-resolved-fx")
    eur = acct(p, org, "Euro receipts", ccy="EUR")
    valued = record(p, org, eur, "100", "Dated EUR receipt", "operating_revenue")
    missing_fx = record(
        p, org, eur, "20", "EUR receipt without quote", "operating_revenue", day="02"
    )
    assert source(p, org, valued)["valuation"]["current"]["base_amount"] == "110.00"
    assert source(p, org, missing_fx)["valuation"]["current"]["base_amount"] is None
    begin(p, org, eur)
    declared(p)
    observe(p, "120", code="EUR")
    original = approve(p)
    expect(p.get_by_test_id("rec-expected")).to_have_text("EUR 120.00")
    assert "FX_MISSING" in original["report_reasons"]
    old = api(p, org, ROUTE + "/" + original["id"] + "/evidence?kind=posting")
    assert len(old["items"]) == 2
    shot(p, "eur")
    open_tx(p, org, missing_fx)
    dlg = edit(p, "1.20", "Synthetic dated advice to resolve missing quote")
    dlg.get_by_role("button", name="Confirm valuation").click()
    expect(dlg).to_have_count(0)
    assert source(p, org, missing_fx)["valuation"]["current"]["base_amount"] == "24.00"
    saved(p, org, original)
    renewed = data(p, org, original)
    assert renewed["report_stale"] and not renewed["stale"]
    assert renewed["fingerprint"] == original["fingerprint"]
    assert (
        old["items"]
        == api(p, org, ROUTE + "/" + original["id"] + "/evidence?kind=posting")["items"]
    )
    expect(p.get_by_text("Reporting evidence changed.", exact=False)).to_be_visible()
    begin(p, org, eur)
    refreshed = observe(p, mode="select", code="EUR")
    assert "FX_MISSING" not in refreshed["report_reasons"]
    assert refreshed["expected_closing"] == "120.00" and refreshed["variance"] == "0.00"
    passed()


def canonical(p, org):
    start("canonical-seven-postings-duplicate-exclusion-links-and-paged-evidence")
    bank = acct(p, org, "Northstar bank", opening="1000")
    cash = acct(p, org, "Northstar cash", kind="cash")
    batch = upload(p, org, bank, CANON)
    c = preview(p, org, batch)["counts"]
    assert (c["ready"], c["duplicate"], c["blocked"]) == (7, 1, 1)
    assert confirm(p, org, batch, excluded=True)["counts"]["posted"] == 7
    rows = api(p, org, "imports/" + batch + "/preview")["items"]
    assert (
        len(rows) == 9
        and len({r["transaction_id"] for r in rows if r["transaction_id"]}) == 7
    )
    tx = [source(p, org, {"id": r["transaction_id"]}) for r in rows[:7]]
    assert [r["amount"] for r in tx] == [
        "200.00",
        "-80.00",
        "300.00",
        "-100.00",
        "-55.00",
        "-20.00",
        "10.00",
    ]
    for i, kind in [
        (0, "operating_revenue"),
        (1, "operating_expense"),
        (3, "transfer"),
        (5, "refund_revenue"),
        (6, "refund_expense"),
    ]:
        classify(p, org, tx[i], kind)
    incoming = record(
        p, org, cash, "100", "Separate transfer leg", "transfer", day="02"
    )
    matching(p, org, tx[3], incoming)
    refund(p, org, tx[0], tx[5])
    refund(p, org, tx[1], tx[6], "supplier")
    principal_id = loan(p, org, "Northstar loan", "borrowed")
    principal(p, org, tx[2], principal_id, "300")
    principal(p, org, tx[4], principal_id, "-50", "-5", "operating_expense")
    loc(p, org, "loans/" + principal_id)
    expect(p.locator(".tx-total")).to_have_text("250.00 USD")
    begin(p, org, bank)
    partial = observe(p, "1255")
    assert (
        partial["inflows"],
        partial["outflows"],
        partial["net"],
        partial["variance"],
    ) == ("510.00", "255.00", "255.00", "0.00")
    assert partial["status"] == "incomplete" and partial["coverage"] == "partial"
    assert partial["posting_count"] == 7
    begin(p, org, bank)
    declared(p, batch=batch, invalid=True)
    observe(p, mode="select")
    final = approve(p)
    assert final["expected_closing"] == "1255.00"
    field(p, "Evidence type").select_option("relationship")
    expect(p.get_by_role("list", name="Recorded links").first).to_be_visible()
    links_page = api(
        p, org, f"{ROUTE}/{final['id']}/evidence?kind=relationship&limit=50"
    )
    assert all(r["amount"] is None and r["transaction_id"] for r in links_page["items"])
    assert {"transfer", "refund", "loan"} <= {
        e["kind"] for r in links_page["items"] for e in r["details"]["events"]
    }
    field(p, "Evidence type").select_option("posting")
    links = p.get_by_role("link", name="Source transaction", exact=True)
    expect(links).to_have_count(5)
    ids = set(links.evaluate_all("(els)=>els.map(a=>a.href.split('/').pop())"))
    button(p, "Next evidence").click()
    expect(links).to_have_count(2)
    ids.update(links.evaluate_all("(els)=>els.map(a=>a.href.split('/').pop())"))
    assert ids == {t["id"] for t in tx}
    p.get_by_role("link", name="Statement batch", exact=True).first.click()
    p.wait_for_url("**/imports/" + batch)
    begin(p, org, cash)
    declared(p)
    cash_check = observe(p, "100")
    assert (
        cash_check["opening"],
        cash_check["inflows"],
        cash_check["outflows"],
        cash_check["expected_closing"],
    ) == ("0.00", "100.00", "0.00", "100.00")
    approve(p)
    assert ledger(p, org, bank) == "1255.00" and ledger(p, org, cash) == "100.00"
    # A separate, explicitly versioned correction: never mutate the earlier comparison.
    begin(p, org, bank)
    alternate = observe(p, "1254", mode="correct")
    assert (
        alternate["variance"] == "-1.00"
        and alternate["snapshot_id"] != final["snapshot_id"]
    )
    assert data(p, org, final)["observed_closing"] == "1255.00"
    assert data(p, org, final)["stale"]
    passed()
    return final


def rollback(p, org):
    start("active-settlement-blocks-whole-rollback-then-explicit-release")
    account = acct(p, org, "Settlement bank", opening="1000")
    batch = upload(
        p,
        org,
        account,
        HDR + b"2024-04-01,Test receipt,40,R1\n2024-04-02,Other receipt,50,R2",
    )
    preview(p, org, batch)
    assert confirm(p, org, batch)["counts"]["posted"] == 2
    t = api(p, org, "imports/" + batch + "/preview")["items"][0]
    movement = classify(
        p, org, source(p, org, {"id": t["transaction_id"]}), "operating_revenue"
    )
    ob = create(p, org, "receivable", "Sample receivable", "120")
    attach(p, org, ob, movement, "40")
    begin(p, org, account)
    declared(p, batch=batch)
    observe(p, "1090")
    check = approve(p)
    before = api(p, org, "imports/" + batch)
    req = {
        "reason": "Reviewed synthetic import correction",
        "confirm": True,
        "password": PASSWORD,
    }
    api(
        p,
        org,
        "imports/" + batch + "/rollback",
        req,
        revision=before["revision"],
        expected=409,
    )
    assert ledger(p, org, account) == "1090.00"
    assert api(p, org, "imports/" + batch)["status"] == "completed"
    assert not data(p, org, check)["stale"]
    release(p, org, ob, "Release synthetic allocation before reversal")
    assert ledger(p, org, account) == "1090.00"
    current = api(p, org, "imports/" + batch)
    api(
        p,
        org,
        "imports/" + batch + "/rollback",
        req,
        revision=current["revision"],
        expected=202,
    )
    outcome = poll(p, org, batch, "rolled_back", "rollback")
    assert outcome["job"]["phase"] == "done" and ledger(p, org, account) == "1000.00"
    preserved = data(p, org, check)
    assert preserved["stale"] and preserved["fingerprint"] == check["fingerprint"]
    saved(p, org, check)
    expect(p.get_by_test_id("rec-expected")).to_have_text("USD 1,090.00")
    # The compensations are dated now, not inside the historical April interval.
    begin(p, org, account)
    new = observe(p, mode="select")
    assert new["expected_closing"] == "1090.00" and new["coverage"] != "attested"
    passed()


def permissions(b, p, ed, org, foreign, previous):
    start("viewer-tenant-revocation-and-stale-review-cursor")
    _, viewer, email = register(b, "rec-viewer")
    accept(viewer, invite(p, org, email, "viewer"))
    saved(viewer, org, previous)
    expect(viewer.get_by_text("Read-only access.", exact=False)).to_be_visible()
    expect(viewer.get_by_role("link", name="Start fresh check")).to_have_count(0)
    expect(button(viewer, "Review reconciliation")).to_have_count(0)
    shot(viewer, "viewer")
    api(
        viewer,
        org,
        ROUTE + "/" + previous["id"] + "/review",
        {"reason": "No viewer decision"},
        revision=previous["fingerprint"],
        expected=403,
    )
    api(p, foreign, ROUTE + "/" + previous["id"], expected=404)
    loc(p, foreign, "reconciliation/" + previous["id"])
    expect(p.locator("main").get_by_role("alert")).to_be_visible(timeout=15000)
    expect(p.get_by_test_id("rec-expected")).to_have_count(0)
    m = next(m for m in api(p, org, "memberships")["items"] if m["email"] == email)
    api(p, org, "memberships/" + m["id"], {"revoke": True}, method="PATCH")
    api(viewer, org, ROUTE + "/" + previous["id"], expected=404)
    account = acct(p, org, "Competing checks", opening="2")
    begin(ed, org, account)
    declared(ed)
    pending = observe(ed, "2")
    field(ed, "Review reason").fill("Review captured before concurrent posting")
    button(ed, "Review reconciliation").click()
    expect(ed.get_by_role("dialog")).to_be_visible()
    page = ROUTE + "/" + previous["id"] + "/evidence?limit=1"
    cursor = api(p, org, page)["meta"]["next_cursor"]
    record(p, org, account, "4", "New evidence during review", "operating_revenue")
    submit(ed, "/review", expected=412)
    expect(button(ed, "Reload current evidence")).to_be_visible()
    assert data(p, org, pending)["stale"] and not data(p, org, pending)["reviewed"]
    api(p, org, page + "&cursor=" + quote(cursor, safe=""), expected=412)
    passed()


def mobile(ed, org):
    start("mobile-exact-values-focus-validation-and-history")
    ed.set_viewport_size({"width": 390, "height": 844})
    a = acct(
        ed, org, "Large synthetic ledger", ccy="USD", opening="9999999999999999.99"
    )
    loc(ed, org, "reconciliation?new=1")
    field(ed, "Financial account").select_option(a["id"])
    field(ed, "Start (inclusive)").fill(START)
    field(ed, "End (exclusive)").fill(START)
    button(ed, "Review period").click()
    expect(ed.get_by_text("Choose an exclusive end after the start.")).to_be_visible()
    field(ed, "End (exclusive)").fill(END)
    button(ed, "Review period").click()
    expect(ed.get_by_test_id("rec-expected")).to_have_text(
        "USD 9,999,999,999,999,999.99"
    )
    declared(ed)
    field(ed, "Observation source").select_option("manual")
    field(ed, "Observed closing (USD)").fill("1.001")
    button(ed, "Review check").click()
    expect(
        ed.get_by_text("This currency accepts at most 2 fractional digits.")
    ).to_be_visible()
    prepare_observation(ed, "9999999999999999.99")
    ed.keyboard.press("Escape")
    expect(button(ed, "Review check")).to_be_focused()
    button(ed, "Review check").click()
    check = finish(ed, submit(ed, "/reconciliations", keyboard=True))
    assert check["variance"] == "0.00"
    approve(ed)
    shot(ed, "mobile")
    ed.get_by_role("link", name="Check history", exact=True).click()
    expect(ed.locator(".rec-list .rec-row")).to_have_count(2)
    expect(
        ed.locator(".rec-row strong").filter(has_text="9,999,999,999,999,999.99").first
    ).to_be_visible()
    assert ed.evaluate("document.documentElement.scrollWidth<=window.innerWidth")
    passed()


def main():
    with sync_playwright() as pw:
        b = pw.chromium.launch(
            headless=True, executable_path=os.getenv("FINORA_TEST_CHROMIUM") or None
        )
        _, p, _ = register(b, "rec-owner")
        org = company(p, "Northstar · Demo")
        _, ed, email = register(b, "rec-editor")
        accept(ed, invite(p, org, email, "editor"))
        bank, complete = check_owner(p, org)
        check_editor(p, ed, org)
        variance(p, org)
        missing(p, org)
        exclusion(p, org)
        stale(p, org, bank, complete)
        other = switching(p)
        euro(p, org)
        canonical_check = canonical(p, org)
        rollback(p, org)
        permissions(b, p, ed, org, other, canonical_check)
        mobile(ed, org)
        assert len(set(CASES)) == 12
        b.close()
    (SCREENSHOTS / "reconciliation-journeys.json").write_text(json.dumps(CASES) + "\n")


if __name__ == "__main__":
    try:
        for name in ("failure", "journeys"):
            (SCREENSHOTS / f"reconciliation-{name}.json").unlink(missing_ok=True)
        main()
    except Exception as exc:  # noqa: BLE001 - fail closed without printing payloads.
        lines = [
            {"file": Path(f.filename).name, "line": f.lineno}
            for f in traceback.extract_tb(exc.__traceback__)
            if Path(f.filename).parent == Path(__file__).parent
        ]
        (SCREENSHOTS / "reconciliation-failure.json").write_text(
            json.dumps(
                {
                    "stage": "05.7",
                    "case": CASE,
                    "exception_class": type(exc).__name__,
                    "lines": lines,
                }
            )
            + "\n"
        )
        raise SystemExit(
            f"RECONCILIATION FLOW failed: {CASE} ({type(exc).__name__}); see sanitized diagnostic."
        ) from None
