"""Stage 10 cross-feature evidence. Incomplete collection exits nonzero."""
import hashlib
import json
import os
from pathlib import Path
import re
import struct
import traceback
from time import monotonic
import subprocess
from uuid import UUID

from playwright.sync_api import expect, sync_playwright
from financial_flows import account
from foundation_support import BASE, PASSWORD, accept, company, invite, register
from import_flows import confirm, ledger, poll, preview, stopped_worker, upload
from relationship_flows import acct, api, matching, record
from reporting_fixture import DATE, capture, get
from reporting_flows import download, route, queue
from transaction_flows import button, loc
from stage10_onboarding import reconcile_and_export
from stage10_scope import delayed_account_switch
from stage10_fx import mixed_history
from stage10_team import queued_role_boundary
from stage10_worker_recovery import export_worker_recovery
import assistant_flows as assistant
import banking_flows as bank
import billing_flows as billing
import fx_flows as fx
from decimal import Decimal

DEST = Path(__file__).parent / "stage10-evidence"
WIDTHS = (390, 768, 1280, 1440)
CASES = (
    "onboarding-import-export", "team-grant-revoke", "workspace-switch",
    "import-overlap-rollback", "fx-history", "financial-relationships",
    "bank-replay-revoke", "assistant-evidence", "billing-lifecycle",
    "worker-recovery", "restored-workspace", "disabled-degraded-mode",
)
# Lookup driven by the actual application routes, not static rendered mocks.
ROUTES = (
    ("accounts", "accounts"), ("accounts-create", "accounts/new"),
    ("transactions", "transactions"), ("transaction-create", "transactions/new"),
    ("imports", "imports"), ("imports-upload", "imports/new"),
    ("classification-categories", "categories"), ("transfers", "transfers"),
    ("refunds", "refunds"), ("loans", "loans"), ("obligations", "obligations"),
    ("obligations-create", "obligations/new"), ("reconciliation", "reconciliation"),
    ("dashboard", "overview"), ("report-cash-flow", "reports/cash-flow"),
    ("report-operating", "reports/operating-result"), ("report-obligations", "reports/obligations"),
    ("exchange-rates", "exchange-rates"), ("team", "team"), ("settings", "settings"),
    ("audit", "audit"), ("banking", "integrations"), ("assistant", "assistant"), ("billing", "billing"),
)
PHASE = "setup"
RESULTS = {x: "not-executed" for x in CASES}
PNG = []
RESPONSIVE = {}
ACCESSIBILITY = {}


def safe_failure(exc):
    frames = traceback.extract_tb(exc.__traceback__)
    return type(exc).__name__ + ":" + ",".join(
        f"{Path(frame.filename).name}:{frame.lineno}" for frame in frames
        if "/tests/e2e/" in frame.filename
    )


def git(*args):
    return subprocess.check_output(["git", *args], text=True).strip()


# These labels occur in the real async initial states. An already-visible outer
# heading is not evidence that the requested panel finished loading.
TRANSIENT_TEXT = re.compile(
    r"^(?:(?:Loading|Checking|Fetching)(?:\b|[.…])|Reading current scope and evidence)",
    re.I,
)
ROUTE_JOURNEY = {
    "transactions": CASES[0], "transaction-create": CASES[0],
    "imports": CASES[3], "imports-upload": CASES[3],
    "team": CASES[1], "settings": CASES[2], "audit": CASES[2],
    "exchange-rates": CASES[4], "transfers": CASES[5], "refunds": CASES[5],
    "loans": CASES[5], "banking": CASES[6], "assistant": CASES[7],
    "billing": CASES[8], "report-obligations": CASES[5], "obligations": CASES[5],
    "obligations-create": CASES[5],
}


