"""Eleven authenticated historical FX journeys. No response mocking; demo reference data is preseeded."""

import os, re
from uuid import uuid4
from playwright.sync_api import expect, sync_playwright
from foundation_support import BASE, register, company, invite, accept, capture as snap
from relationship_flows import api, acct, record, matching
from transaction_flows import loc, button


def shot(p, name):
    for w in [1440, 1280, 768, 390]:
        p.set_viewport_size({"width": w, "height": 900 if w > 390 else 844})
        bad = p.locator(
            ".fx-panel strong,.fx-panel code,.finance-dialog button"
        ).evaluate_all(
            "(es)=>es.filter(e=>e.getClientRects().length && e.clientWidth && e.scrollWidth>e.clientWidth+1).map(e=>e.textContent)"
        )
        assert not bad, (name, w, bad)
    snap(p, "fx-" + name)


def open_tx(p, org, t):
    loc(p, org, "transactions/" + t["id"])
    expect(p.get_by_role("heading", name="Historical reporting value")).to_be_visible()


def edit(p, rate, reason, *, capture=False):
    button(p, "Enter manual FX rate").click()
    dlg = p.get_by_role("dialog")
    dlg.get_by_label("Rate (", exact=False).fill(rate)
    dlg.get_by_label("Reason (", exact=False).fill(reason)
    expect(dlg.get_by_text("Proposed:", exact=False)).to_be_visible()
    dlg.get_by_role("button", name="Review correction").click()
    if capture:
        shot(p, "override-confirmation")
        p.keyboard.press("Tab")
        assert dlg.evaluate("e=>e.contains(document.activeElement)")
    return dlg


def direct_fx(p, org, t, *, etag=None, rate="1.14"):
    return p.evaluate(
        """async v=>{const csrf=await(await fetch('/api/v1/auth/csrf')).json();
        const r=await fetch('/api/v1/organizations/'+v.org+'/exchange-rates/overrides',{method:'POST',credentials:'same-origin',
        headers:{'Content-Type':'application/json','X-CSRFToken':csrf.csrfToken,'Idempotency-Key':v.key,'If-Match':v.tag},
        body:JSON.stringify({transaction_id:v.id,reason:'Independent integration sample',rate:v.rate,rate_on:v.date})});return r.status}""",
        {
            "org": org,
            "id": t["id"],
            "rate": rate,
            "tag": etag or t["valuation"]["etag"],
            "date": t["valuation"]["business_date"],
            "key": str(uuid4()),
        },
    )


