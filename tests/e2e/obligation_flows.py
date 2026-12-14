"""Synthetic obligations against a real production Next build, Django, PostgreSQL, Redis, Mailpit and import worker.
No interception, uploads to external parties, live FX or arbitrary request targets.
Artifacts only contain controlled screenshots or a sanitized case + exception class.
"""

import json
import os
import re
from decimal import Decimal
from urllib.parse import quote

from playwright.sync_api import expect, sync_playwright
from foundation_support import (
    BASE,
    PASSWORD,
    register,
    company,
    invite,
    accept,
    capture,
    SCREENSHOTS,
)
from transaction_flows import loc, button
from relationship_flows import api, acct, record
from import_flows import HDR, upload, preview, confirm, poll, ledger, stopped_worker
from fx_flows import direct_fx

CASE = "start"
ALL_CASES = []


def start(name):
    global CASE
    CASE = name


def passed():
    ALL_CASES.append(CASE)
    print(f"OBLIGATION FLOW {len(ALL_CASES)} passed: {CASE}", flush=True)


def view(p, org, id_):
    loc(p, org, "obligations/" + id_)
    expect(p.get_by_role("heading", name="Settlement history")).to_be_visible()


def data(p, org, id_):
    return api(p, org, "obligations/" + id_)


def source(p, org, tx):
    return api(p, org, "transactions/" + tx["id"])


def validate(p, org, id_, status, settled, remaining):
    d = data(p, org, id_)
    assert d["status"] == status and Decimal(d["settled_amount"]) == Decimal(settled)
    assert (remaining is None and d["outstanding_amount"] is None) or (
        remaining is not None and Decimal(d["outstanding_amount"]) == Decimal(remaining)
    )
    return d


def snap(p, kind):
    if p.get_by_role("dialog").count():
        # A modal is viewport-fixed. A full-page stitch misrepresents its backdrop.
        for w in (1440, 1280, 768, 390):
            p.set_viewport_size({"width": w, "height": 900 if w > 390 else 844})
            assert p.evaluate(
                "document.documentElement.scrollWidth <= window.innerWidth"
            )
            p.screenshot(path=str(SCREENSHOTS / f"obligations-{kind}-{w}.png"))
    else:
        capture(p, "obligations-" + kind)
    for w in (1440, 1280, 768, 390):
        p.set_viewport_size({"width": w, "height": 844})
        assert not p.locator(
            ".ob-facts dd,.ob-register li>div,.finance-dialog dd"
        ).evaluate_all(
            "(els)=>els.some(e=>e.getClientRects().length&&e.clientWidth&&e.scrollWidth>e.clientWidth+2)"
        )
    p.set_viewport_size({"width": 1440, "height": 900})


def review(p, name, path, status, *, keyboard=False, shot=None):
    trigger = button(p, name)
    trigger.click()
    dlg = p.get_by_role("dialog")
    expect(dlg).to_be_visible()
    if keyboard:
        for key in ["Tab", "Tab", "Shift+Tab"]:
            p.keyboard.press(key)
            assert dlg.evaluate("e=>e.contains(document.activeElement)")
        p.keyboard.press("Escape")
        expect(trigger).to_be_focused()
        trigger.click()
    if shot:
        snap(p, shot)
    with p.expect_response(
        lambda r: r.url.split("?")[0].endswith(path)
        and r.request.method in ("POST", "PATCH")
    ) as rr:
        dlg.get_by_role("button", name="Confirm", exact=True).click()
    assert rr.value.status == status, (
        path,
        rr.value.status,
    )  # Never echo raw financial bodies.
    expect(dlg).to_have_count(0)
    return rr.value.json()