def ready_for_capture(page, state, width):
    main = page.get_by_role("main")
    expect(main.get_by_role("heading").first).to_be_visible(timeout=25000)
    if state == "dashboard":
        expect(main.get_by_role("heading", name=re.compile(
            r"^(Financial overview|Welcome to Finora)$"
        ))).to_be_visible(timeout=25000)
    # Check after the application's actual HTTP requests, then assert that
    # no visible transient state, busy panel, or unexpected alert remains.
    page.wait_for_load_state("networkidle", timeout=15000)
    expect(main.get_by_text(TRANSIENT_TEXT).first).to_be_hidden(timeout=15000)
    expect(main.locator('[aria-busy="true"]').first).to_be_hidden()
    assert main.get_attribute("aria-busy") != "true"
    expect(main.get_by_role("progressbar").first).to_be_hidden()
    expect(main.get_by_role("alert").first).to_be_hidden()
    page.evaluate("document.fonts.ready")
    if state == "audit":
        audit_table = main.get_by_role("table", name="Audit events")
        audit_cards = main.get_by_role("list", name="Audit events")
        if width <= 900:
            expect(audit_table).to_have_count(0)
            first = audit_cards.get_by_role("listitem").first
            expect(first).to_be_visible()
            for label in ("Time", "Action", "Subject", "Request"):
                expect(first.get_by_text(label, exact=True)).to_be_visible()
            assert first.locator("dd").count() == 4
            assert first.evaluate("card => card.scrollWidth <= card.clientWidth")
        else:
            expect(audit_cards).to_have_count(0)
            expect(audit_table.get_by_role("columnheader", name="Subject")).to_be_visible()


def evidence(page, org):
    original = page.viewport_size
    try:
        for state, path in ROUTES:
            for width in WIDTHS:
                mark = f"{state}-{width}"
                try:
                    page.set_viewport_size({"width": width, "height": 844 if width == 390 else 900})
                    if width == WIDTHS[0] or RESPONSIVE.get(f"{state}-{WIDTHS[0]}") != "passed":
                        loc(page, org, path)
                    expect(page).to_have_url(re.compile(f"/o/{org}/{re.escape(path)}(?:[?#].*)?$"))
                    ready_for_capture(page, state, width)
                    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"), (state, width)
                    image = f"release-{state}-{width}.png"
                    data = page.screenshot(animations="disabled", full_page=True)
                    actual_width, height = struct.unpack(">II", data[16:24])
                    assert actual_width == width
                    ready_for_capture(page, state, width)
                    (DEST / image).write_bytes(data)
                    PNG.append(dict(state=state, route=path, width=width, height=height, file=image,
                                    bytes=len(data), sha256=hashlib.sha256(data).hexdigest(),
                                    context="authenticated-synthetic-local",
                                    journey=ROUTE_JOURNEY.get(state, CASES[0]),
                                    assertion="settled route, visible heading and no page overflow"))
                except Exception as exc:
                    RESPONSIVE[mark] = f"failed:{safe_failure(exc)}"
                    print(f"Stage 10 responsive {mark}: {safe_failure(exc)}", flush=True)
                else:
                    RESPONSIVE[mark] = "passed"
    finally:
        page.set_viewport_size(original)


def keyboard_and_reflow(p, org):
    original = p.viewport_size
    try:
        for width in (390, 1440):
            p.set_viewport_size({"width": width, "height": 844})
            route(p, org, "cash-flow")
            trigger = button(p, "Inspect evidence")
            expect(trigger).to_be_visible()
            trigger.focus()
            assert trigger.evaluate("e=>e===document.activeElement && e.matches(':focus-visible')")
            p.keyboard.press("Enter")
            dialog = p.get_by_role("dialog")
            expect(dialog).to_be_visible()
            assert dialog.evaluate("e=>e.contains(document.activeElement)")
            for key in ("Tab", "Shift+Tab", "Tab"):
                p.keyboard.press(key)
                assert dialog.evaluate("e=>e.contains(document.activeElement)")
            p.keyboard.press("Escape")
            expect(dialog).to_have_count(0)
            assert trigger.evaluate("e=>e===document.activeElement")
            assert p.evaluate("document.documentElement.scrollWidth <= innerWidth")
            ACCESSIBILITY[f"report-evidence-keyboard-{width}"] = "passed"
    finally:
        p.set_viewport_size(original)


def first_journey(p, org):
    aid = account(p, org, "Release Cash Bank", "USD", "1000").rsplit("/", 1)[1]
    UUID(aid)
    a = {"id": aid}
    statement = b"Date,Description,Amount,ID\n2024-04-01,Release synthetic revenue,200,S10-1\n"
    batch = upload(p, org, a, statement)
    assert preview(p, org, batch)["counts"]["ready"] == 1
    posted = confirm(p, org, batch)
    assert posted["counts"]["posted"] == 1 and ledger(p, org, a) == "1200.00"
    txs = api(p, org, "transactions?from=2024-04-01&to_exclusive=2024-04-30")["items"]
    matches = [row for row in txs if row["description"] == "Release synthetic revenue"]
    assert len(matches) == 1, "expected exactly one persisted imported movement"
    loc(p, org, "transactions/" + str(UUID(matches[0]["id"])))
    expect(p.get_by_role("heading", name="Release synthetic revenue", exact=True)).to_be_visible()
    button(p, "Edit classification").click()
    p.get_by_label("Kind 1", exact=True).select_option("operating_revenue")
    p.get_by_label("Reason for classification").fill("Release independent synthetic review")
    button(p, "Save classification").click()
    expect(p.get_by_role("heading", name="Revision 2", exact=True)).to_be_visible()
    reconcile_and_export(p, org, a, matches[0]["id"], statement_batch=batch)
    return a


