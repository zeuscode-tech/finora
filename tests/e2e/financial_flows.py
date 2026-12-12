"""Eight real authenticated PostgreSQL journeys; social/email identities are synthetic."""

import os
import re
from playwright.sync_api import expect, sync_playwright
from foundation_support import BASE, register, company, invite, accept, capture


def view(page, org):
    page.goto(f"{BASE}/o/{org}/accounts")
    expect(
        page.get_by_role("heading", name="Financial accounts", exact=True)
    ).to_be_visible()


def account(page, org, name, currency, amount, *, kind="bank", mobile=False):
    view(page, org)
    page.get_by_role("link", name="Add account", exact=True).click()
    page.get_by_role("textbox", name="Account name", exact=True).fill(name)
    page.get_by_label("Account type").select_option(kind)
    page.get_by_label("Account currency").select_option(currency)
    page.get_by_label("Opening date").fill("2020-01-01")
    page.get_by_label("Opening balance").fill(amount)
    if name == "Operating bank":
        capture(page, "accounts-create")
    page.get_by_role("button", name="Review account").click()
    expect(page.get_by_role("heading", name="Review account")).to_be_visible()
    page.get_by_role("button", name="Create account", exact=True).click()
    page.wait_for_url(re.compile(r"/accounts/[0-9a-f-]{36}$"))
    expect(page.get_by_role("heading", name=name, exact=True)).to_be_visible()
    if mobile:
        assert page.evaluate(
            "document.documentElement.scrollWidth <= window.innerWidth"
        )
    return page.url


