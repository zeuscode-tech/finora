"""Disposable disabled-mode browser probe; no provider or synthetic test endpoint."""
import json
import os
from pathlib import Path
import re
import subprocess
from urllib.parse import urlsplit

from playwright.sync_api import Error, expect, sync_playwright
from assistant_flows import visit
from banking_flows import landing
from billing_flows import billing_screen, dashboard
from foundation_support import BASE, register, company
from relationship_flows import api

OUT = Path("stage10-disabled-checkpoint.json")


def keyboard_follow(page, link):
    expect(link).to_be_visible()
    for _ in range(80):
        page.keyboard.press("Tab")
        if link.evaluate("e => e === document.activeElement"):
            break
    else:
        raise AssertionError("Keyboard traversal did not reach import fallback")
    assert link.evaluate("e => e.matches(':focus-visible')")
    page.keyboard.press("Enter")
    page.wait_for_url(re.compile(r"/imports/new$"))
    expect(page.get_by_role("main").get_by_role("heading").first).to_be_visible()


def run():
    if os.getenv("FINORA_STAGE10_DISABLED_DISPOSABLE") != "1" or urlsplit(BASE).hostname != "localhost":
        raise RuntimeError("Explicit disposable loopback stack required")
    checks = {}
    manifest = {"status": "incomplete", "checks": checks, "unsupported": [
        "authorized expired private report", "production-shaped runtime evidence",
        "backend-service failure and UI recovery",
    ]}
    try:
        manifest["checkout_sha"] = subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip()
        with sync_playwright() as pw:
            browser = pw.chromium.launch(headless=True, executable_path=os.getenv("FINORA_TEST_CHROMIUM") or None)
            _, p, _ = register(browser, "stage10-disabled")
            org = company(p, "Stage 10 Disabled Integrations")
            landing(p, org)
            assert api(p, org, "integrations/capabilities")["mode"] == "disabled"
            expect(p.get_by_text("Bank connections are unavailable.", exact=True)).to_be_visible()
            expect(p.get_by_role("button", name="Connect a bank")).to_have_count(0)
            keyboard_follow(p, p.get_by_role("link", name="Import a statement", exact=True))
            checks["disabled_bank_keyboard_import"] = "passed"

            visit(p, org)
            caps = api(p, org, "assistant/capabilities")
            assert caps["enabled"] is False and caps["external_enabled"] is False
            expect(p.get_by_role("heading", name="Assistant disabled")).to_be_visible()
            expect(p.get_by_label("Your question")).to_have_count(0)
            checks["assistant_disabled_no_external"] = "passed"

            billing_screen(p, org)
            reply = dashboard(p, org)
            assert reply.status == 200 and reply.json()["mode"] == "legacy_unmetered"
            expect(p.get_by_role("button", name="Review local checkout")).to_have_count(0)
            expect(p.get_by_text("No invoice records yet.")).to_be_visible()
            checks["billing_disabled_no_checkout"] = "passed"

            # This context is a separate device; it has no member cookie.
            stranger = browser.new_context()
            try:
                path = f"{BASE}/api/v1/organizations/{org}/billing"
                assert stranger.request.get(path).status in (401, 403, 404)
            finally:
                stranger.close()
            checks["anonymous_billing_denied"] = "passed"

            mobile = browser.new_context(
                viewport={"width": 390, "height": 844}, has_touch=True, is_mobile=True,
                storage_state=p.context.storage_state(),
            )
            try:
                touch = mobile.new_page()
                landing(touch, org)
                assert touch.evaluate("document.documentElement.scrollWidth <= innerWidth")
                link = touch.get_by_role("link", name="Import a statement", exact=True)
                link.tap()
                touch.wait_for_url(re.compile(r"/imports/new$"))
                expect(touch.get_by_role("main").get_by_role("heading").first).to_be_visible()
            finally:
                mobile.close()
            checks["mobile_touch_import_fallback"] = "passed"

            # Real browser connectivity toggle; no intercepted/mocked HTTP response.
            p.context.set_offline(True)
            try:
                try:
                    p.reload(wait_until="domcontentloaded")
                except Error as exc:
                    if "ERR_INTERNET_DISCONNECTED" not in str(exc):
                        raise
                else:
                    raise AssertionError("Offline reload unexpectedly succeeded")
            finally:
                p.context.set_offline(False)
            landing(p, org)
            expect(p.get_by_text("Bank connections are unavailable.", exact=True)).to_be_visible()
            keyboard_follow(p, p.get_by_role("link", name="Import a statement", exact=True))
            checks["browser_connectivity_failure_and_recovery"] = "passed"
            browser.close()
    finally:
        OUT.write_text(json.dumps(manifest, indent=2) + "\n")
    # A subset is valuable evidence, never standalone Stage 10 journey acceptance.
    print(f"Disabled integration probe: {len(checks)} checks passed; journey remains incomplete.")


if __name__ == "__main__":
    run()