def queued_revoke(browser, owner, org):
    _, editor, email = register(browser, "stage10-editor")
    accept(editor, invite(owner, org, email, "editor"))
    _, viewer, viewer_email = register(browser, "stage10-viewer")
    accept(viewer, invite(owner, org, viewer_email, "viewer"))
    route(viewer, org, "cash-flow")
    assert viewer.request.get(f"{BASE}/api/v1/organizations/{org}/memberships").status in (403, 404)
    route(editor, org, "cash-flow")
    with stopped_worker():
        job = queue(editor, "csv")
        loc(owner, org, "team")
        row = owner.get_by_role("row").filter(has=owner.get_by_role("cell", name=email))
        button(row, "Revoke").click()
        button(owner, "Confirm").click()
        expect(row.get_by_role("cell", name="revoked")).to_be_visible()
        assert editor.request.get(f"{BASE}/api/v1/organizations/{org}/reports/exports/{job['id']}").status in (403, 404)
    loc(editor, org, "overview")
    editor.wait_for_url("**/organizations")


def scope_switch(p, first):
    second = company(p, "Stage 10 Independent Workspace")
    account(p, second, "Separate Cash", "USD", "777")
    loc(p, first, "accounts")
    expect(p.get_by_role("link", name="Release Cash Bank", exact=True)).to_be_visible()
    loc(p, second, "accounts")
    expect(p.get_by_role("link", name="Separate Cash", exact=True)).to_be_visible()
    expect(p.get_by_role("link", name="Release Cash Bank", exact=True)).to_have_count(0)
    p.go_back()
    expect(p.get_by_role("link", name="Release Cash Bank", exact=True)).to_be_visible()
    outsider = p.context.browser.new_context()
    try:
        assert outsider.request.get(f"{BASE}/api/v1/organizations/{first}/accounts").status in (401, 403, 404)
    finally:
        outsider.close()


def overlap_recovery(p):
    o = company(p, "Stage 10 Reimport and Correction")
    a = acct(p, o, "Release import account", opening="1000")
    statement = b"Date,Description,Amount,ID\n2024-04-01,Release receipt,200,REL-1\n"
    i = upload(p, o, a, statement)
    preview(p, o, i)
    confirm(p, o, i)
    replay = upload(p, o, a, statement)
    assert replay == i and ledger(p, o, a) == "1200.00", "exact file replay must resolve to original batch"
    overlap = upload(p, o, a, statement + b"2024-04-02,New receipt,15,REL-2\n")
    counts = preview(p, o, overlap)["counts"]
    assert counts["duplicate"] == 1 and counts["ready"] == 1, "overlap requires distinct reviewed row outcomes"
    independent = record(p, o, a, "30", "Independent cash entry")
    assert ledger(p, o, a) == "1230.00"
    loc(p, o, f"imports/{i}")
    button(p, "Review rollback").click()
    dlg = p.get_by_role("dialog")
    dlg.get_by_label("Rollback reason").fill("Release fixture correction")
    dlg.get_by_label("Current password").fill(PASSWORD)
    button(dlg, "Confirm rollback").click()
    poll(p, o, i, "rolled_back", "rollback")
    assert ledger(p, o, a) == "1030.00"
    assert api(p, o, "transactions/"+independent["id"])["amount"] == "30.00"


def fx_history(p):
    o = company(p, "Stage 10 Historical FX")
    a = acct(p, o, "Independent FX EUR", ccy="EUR")
    t = record(p, o, a, "20", "Unvalued synthetic receipt", "operating_revenue", day="02")
    old = capture(p, o, get(p, o, "cash-flow", DATE | {"display": "base_flow"}))
    before = api(p, o, "reports/snapshots/"+old["id"])["projection"]
    fx.open_tx(p, o, t)
    expect(p.locator(".fx-panel").get_by_text("Unavailable", exact=True)).to_be_visible()
    dlg = fx.edit(p, "1.20", "Synthetic historical valuation acceptance")
    button(dlg, "Confirm valuation").click()
    expect(p.locator(".fx-panel").get_by_text("USD 24.00", exact=True)).to_be_visible()
    assert ledger(p, o, a) == "20.00"
    assert api(p, o, "reports/snapshots/"+old["id"])["projection"] == before