def create(p, org, direction, who, total, ccy="USD", due="", visual=False):
    loc(p, org, "obligations/new")
    p.get_by_label("Direction", exact=True).select_option(direction)
    p.get_by_label("Currency", exact=True).select_option(ccy)
    p.get_by_label("Counterparty", exact=True).fill(who)
    p.get_by_label("Face amount", exact=True).fill(total)
    p.get_by_label("Issue date (optional)").fill("2024-03-31")
    if due:
        p.get_by_label("Due date (optional)").fill(due)
    if visual:
        snap(p, "create")
    d = review(p, "Review commitment", "/obligations", 201, keyboard=visual)
    p.wait_for_url(re.compile(r"/obligations/[0-9a-f-]{36}$"))
    p.reload()
    expect(p.get_by_role("heading", name=who, exact=True)).to_be_visible()
    return d["id"]


def choose(p, org, id_, t, amount, *, cross=None):
    view(p, org, id_)
    button(p, "Allocate existing payment").click()
    p.get_by_label("Existing payment", exact=True).select_option(t["id"])
    p.get_by_label("Classification component").select_option("1")
    p.get_by_label("Payment amount (", exact=False).fill(amount)
    if cross:
        ccy, value, rate, day = cross
        p.get_by_label("Commitment amount (" + ccy + ")").fill(value)
        p.get_by_label("Actual rate (", exact=False).fill(rate)
        p.get_by_label("Execution reference").fill("Demo remittance 05.6")
        p.get_by_label("Execution reason").fill("Synthetic actual evidence")
        p.get_by_label("Execution date").fill(day)


def attach(p, org, id_, t, amount, *, cross=None, visual=False):
    choose(p, org, id_, t, amount, cross=cross)
    d = review(
        p,
        "Review allocation",
        "/settlements",
        201,
        keyboard=visual,
        shot="partial-review" if visual else None,
    )
    expect(
        p.get_by_role("status").filter(has_text="Change confirmed by the server.")
    ).to_have_count(1)
    return d["settlement"]


def release(p, org, id_, reason, *, visual=False):
    view(p, org, id_)
    button(p, "Release allocation").first.click()
    p.get_by_label("Release reason").fill(reason)
    return review(
        p, "Review release", "/release", 200, shot="release" if visual else None
    )["settlement"]


def classify(p, org, t, kind):
    return api(
        p,
        org,
        "transactions/" + t["id"] + "/classifications",
        {
            "expected_revision": t["current_revision"],
            "reason": "Reviewed synthetic test movement",
            "allocations": [{"component_no": 1, "kind": kind, "amount": t["amount"]}],
        },
        revision=t["revision"],
    )["transaction"]


def paid_body(p, org, t, n):
    tx = source(p, org, t)
    return {
        "transaction_id": t["id"],
        "classification_revision": tx["current_revision"],
        "classification_component_no": 1,
        "valuation_revision": tx["valuation"]["current"]["revision"],
        "amount_native": n,
        "amount_obligation_currency": n,
    }