def main():
    with sync_playwright() as pw:
        b = pw.chromium.launch(
            headless=True, executable_path=os.getenv("FINORA_TEST_CHROMIUM") or None
        )
        oc, p, _ = register(b, "fx-owner")
        org = company(p, "Synthetic FX workshop")
        usd = acct(p, org, "USD bank")
        eur = acct(p, org, "EUR bank", ccy="EUR")
        loc(p, org, "exchange-rates")
        p.get_by_label("Source currency").select_option("EUR")
        p.get_by_label("Target currency").select_option("USD")
        p.get_by_label("Effective date").fill("2024-04-01")
        expect(p.get_by_text("1.10000000000000", exact=True)).to_be_visible()
        p.get_by_text("Source revision and digest").click()
        expect(p.get_by_text("fx-browser-fixture", exact=True)).to_be_visible()
        shot(p, "reference")
        print(
            "FX FLOW 1 passed: public reference register, direction/date/filter/provenance"
        )
        identity = record(p, org, usd, "5", "Synthetic identity entry")
        open_tx(p, org, identity)
        expect(p.get_by_text("1 USD = ", exact=False)).to_be_visible()
        expect(button(p, "Enter manual FX rate")).to_have_count(0)
        print("FX FLOW 2 passed: identity without external source")
        valued = record(p, org, eur, "100", "Synthetic valued receipt")
        open_tx(p, org, valued)
        expect(
            p.locator(".fx-panel").get_by_text("USD 110.00", exact=True)
        ).to_be_visible()
        assert (
            api(p, org, "accounts/" + eur["id"])["ledger_balance"]["amount"] == "100.00"
        )
        print("FX FLOW 3 passed: frozen dated conversion, native ledger retained")
        missing = record(p, org, eur, "20", "Synthetic missing receipt", day="02")
        loc(p, org, "exchange-rates")
        button(p, "Missing FX").click()
        expect(p.get_by_role("link", name="Synthetic missing receipt")).to_be_visible()
        shot(p, "missing-queue")
        p.get_by_role("link", name="Synthetic missing receipt").click()
        expect(
            p.locator(".fx-panel").get_by_text("Unavailable", exact=True)
        ).to_be_visible()
        print("FX FLOW 4 passed: real missing queue, no false zero")
        ec, e, email = register(b, "fx-editor")
        accept(e, invite(p, org, email, "editor"))
        open_tx(e, org, missing)
        dlg = edit(e, "1.20", "Reviewed missing FX evidence", capture=True)
        dlg.get_by_role("button", name="Confirm valuation").click()
        expect(dlg).to_have_count(0)
        e.reload()
        expect(
            e.locator(".fx-panel").get_by_text("USD 24.00", exact=True)
        ).to_be_visible()
        loc(e, org, "exchange-rates")
        button(e, "Missing FX").click()
        expect(
            e.get_by_text("No missing movements match these filters.")
        ).to_be_visible()
        print("FX FLOW 5 passed: Editor correction persisted and recovered queue")
        open_tx(p, org, valued)
        dlg = edit(p, "1.12", "Confirm corrected source record")
        dlg.get_by_role("button", name="Confirm valuation").click()
        expect(dlg).to_have_count(0)
        p.get_by_text("Valuation history (2)", exact=True).click()
        expect(
            p.get_by_role("heading", name="Valuation v1 · reference")
        ).to_be_visible()
        expect(p.get_by_role("heading", name="Valuation v2 · manual")).to_be_visible()
        shot(p, "history")
        print(
            "FX FLOW 6 passed: Owner correction retains original and updated evidence"
        )
        assert direct_fx(p, org, valued) == 412
        latest = api(p, org, "transactions/" + valued["id"])
        assert direct_fx(p, org, latest, rate="1e2") == 400
        assert (
            len(api(p, org, "transactions/" + valued["id"])["valuation"]["history"])
            == 2
        )
        button(p, "Enter manual FX rate").click()
        p.get_by_role("dialog").get_by_label("Rate (", exact=False).fill("1e2")
        expect(button(p, "Review correction")).to_be_disabled()
        button(p, "Cancel").click()
        expect(button(p, "Enter manual FX rate")).to_be_focused()
        print("FX FLOW 7 passed: bad precision and stale form do not modify history")
        outgoing = record(
            p, org, usd, "-110", "Synthetic outgoing transfer", kind="transfer"
        )
        incoming = record(p, org, eur, "100", "Synthetic incoming leg", kind="transfer")
        fee = record(
            p, org, usd, "-2", "Synthetic transfer fee", kind="operating_expense"
        )
        matching(p, org, outgoing, incoming, "1.10")
        open_tx(p, org, incoming)
        expect(p.get_by_text("Transfer evidence changed.", exact=False)).to_be_visible()
        button(p, "Review dated evidence").click()
        p.get_by_role("dialog").get_by_label("Reason (", exact=False).fill(
            "Apply confirmed execution quote"
        )
        button(p, "Review correction").click()
        button(p, "Confirm valuation").click()
        expect(p.get_by_role("dialog")).to_have_count(0)
        loc(p, org, "transfers")
        expect(p.get_by_text("Translation effect: 0.00", exact=False)).to_be_visible()
        shot(p, "cross-currency")
        assert (
            api(p, org, "transactions/" + fee["id"])["valuation"]["current"][
                "base_amount"
            ]
            == "-2.00"
        )
        print(
            "FX FLOW 8 passed: execution vs reporting, zero translation effect, separate fee"
        )
        vc, v, email = register(b, "fx-viewer")
        accept(v, invite(p, org, email, "viewer"))
        open_tx(v, org, valued)
        expect(button(v, "Enter manual FX rate")).to_have_count(0)
        v.get_by_text("Valuation history (2)").click()
        shot(v, "viewer")
        assert direct_fx(v, org, latest) == 403
        print("FX FLOW 9 passed: viewer reads history and cannot mutate")
        second = company(p, "Separate FX workspace")
        loc(p, second, "exchange-rates")
        button(p, "Posting valuations").click()
        expect(p.get_by_text("No matching evidence.")).to_be_visible()
        assert api(p, second, "transactions/" + valued["id"], expected=404)
        assert direct_fx(p, second, valued) == 404
        p.get_by_label("Switch organization").select_option(org)
        print(
            "FX FLOW 10 passed: workspace switch and direct private foreign access denied"
        )
        mob = record(e, org, eur, "-0.05", "Synthetic mobile expense", day="03")
        e.set_viewport_size({"width": 390, "height": 844})
        open_tx(e, org, mob)
        dlg = edit(e, "1.10000000000000", "Mobile reviewed source evidence")
        dlg.get_by_role("button", name="Confirm valuation").click()
        expect(dlg).to_have_count(0)
        e.reload()
        expect(
            e.locator(".fx-panel").get_by_text("USD -0.06", exact=True)
        ).to_be_visible()
        shot(e, "mobile-correction")
        print("FX FLOW 11 passed: mobile correction, exact negative half-even result")
        for c in [oc, ec, vc]:
            c.close()
        b.close()


if __name__ == "__main__":
    main()