def relationships(p):
    o = company(p, "Stage 10 Native Transfer")
    a = acct(p, o, "Transfer out bank", opening="1000")
    b = acct(p, o, "Transfer in drawer", kind="cash")
    debit = record(p, o, a, "-100", "Independent outgoing", "transfer")
    credit = record(p, o, b, "100", "Independent incoming", "transfer")
    matching(p, o, debit, credit)
    assert (ledger(p, o, a), ledger(p, o, b)) == ("900.00", "100.00")
    data = get(p, o, "cash-flow", DATE | {"display": "base_flow"})
    assert data["native"]["USD"]["closing"] == "1000.00"
    assert data["base_flow"]["external_known"]["net"] == "0.00"


def banking(p):
    bank.check_config()
    o = company(p, "Synthetic banking Stage 10 Evidence")
    a = bank.account(p, o, "USD", "1000")
    bank.landing(p, o)
    d = bank.opened_consent(p)
    bank.issue(d, p)
    c = bank.confirm(d, p)
    bank.conn(p, o, c)
    bank.map_ui(p, o, c, a)
    old = bank.report(p, o, a)
    bank.private_fixture(o, c, "pending")
    sync = bank.sync(p, o, c)
    assert sync["fetched"] >= 5, "worker must read the synthetic fixture"
    assert bank.balance(p, o, a) == Decimal("1000.00")
    row = bank.row(p, o, c, "Synthetic receipt")
    assert bank.decision(p, o, c, row, "approve")["movement_id"]
    assert bank.balance(p, o, a) == Decimal("1100.00")
    bank.conn(p, o, c)
    assert bank.sync(p, o, c)["new_facts"] == 0
    assert old["native"]["USD"]["closing"] == "1000.00"
    assert bank.report(p, o, a)["native"]["USD"]["closing"] == "1100.00"
    bank.conn(p, o, c)
    bank.btn(p, "Disconnect").click()
    dialog = p.get_by_role("dialog", name="Disconnect this connection?")
    dialog.get_by_label("Disconnect reason").fill("Synthetic release fixture disconnected")
    dialog.get_by_label(re.compile("Current Finora password")).fill(PASSWORD)
    with p.expect_response(lambda r: r.request.method == "POST" and r.url.endswith("/disconnect")) as reply:
        bank.btn(dialog, "Confirm disconnect").click()
    assert reply.value.status in (200, 202)
    bank.conn(p, o, c)
    expect(bank.btn(p, "Request sync")).to_have_count(0)
    path = "integrations/connections/" + c
    status = bank.http(p, o, path)
    assert status["state"] == "revoked"
    deadline = monotonic() + 120
    while status["remote_revocation"] != "confirmed" and monotonic() < deadline:
        p.wait_for_timeout(500)
        status = bank.http(p, o, path)
    assert status["remote_revocation"] == "confirmed"
    assert bank.balance(p, o, a) == Decimal("1100.00")


def assistant_evidence(browser, p):
    # Deliberately use the exact namespace required by the existing fixture
    # guard rather than relaxing its scope.
    o = company(p, "Synthetic assistant Stage 10 Evidence")
    a = acct(p, o, "Stage 10 assistant native account", opening="1000")
    record(p, o, a, "200", "Assistant scope movement", "operating_revenue")
    before = ledger(p, o, a)
    answer = assistant.ask(p, o, "Show my cash balances.")
    assert answer["answer"]["facts"]
    expect(p.get_by_role("region", name="Evidence answer")).to_be_visible()
    # Owner's evidence is private even to a fresh, active Viewer of the same company.
    _, viewer, viewer_email = register(browser, "stage10-assistant-viewer")
    accept(viewer, invite(p, o, viewer_email, "viewer"))
    check = viewer.request.get(f"{BASE}/api/v1/organizations/{o}/{assistant.path(answer)}/evidence")
    assert check.status in (403, 404)
    denied = assistant.ask(p, o, "Approve all bank transactions.")
    assert denied["answer"]["outcome"] == "unsupported" and not denied["answer"]["facts"]
    expect(p.get_by_role("heading", name="Outside this assistant’s scope")).to_be_visible()
    assert ledger(p, o, a) == before


