"""Nine real browser journeys, synthetic fixtures only. No intercepted successes or DB setup."""

import os, re
from playwright.sync_api import expect, sync_playwright
from foundation_support import register, company, invite, accept, capture, BASE
from financial_flows import account


def loc(page, org, path):
    page.goto(f"{BASE}/o/{org}/{path}")


def button(page, name):
    return page.get_by_role("button", name=name, exact=True)


def movement(page, org, aid, direction, amount, desc, *, screens=False):
    loc(page, org, "transactions")
    page.get_by_role("link", name="Add transaction", exact=True).click()
    page.get_by_label("Financial account", exact=True).select_option(aid)
    page.get_by_label("Direction").select_option(direction)
    page.get_by_label("Amount (USD)", exact=True).fill(amount)
    page.get_by_label("Effective local time").fill("2024-04-01T10:00")
    page.get_by_label("Description", exact=True).fill(desc)
    if screens:
        page.get_by_label("Counterparty (optional)").fill("Example customer")
        capture(page, "transactions-create")
    button(page, "Review movement").click()
    button(page, "Post movement").click()
    page.wait_for_url(re.compile(r"/transactions/[0-9a-f-]{36}$"))
    expect(page.get_by_role("heading", name=desc, exact=True)).to_be_visible()
    if screens:
        expect(
            page.get_by_text("Counterparty: Example customer", exact=True)
        ).to_be_visible()
    return page.url.rsplit("/", 1)[1]