def main():
    with sync_playwright() as pw:
        b = pw.chromium.launch(
            headless=True, executable_path=os.getenv("FINORA_TEST_CHROMIUM") or None
        )
        _, p, _ = register(b, "ob-owner")
        org = company(p, "Synthetic commitment workshop")
        usd = acct(p, org, "Synthetic receipts", opening="1000")
        bill = acct(p, org, "Synthetic payable bank", opening="500")
        start("native-register-create-refresh")
        rec = create(
            p,
            org,
            "receivable",
            "Sample receivable",
            "120",
            due="2024-04-08",
            visual=True,
        )
        pay = create(p, org, "payable", "Sample payable", "60")
        validate(p, org, rec, "open", "0", "120")
        assert ledger(p, org, usd) == "1000.00"
        loc(p, org, "obligations")
        expect(
            p.get_by_role("link", name="Sample receivable", exact=True)
        ).to_be_visible()
        groups = api(p, org, "obligations")["totals"]
        assert {
            (g["direction"], g["currency"], Decimal(g["outstanding_amount"]))
            for g in groups
        } == {("receivable", "USD", Decimal("120")), ("payable", "USD", Decimal("60"))}
        snap(p, "register")
        passed()

        start("editor-partial-final-source-no-extra-cash")
        _, ed, email = register(b, "ob-editor")
        accept(ed, invite(p, org, email, "editor"))
        t40 = record(p, org, usd, "40", "Synthetic receipt 40", "operating_revenue")
        t50 = record(p, org, usd, "50", "Synthetic receipt 50", "operating_revenue")
        attach(ed, org, rec, t40, "40")
        validate(ed, org, rec, "partially_settled", "40", "80")
        attach(ed, org, rec, t50, "50")
        validate(ed, org, rec, "partially_settled", "90", "30")
        assert ledger(p, org, usd) == "1090.00"
        t30 = record(p, org, usd, "30", "Synthetic receipt 30", "operating_revenue")
        attach(ed, org, rec, t30, "30")
        validate(ed, org, rec, "settled", "120", "0")
        assert ledger(p, org, usd) == "1120.00"
        view(p, org, rec)
        snap(p, "history")
        p.get_by_role("link", name="Source transaction").first.click()
        expect(p.get_by_role("link", name="Open linked commitment")).to_be_visible()
        passed()

        start("payable-sign-and-expense")
        out = record(
            p, org, bill, "-100", "Synthetic grouped expense", "operating_expense"
        )
        attach(ed, org, pay, out, "60")
        validate(p, org, pay, "settled", "60", "0")
        assert (
            ledger(p, org, bill) == "400.00"
            and Decimal(source(p, org, out)["amount"]) == -100
        )
        passed()

        start("shared-payment-caps")
        pay2 = create(p, org, "payable", "Sample shared payable", "50")
        choose(ed, org, pay2, out, "41")
        button(ed, "Review allocation").click()
        expect(ed.get_by_role("alert").filter(has_text="exceeds")).to_be_visible()
        attach(ed, org, pay2, out, "40")
        active = validate(p, org, pay2, "partially_settled", "40", "10")
        api(
            ed,
            org,
            "obligations/" + pay2 + "/settlements",
            paid_body(ed, org, out, "10"),
            revision=active["revision"],
            expected=409,
        )
        assert (
            Decimal(source(p, org, out)["settlement_components"][0]["available_native"])
            == 0
        )
        passed()

        start("reasoned-release-restores-capacity")
        release(ed, org, pay2, "Synthetic allocation release", visual=True)
        validate(p, org, pay2, "open", "0", "50")
        assert (
            Decimal(source(p, org, out)["settlement_components"][0]["available_native"])
            == 40
            and ledger(p, org, bill) == "400.00"
        )
        view(p, org, pay2)
        expect(
            p.get_by_role("heading", name=re.compile("Released allocation"))
        ).to_be_visible()
        passed()

        start("due-overdue-and-cancellation")
        active = data(p, org, pay)
        api(
            p,
            org,
            "obligations/" + pay,
            {"status": "cancelled", "reason": "Synthetic linked cancellation"},
            method="PATCH",
            revision=active["revision"],
            expected=409,
        )
        z = create(p, org, "payable", "Sample for cancellation", "25")
        view(p, org, z)
        button(p, "Change due date").click()
        p.get_by_label("New due date", exact=False).fill("2024-04-08")
        p.get_by_label("Reason", exact=True).fill("Synthetic due date correction")
        review(p, "Review due-date change", "/obligations/" + z, 200)
        loc(p, org, "obligations")
        p.get_by_label("Overdue", exact=True).select_option("true")
        button(p, "Apply filters").click()
        expect(p.get_by_role("link", name="Sample for cancellation")).to_be_visible()
        view(p, org, z)
        button(p, "Cancel commitment").click()
        p.get_by_label("Reason", exact=True).fill("Synthetic duplicate commitment")
        review(p, "Review cancellation", "/obligations/" + z, 200)
        validate(p, org, z, "cancelled", "0", None)
        assert ledger(p, org, bill) == "400.00"
        # More than the 15 displayed revisions; old records are never treated as absent.
        historical = create(p, org, "payable", "Sample dated history", "1")
        first = data(p, org, historical)
        rev = first["revision"]
        for n in range(16):
            due = "2024-04-10" if n % 2 == 0 else "2024-04-11"
            rev = api(
                p,
                org,
                "obligations/" + historical,
                {"due_on": due, "reason": "Synthetic dated correction " + str(n + 1)},
                method="PATCH",
                revision=rev,
            )["revision"]
        view(p, org, historical)
        expect(p.get_by_text("created · revision 1", exact=True)).to_have_count(0)
        button(p, "Show earlier history").click()
        expect(p.get_by_text("created · revision 1", exact=True)).to_have_count(1)
        p.goto(
            BASE
            + "/o/"
            + org
            + "/obligations/"
            + historical
            + "?known_at="
            + quote(first["known_at"], safe="")
        )
        expect(
            p.get_by_role("status").filter(has_text="Historical view")
        ).to_be_visible()
        expect(button(p, "Change due date")).to_have_count(0)
        passed()

        start("missing-fx-pin-and-corrected-history")
        eur = acct(p, org, "Synthetic foreign currency", ccy="EUR")
        t = record(
            p, org, eur, "20", "Synthetic missing FX", "operating_revenue", day="02"
        )
        current = source(p, org, t)
        assert current["valuation"]["current"]["kind"] == "missing"
        euro = create(p, org, "receivable", "Sample EUR native", "20", "EUR")
        s = attach(p, org, euro, t, "20")
        assert (
            s["valuation"]["kind"] == "missing"
            and s["valuation"]["base_amount"] is None
        )
        assert direct_fx(p, org, source(p, org, t), rate="1.14") == 201
        history = data(p, org, euro)["settlements"][0]
        assert (
            history["valuation_revision"] == s["valuation_revision"]
            and history["valuation"]["kind"] == "missing"
        )
        passed()

        start("minor-units-and-directed-execution")
        loc(p, org, "obligations/new")
        p.get_by_label("Currency", exact=True).select_option("JPY")
        p.get_by_label("Counterparty").fill("Synthetic precision")
        p.get_by_label("Face amount").fill("1.5")
        button(p, "Review commitment").click()
        expect(p.get_by_role("alert").filter(has_text="fractional")).to_be_visible()
        create(p, org, "payable", "Sample whole yen", "101", "JPY")
        large = create(
            p, org, "payable", "Sample dinars", "9999999999999999.001", "KWD"
        )
        view(p, org, large)
        for width in (1440, 1280, 768, 390):
            p.set_viewport_size({"width": width, "height": 844})
            expect(
                p.get_by_text("KWD 9,999,999,999,999,999.001", exact=True).first
            ).to_be_visible()
            assert p.evaluate(
                "document.documentElement.scrollWidth <= window.innerWidth"
            )
            assert p.locator(".ob-facts dd").evaluate_all(
                "(es)=>es.every(e=>e.scrollWidth<=e.clientWidth+2)"
            )
        p.set_viewport_size({"width": 1440, "height": 900})
        fxob = create(
            p, org, "receivable", "Sample explicit cross execution", "110", "USD"
        )
        other = record(
            p, org, eur, "100", "Synthetic directed rate", "operating_revenue", day="02"
        )
        ss = attach(
            p, org, fxob, other, "100", cross=("USD", "110", "1.10", "2024-04-02")
        )
        assert Decimal(ss["actual_rate"]) == Decimal("1.10")
        validate(p, org, fxob, "settled", "110", "0")
        passed()

        start("source-protection-and-explicit-release")
        t = source(p, org, t40)
        api(
            p,
            org,
            "transactions/" + t["id"] + "/void",
            {"reason": "Synthetic expected protection"},
            revision=t["revision"],
            expected=409,
        )
        api(
            p,
            org,
            "transactions/" + t["id"] + "/classifications",
            {
                "expected_revision": t["current_revision"],
                "reason": "Synthetic protected classification",
                "allocations": [
                    {"component_no": 1, "kind": "operating_revenue", "amount": "40.00"}
                ],
            },
            revision=t["revision"],
            expected=409,
        )
        loc(p, org, "transactions/" + t["id"])
        expect(p.get_by_role("link", name="Open linked commitment")).to_be_visible()
        # Explicitly release the selected source rather than another settled leg.
        view(p, org, rec)
        cards = p.locator("article.ob-event").filter(
            has=p.get_by_role("link", name="Source transaction")
        )
        target = cards.filter(has=p.locator('a[href$="/transactions/' + t["id"] + '"]'))
        target.get_by_role("button", name="Release allocation").click()
        p.get_by_label("Release reason").fill("Synthetic correctable source")
        review(p, "Review release", "/release", 200)
        t = source(p, org, t)
        assert not t["obligation_protected"]
        classify(p, org, t, "operating_revenue")
        passed()

        start("real-import-rollback-protection-and-recovery")
        imported = acct(p, org, "Synthetic import bank", opening="0")
        batch = upload(
            p,
            org,
            imported,
            HDR
            + b"2024-04-01,Synthetic remittance,30,O56\n2024-04-01,Synthetic other,7,O57",
        )
        preview(p, org, batch)
        final = confirm(p, org, batch)
        assert final["status"] == "completed"
        rows = api(p, org, "imports/" + batch + "/preview")["items"]
        t = classify(
            p,
            org,
            source(p, org, {"id": rows[0]["transaction_id"]}),
            "operating_revenue",
        )
        zz = create(p, org, "receivable", "Sample statement allocation", "30")
        attach(p, org, zz, t, "30")
        view(p, org, zz)
        expect(
            p.get_by_role("link", name=re.compile("Statement source"))
        ).to_be_visible()
        rb = api(p, org, "imports/" + batch)
        req = {
            "reason": "Synthetic batch rollback",
            "confirm": True,
            "password": PASSWORD,
        }
        api(
            p,
            org,
            "imports/" + batch + "/rollback",
            req,
            revision=rb["revision"],
            expected=409,
        )
        assert ledger(p, org, imported) == "37.00"
        release(p, org, zz, "Synthetic statement allocation released")
        # Rollback accepted before a competing allocation exists. The actual local/Compose
        # worker is paused only in this disposable stack; a 202 never counts as completion.
        with stopped_worker():
            rb = api(p, org, "imports/" + batch)
            api(
                p,
                org,
                "imports/" + batch + "/rollback",
                req,
                revision=rb["revision"],
                expected=202,
            )
            queued = api(p, org, "imports/" + batch)
            assert queued["job"]["phase"] == "queued"
            attach(p, org, zz, t, "1")
            extra = []
            template = paid_body(p, org, t, "0.01")
            for n in range(50):
                o = api(
                    p,
                    org,
                    "obligations",
                    {
                        "direction": "receivable",
                        "counterparty": "Synthetic split %02d" % n,
                        "currency": "USD",
                        "total_amount": "0.01",
                        "issued_on": "2024-03-31",
                    },
                )
                linked = api(
                    p,
                    org,
                    "obligations/" + o["id"] + "/settlements",
                    template,
                    revision=o["revision"],
                )
                extra.append(
                    (
                        o["id"],
                        linked["settlement"]["id"],
                        linked["obligation"]["revision"],
                    )
                )

        failed = poll(p, org, batch, verb="rollback")
        assert (
            failed["job"]["phase"] == "failed"
            and failed["error"] == "settlement_dependency"
            and failed["status"] != "rolled_back"
        )
        assert failed["rollback_blockers_meta"]["total"] == 51
        assert (
            len(failed["rollback_blockers"]) == 50
            and ledger(p, org, imported) == "37.00"
        )
        loc(p, org, "imports/" + batch)
        rows = p.get_by_role("link", name="Open dependent commitment")
        expect(rows).to_have_count(50)
        button(p, "Show more rollback dependencies").click()
        expect(rows).to_have_count(51)
        assert len(set(rows.evaluate_all("(els)=>els.map(a=>a.href)"))) == 51
        loc(p, org, "transactions/" + t["id"])
        rows = p.get_by_role("link", name="Open linked commitment")
        expect(rows).to_have_count(50)
        button(p, "Show more linked commitments").click()
        expect(rows).to_have_count(51)
        assert len(set(rows.evaluate_all("(els)=>els.map(a=>a.href)"))) == 51
        release(p, org, zz, "Synthetic worker blocker explicitly released")
        for oid, sid, rev in extra:
            api(
                p,
                org,
                "obligations/" + oid + "/settlements/" + sid + "/release",
                {
                    "reason": "Synthetic split explicitly released",
                    "classification_revision": template["classification_revision"],
                    "valuation_revision": template["valuation_revision"],
                },
                revision=rev,
                expected=200,
            )
        rb = api(p, org, "imports/" + batch)
        api(
            p,
            org,
            "imports/" + batch + "/rollback",
            req,
            revision=rb["revision"],
            expected=202,
        )
        rolled = poll(p, org, batch, "rolled_back", "rollback")
        assert rolled["job"]["phase"] == "done" and ledger(p, org, imported) == "0.00"
        passed()

        start("viewer-read-only-and-revocation")
        _, v, email = register(b, "ob-viewer")
        accept(v, invite(p, org, email, "viewer"))
        view(v, org, pay2)
        expect(button(v, "Allocate existing payment")).to_have_count(0)
        loc(v, org, "obligations/new")
        expect(v.get_by_text("Read-only access.", exact=False)).to_be_visible()
        snap(v, "denied")
        api(
            v,
            org,
            "obligations",
            {
                "direction": "payable",
                "currency": "USD",
                "counterparty": "Synthetic denied",
                "total_amount": "2",
            },
            expected=403,
        )
        other = company(p, "Independent synthetic workspace")
        api(p, other, "obligations/" + pay2, expected=404)
        user = next(
            m for m in api(p, org, "memberships")["items"] if m["email"] == email
        )
        api(p, org, "memberships/" + user["id"], {"revoke": True}, method="PATCH")
        api(v, org, "obligations/" + pay2, expected=404)
        passed()

        start("mobile-focus-and-stale-review-recovery")
        ed.set_viewport_size({"width": 390, "height": 844})
        mobil = create(ed, org, "receivable", "Sample mobile commitment", "9")
        mt = record(p, org, usd, "5", "Synthetic mobile receipt", "operating_revenue")
        choose(ed, org, mobil, mt, "5")
        button(ed, "Review allocation").click()
        dlg = ed.get_by_role("dialog")
        expect(dlg).to_be_visible()
        old = data(p, org, mobil)
        api(
            p,
            org,
            "obligations/" + mobil,
            {"due_on": "2024-04-09", "reason": "Updated in another reviewed session"},
            method="PATCH",
            revision=old["revision"],
        )
        with ed.expect_response(
            lambda r: r.url.endswith("/settlements") and r.request.method == "POST"
        ) as rr:
            dlg.get_by_role("button", name="Confirm", exact=True).click()
        assert rr.value.status == 412
        expect(
            ed.get_by_text("Current records were requested again.", exact=False)
        ).to_be_visible()
        expect(
            ed.get_by_role("heading", name="Sample mobile commitment")
        ).to_be_visible()
        snap(ed, "stale")
        validate(p, org, mobil, "open", "0", "9")
        attach(ed, org, mobil, mt, "5", visual=True)
        validate(p, org, mobil, "partially_settled", "5", "4")
        view(ed, org, mobil)
        snap(ed, "detail")
        passed()
        assert len(ALL_CASES) == 12
        b.close()


if __name__ == "__main__":
    try:
        (SCREENSHOTS / "obligations-failure.json").unlink(missing_ok=True)
        main()
    except Exception as e:
        (SCREENSHOTS / "obligations-failure.json").write_text(
            json.dumps(
                {"stage": "05.6", "case": CASE, "exception_class": type(e).__name__}
            )
            + "\n"
        )
        raise SystemExit(
            f"OBLIGATION FLOW failed: {CASE} ({type(e).__name__}); see sanitized diagnostic."
        ) from None