def main():
    with sync_playwright() as pw:
        browser = pw.chromium.launch(
            headless=True, executable_path=os.getenv("FINORA_TEST_CHROMIUM") or None
        )
        oc, owner, _ = register(browser, "finance-owner")
        org = company(owner, "Atlas Financial Demo")
        view(owner, org)
        expect(owner.get_by_text("No financial accounts yet")).to_be_visible()
        capture(owner, "accounts-empty")
        usd = account(owner, org, "Operating bank", "USD", "1000")
        owner.reload()
        expect(
            owner.locator(".stock")
            .filter(has=owner.get_by_text("Opening balance", exact=True))
            .get_by_text("USD 1,000.00", exact=True)
        ).to_be_visible()
        expect(owner.get_by_text("Not recorded", exact=True)).to_be_visible()
        owner.get_by_role("button", name="Edit account").click()
        owner.get_by_role("textbox", name="Account name", exact=True).fill(
            "Operating bank USD"
        )
        owner.get_by_role("button", name="Save name").click()
        expect(owner.get_by_role("heading", name="Operating bank USD")).to_be_visible()
        print(
            "FINANCIAL FLOW 1 passed: create USD 1000, refresh persistence and rename"
        )

        account(owner, org, "Euro reserve", "EUR", "80.90")
        view(owner, org)
        totals = owner.get_by_role("region", name="Opening totals")
        expect(totals.get_by_text("USD 1,000.00", exact=True)).to_be_visible()
        expect(totals.get_by_text("EUR 80.90", exact=True)).to_be_visible()
        expect(totals.locator("strong")).to_have_count(2)
        capture(owner, "accounts-list")
        owner.get_by_label("Currency", exact=True).select_option("EUR")
        expect(owner.get_by_role("link", name="Operating bank USD")).to_have_count(0)
        expect(owner.get_by_role("link", name="Euro reserve")).to_be_visible()
        print("FINANCIAL FLOW 2 passed: separate EUR/USD opening totals and filtering")

        ec, editor, email = register(browser, "finance-editor")
        accept(editor, invite(owner, org, email, "editor"))
        edited = account(
            editor, org, "Merchant reserve", "KWD", "1.001", kind="processor"
        )
        editor.get_by_role("button", name="Record observation").click()
        editor.get_by_label("Observed amount (KWD)").fill("2.003")
        editor.get_by_label("Observed at (your local time)").fill("2024-02-01T12:30")
        capture(editor, "accounts-snapshot-form")
        editor.get_by_role("button", name="Save observation").click()
        expect(editor.locator(".observations").get_by_text("KWD 2.003")).to_be_visible()
        expect(
            editor.locator(".stock")
            .filter(has=editor.get_by_text("Opening balance", exact=True))
            .get_by_text("KWD 1.001", exact=True)
        ).to_be_visible()
        capture(editor, "accounts-detail")
        print(
            "FINANCIAL FLOW 3 passed: Editor created a KWD account and observed balance"
        )

        vc, viewer, email = register(browser, "finance-viewer")
        accept(viewer, invite(owner, org, email, "viewer"))
        view(viewer, org)
        expect(viewer.get_by_role("link", name="Add account")).to_have_count(0)
        viewer.goto(edited)
        expect(viewer.get_by_text("Read-only access", exact=True)).to_be_visible()
        for label in ["Edit account", "Archive account", "Record observation"]:
            expect(viewer.get_by_role("button", name=label)).to_have_count(0)
        capture(viewer, "accounts-viewer")
        viewer.goto(f"{BASE}/o/{org}/accounts/new")
        expect(viewer.get_by_text("Read-only access.", exact=False)).to_be_visible()
        print("FINANCIAL FLOW 4 passed: Viewer details and denied create screen")

        owner.goto(usd)
        archive = owner.get_by_role("button", name="Archive account")
        archive.click()
        dialog = owner.get_by_role("dialog", name="Archive this account?")
        expect(dialog).to_be_visible()
        owner.keyboard.press("Tab")
        assert dialog.evaluate("(d)=>d.contains(document.activeElement)")
        owner.keyboard.press("Escape")
        expect(dialog).to_have_count(0)
        expect(archive).to_be_focused()
        archive.click()
        capture(owner, "accounts-archive")
        owner.get_by_role("button", name="Confirm archive").click()
        expect(
            owner.get_by_text("Archived accounts keep their history", exact=False)
        ).to_be_visible()
        expect(owner.get_by_role("button", name="Record observation")).to_have_count(0)
        view(owner, org)
        owner.get_by_label("Account state").select_option("archived")
        expect(owner.get_by_role("link", name="Operating bank USD")).to_be_visible()
        print("FINANCIAL FLOW 5 passed: keyboard dialog, archive and archived filters")

        other = company(owner, "Other Workspace")
        view(owner, other)
        expect(owner.get_by_text("No financial accounts yet")).to_be_visible()
        owner.get_by_label("Switch organization").select_option(org)
        owner.wait_for_url("**/overview")
        owner.get_by_role("link", name="View financial accounts").click()
        expect(owner.get_by_role("link", name="Operating bank USD")).to_be_visible()
        assert (
            viewer.request.get(f"{BASE}/api/v1/organizations/{other}/accounts").status
            == 404
        )
        print("FINANCIAL FLOW 6 passed: scope changes on workspace switch")

        mc, mobile, _ = register(browser, "finance-mobile", mobile=True)
        moborg = company(mobile, "Mobile Studio")
        mobile_url = account(
            mobile, moborg, "Cash drawer", "JPY", "150", kind="cash", mobile=True
        )
        expect(
            mobile.locator(".stock")
            .filter(has=mobile.get_by_text("Opening balance", exact=True))
            .get_by_text("JPY 150", exact=True)
        ).to_be_visible()
        assert mobile.url == mobile_url
        print(
            "FINANCIAL FLOW 7 passed: mobile 390px account creation with zero-decimal JPY"
        )

        view(mobile, moborg)
        mobile.get_by_role("link", name="Add account", exact=True).click()
        mobile.get_by_role("textbox", name="Account name", exact=True).fill(
            "Invalid example"
        )
        mobile.get_by_label("Account currency").select_option("JPY")
        mobile.get_by_label("Opening date").fill("2020-01-01")
        mobile.get_by_label("Opening balance").fill("12.50")
        mobile.get_by_role("button", name="Review account").click()
        expect(mobile.get_by_role("main").get_by_role("alert")).to_contain_text(
            "0 fractional digits"
        )
        res = mobile.request.get(f"{BASE}/api/v1/organizations/{moborg}/accounts")
        assert (
            res.ok
            and len(res.json()["items"]) == 1
            and res.json()["items"][0]["name"] == "Cash drawer"
        )
        print(
            "FINANCIAL FLOW 8 passed: invalid JPY precision rejected without another account"
        )
        for ctx in [oc, ec, vc, mc]:
            ctx.close()
        browser.close()


if __name__ == "__main__":
    main()