def main():
    with sync_playwright() as pw:
        browser = pw.chromium.launch(
            headless=True, executable_path=os.getenv("FINORA_TEST_CHROMIUM") or None
        )
        oc, owner, _ = register(browser, "mov-owner")
        org = company(owner, "Demo Workshop")
        aid = account(owner, org, "Business cash", "USD", "1000").rsplit("/", 1)[1]
        loc(owner, org, "transactions")
        expect(
            owner.get_by_role("heading", name="No matching movements")
        ).to_be_visible()
        inc = movement(
            owner, org, aid, "inflow", "200", "Customer deposit", screens=True
        )
        owner.reload()
        expect(owner.get_by_text("USD 1,200.00", exact=True)).to_be_visible()
        print("TRANSACTION FLOW 1 passed: signed inflow, refresh and ledger")
        exp = movement(owner, org, aid, "outflow", "80", "Office supplies")
        expect(owner.get_by_text("USD 1,120.00", exact=True)).to_be_visible()
        print("TRANSACTION FLOW 2 passed: outflow and ledger")
        ec, editor, email = register(browser, "mov-editor")
        accept(editor, invite(owner, org, email, "editor"))
        loc(editor, org, "categories")
        button(editor, "Add category").click()
        editor.get_by_label("Category name").fill("Supplies")
        editor.get_by_label("Category kind").select_option("operating_expense")
        button(editor, "Save category").click()
        expect(editor.get_by_text("Supplies", exact=True)).to_be_visible()
        button(editor, "Rename Supplies").click()
        editor.get_by_label("Category name").fill("Office")
        button(editor, "Save category").click()
        expect(button(editor, "Archive Office")).to_be_visible()
        capture(editor, "transactions-categories")
        loc(editor, org, "transactions/" + exp)
        button(editor, "Edit classification").click()
        editor.get_by_label("Kind 1", exact=True).select_option("operating_expense")
        editor.get_by_label("Category 1", exact=True).select_option(label="Office")
        editor.get_by_label("Reason for classification").fill("Matched invoice")
        button(editor, "Save classification").click()
        expect(
            editor.get_by_role("heading", name="Revision 2", exact=True)
        ).to_be_visible()
        print("TRANSACTION FLOW 3 passed: Editor category and classification")
        button(editor, "Edit classification").click()
        button(editor, "Split amount").click()
        editor.get_by_label("Signed amount 1").fill("-75")
        editor.get_by_label("Signed amount 2").fill("-5")
        editor.get_by_label("Kind 2").select_option("nonoperating_cash")
        editor.get_by_label("Reason for classification").fill("Split reviewed")
        expect(editor.get_by_text("Remaining: 0.00 USD", exact=False)).to_be_visible()
        capture(editor, "transactions-split")
        button(editor, "Save classification").click()
        expect(
            editor.get_by_role("heading", name="Revision 3", exact=True)
        ).to_be_visible()
        expect(editor.get_by_text("Split reviewed", exact=False)).to_be_visible()
        capture(editor, "transactions-detail")
        print(
            "TRANSACTION FLOW 4 passed: exact split, reason and immutable version history"
        )
        loc(owner, org, "transactions/" + inc)
        button(owner, "Void movement").click()
        dlg = owner.get_by_role("dialog")
        expect(dlg).to_be_visible()
        owner.keyboard.press("Tab")
        assert dlg.evaluate("(d)=>d.contains(document.activeElement)")
        capture(owner, "transactions-compensation")
        button(owner, "Cancel").click()
        expect(button(owner, "Void movement")).to_be_focused()
        button(owner, "Void movement").click()
        owner.get_by_label("Void reason").fill("Wrong deposit")
        button(owner, "Confirm compensation").click()
        expect(owner.get_by_text("USD 920.00", exact=True)).to_be_visible()
        owner.get_by_role("link", name="Compensating movement").click()
        expect(owner.get_by_role("link", name="Original movement")).to_be_visible()
        print("TRANSACTION FLOW 5 passed: compensating event, timeline and ledger")
        vc, viewer, email = register(browser, "mov-viewer")
        accept(viewer, invite(owner, org, email, "viewer"))
        loc(viewer, org, "transactions/" + exp)
        expect(viewer.get_by_role("heading", name="Source evidence")).to_be_visible()
        expect(button(viewer, "Edit classification")).to_have_count(0)
        expect(button(viewer, "Void movement")).to_have_count(0)
        loc(viewer, org, "transactions")
        expect(viewer.get_by_role("link", name="Add transaction")).to_have_count(0)
        loc(viewer, org, "categories")
        expect(button(viewer, "Add category")).to_have_count(0)
        print("TRANSACTION FLOW 6 passed: read-only Viewer")
        other = company(owner, "Second Workshop")
        loc(owner, other, "transactions")
        expect(
            owner.get_by_role("heading", name="No matching movements")
        ).to_be_visible()
        assert (
            owner.request.get(
                f"{BASE}/api/v1/organizations/{other}/transactions/{exp}"
            ).status
            == 404
        )
        owner.get_by_label("Switch organization").select_option(org)
        owner.wait_for_url("**/" + org + "/overview")
        loc(owner, org, "transactions")
        expect(owner.get_by_text("Office supplies", exact=True)).to_be_visible()
        button(owner, "Needs classification").click()
        expect(owner.get_by_text("Office supplies", exact=True)).to_have_count(0)
        button(owner, "Needs classification").click()
        expect(owner.get_by_text("Office supplies", exact=True)).to_be_visible()
        capture(owner, "transactions-list")
        print("TRANSACTION FLOW 7 passed: org switch, scoped history and queue")
        editor.set_viewport_size({"width": 390, "height": 844})
        mid = movement(editor, org, aid, "outflow", "55", "Mobile entry")
        button(editor, "Edit classification").click()
        editor.get_by_label("Kind 1").select_option("loan_principal")
        editor.get_by_label("Reason for classification").fill("Unresolved reference")
        button(editor, "Save classification").click()
        expect(
            editor.get_by_text("Unverified relationships:", exact=False)
        ).to_be_visible()
        assert editor.evaluate("document.documentElement.scrollWidth<=innerWidth")
        print("TRANSACTION FLOW 8 passed: mobile entry and classification")
        loc(editor, org, "transactions/new")
        editor.get_by_label("Financial account", exact=True).select_option(aid)
        editor.get_by_label("Amount (USD)").fill("1.001")
        editor.get_by_label("Description").fill("Must not persist")
        button(editor, "Review movement").click()
        expect(
            editor.get_by_text("This currency allows 2 fractional digits.")
        ).to_be_visible()
        loc(editor, org, "transactions/" + mid)
        button(editor, "Edit classification").click()
        editor.get_by_label("Signed amount 1").fill("-54")
        editor.get_by_label("Reason for classification").fill("Invalid split")
        button(editor, "Save classification").click()
        expect(
            editor.get_by_text("Allocate the full movement and explain the change.")
        ).to_be_visible()
        assert (
            editor.request.get(
                f"{BASE}/api/v1/organizations/{org}/transactions/{mid}"
            ).json()["current_revision"]
            == 2
        )
        assert (
            len(
                editor.request.get(
                    f"{BASE}/api/v1/organizations/{org}/transactions"
                ).json()["items"]
            )
            == 4
        )
        loc(owner, org, "accounts/" + aid)
        expect(owner.get_by_test_id("recorded-ledger")).to_have_text("USD 865.00")
        capture(owner, "transactions-account-ledger")
        loc(owner, org, "categories")
        button(owner, "Archive Office").click()
        button(owner, "Confirm archive").click()
        expect(owner.get_by_text("Archived", exact=True)).to_be_visible()
        print(
            "TRANSACTION FLOW 9 passed: invalid precision and invalid allocation do not persist"
        )
        for c in (vc, ec, oc):
            c.close()
        browser.close()


if __name__ == "__main__":
    main()