def billing_lifecycle(p, o, email, a):
    before = ledger(p, o, a)
    fixture = company(p, "Stage 10 Billing Boundary")
    billing.managed_checkout(p, fixture, email)
    billing.downgrade_over_cap(p, fixture, email)
    assert ledger(p, o, a) == before


def run():
    global PHASE
    checkout = git("rev-parse", "HEAD")
    head = os.getenv("FINORA_EVIDENCE_HEAD_SHA", checkout)
    if checkout != head:
        raise RuntimeError("release scenarios require the exact intended checkout")
    DEST.mkdir(exist_ok=False)
    try:
        with sync_playwright() as pw:
            browser = pw.chromium.launch(headless=True, executable_path=os.getenv("FINORA_TEST_CHROMIUM") or None)
            context, owner, email = register(browser, "stage10-owner")
            org = company(owner, "Stage 10 Synthetic Workspace")
            PHASE = CASES[0]
            a = None
            try:
                a = first_journey(owner, org)
            except Exception as exc:
                RESULTS[PHASE] = f"failed:{safe_failure(exc)}"
                print(f"Stage 10 {PHASE}: {safe_failure(exc)}", flush=True)
            else:
                RESULTS[PHASE] = "passed"
            PHASE = "responsive-route-inventory"
            try:
                evidence(owner, org)
            except Exception as exc:
                print(f"Stage 10 responsive inventory: {safe_failure(exc)}", flush=True)
            PHASE = "keyboard-evidence-dialog"
            try:
                keyboard_and_reflow(owner, org)
            except Exception as exc:
                ACCESSIBILITY[PHASE] = f"failed:{safe_failure(exc)}"
                print(f"Stage 10 {PHASE}: {safe_failure(exc)}", flush=True)
            PHASE = CASES[1]
            try:
                queued_role_boundary(browser)
            except Exception as exc:
                RESULTS[PHASE] = f"failed:{safe_failure(exc)}"
                print(f"Stage 10 {PHASE}: {safe_failure(exc)}", flush=True)
            else:
                RESULTS[PHASE] = "partial-role-boundary-and-revocation-no-terminal-outcome"
            if a is None:
                # A failure in import/export must not mask assistant or billing UI findings.
                a = acct(owner, org, "Synthetic fallback demo account", opening="1000")
                record(owner, org, a, "200", "Synthetic fallback receipt", "operating_revenue")
            checks = (
                (2, "partial-delayed-account-and-transaction-lists", lambda: (scope_switch(owner, org), delayed_account_switch(owner))),
                (3, "partial-active-dependency-denial-not-yet-verified", lambda: overlap_recovery(owner)),
                (4, "passed", lambda: mixed_history(owner)),
                (5, "partial-transfer-only", lambda: relationships(owner)),
                (6, "partial-no-correction", lambda: banking(owner)),
                (7, "partial-citations-no-revoked-source", lambda: assistant_evidence(browser, owner)),
                (8, "partial-synthetic-renewal-and-account-cap", lambda: billing_lifecycle(owner, org, email, a)),
                (9, "partial-export-crash-browser-only", lambda: export_worker_recovery(owner, org)),
            )
            for index, limitation, callback in checks:
                PHASE = CASES[index]
                try:
                    callback()
                except Exception as exc:
                    RESULTS[PHASE] = f"failed:{safe_failure(exc)}"
                    print(f"Stage 10 {PHASE}: {safe_failure(exc)}", flush=True)
                else:
                    RESULTS[PHASE] = limitation
            browser.close()
    finally:
        complete = all(x == "passed" for x in RESULTS.values()) and len(PNG) == 96
        (DEST / "stage10-release.json").write_text(json.dumps({
            "status": "passed" if complete else "incomplete", "failed_or_last_phase": PHASE,
            "head_sha": head, "tested_checkout_sha": checkout, "tree_sha": git("rev-parse", "HEAD^{tree}"),
            "event": os.getenv("GITHUB_EVENT_NAME", "local"),
            "run_id": int(os.getenv("GITHUB_RUN_ID", "0")), "attempt": int(os.getenv("GITHUB_RUN_ATTEMPT", "0")),
            "journeys": [k for k, v in RESULTS.items() if v == "passed"], "journey_results": RESULTS,
            "accessibility": "not-certified", "accessibility_checks": ACCESSIBILITY,
            "responsive_checks": RESPONSIVE, "screenshots": PNG,
        }, indent=2) + "\n")
    assert complete, "Stage 10 browser gates incomplete; consult stage10-release.json"


if __name__ == "__main__":
    run()
