"""Eight browser journeys against real Compose services and Mailpit.

Run after migrations and the HTTP smoke. No backend response is mocked.
"""

import json
import re
import time
import urllib.request
from pathlib import Path
from uuid import uuid4

from playwright.sync_api import expect, sync_playwright

BASE = "http://localhost:3000"
MAIL = "http://localhost:8025/api/v1"
PASSWORD = "Safe long passphrase #927"
RUN = uuid4().hex[:10]
SCREENSHOTS = Path(__file__).parent / "screenshots"
SCREENSHOTS.mkdir(exist_ok=True)


def capture(page, name, widths=(1440, 1280, 768, 390)):
    for width in widths:
        page.set_viewport_size({"width": width, "height": 900 if width > 390 else 844})
        assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth"), f"Overflow: {name} at {width}px"
        page.screenshot(path=str(SCREENSHOTS / f"{name}-{width}.png"), full_page=True)
    page.set_viewport_size({"width": 1440, "height": 900})


def email_token(recipient, path):
    for _ in range(30):
        with urllib.request.urlopen(f"{MAIL}/messages", timeout=10) as response:
            messages = json.load(response).get("messages", [])
        for message in messages:
            if recipient.lower() not in json.dumps(message.get("To", [])).lower():
                continue
            with urllib.request.urlopen(f"{MAIL}/message/{message['ID']}", timeout=10) as response:
                body = json.load(response).get("Text", "")
            match = re.search(rf"/{path}\?token=([^\s]+)", body)
            if match:
                return match.group(1)
        time.sleep(1)
    raise AssertionError(f"No {path} message for {recipient}")


def register(browser, name, *, mobile=False):
    email = f"{name}-{RUN}@example.test"
    context = browser.new_context(viewport={"width": 390 if mobile else 1440, "height": 844 if mobile else 900})
    page = context.new_page()
    page.goto(BASE + "/register")
    page.get_by_label("Work email").fill(email)
    page.get_by_label("Password").fill(PASSWORD)
    page.get_by_role("button", name="Create your account").click()
    expect(page.get_by_text("Check your email for a verification link.")).to_be_visible()
    token = email_token(email, "verify-email")
    page.goto(BASE + "/verify-email?token=" + token)
    page.get_by_role("button", name="Verify your email").click()
    page.wait_for_url("**/verification-success")
    page.goto(BASE + "/login")
    login(page, email)
    return context, page, email


def login(page, email, password=PASSWORD):
    page.goto(BASE + "/login")
    page.get_by_label("Work email").fill(email)
    page.get_by_label("Password").fill(password)
    page.get_by_role("button", name="Welcome back").click()
    page.wait_for_url("**/onboarding")


def company(page, name):
    page.goto(BASE + "/onboarding")
    page.get_by_label("Company name").fill(name)
    page.get_by_role("button", name="Create company").click()
    page.wait_for_url(re.compile(r"/o/[0-9a-f-]+/overview$"))
    expect(page.get_by_text("No balances or financial results are available.", exact=False)).to_be_visible()
    return page.url.split("/o/")[1].split("/")[0]


def invite(owner_page, org_id, email, role):
    owner_page.goto(f"{BASE}/o/{org_id}/team")
    owner_page.get_by_role("button", name="Invite employee").click()
    owner_page.get_by_label("Email", exact=True).fill(email)
    owner_page.get_by_label("Role").select_option(role)
    owner_page.get_by_role("button", name="Confirm").click()
    expect(owner_page.get_by_role("cell", name=email)).to_be_visible()
    return email_token(email, "invitation")


def accept(page, token):
    page.goto(BASE + "/invitation?token=" + token)
    page.get_by_role("button", name="Accept invitation").click()
    page.wait_for_url("**/organizations")


with sync_playwright() as playwright:
    browser = playwright.chromium.launch(headless=True)
    owner_context, owner, owner_email = register(browser, "owner")
    first = company(owner, "Finora QA One")
    capture(owner, "empty-overview")
    owner.goto(BASE + "/")
    expect(owner.get_by_role("heading", name="Know where your business cash stands.")).to_be_visible()
    capture(owner, "landing")
    owner.goto(BASE + "/register")
    expect(owner.get_by_role("heading", name="Create your account")).to_be_visible()
    capture(owner, "registration")
    owner.goto(BASE + "/onboarding")
    expect(owner.get_by_role("heading", name="Create your company")).to_be_visible()
    capture(owner, "company-onboarding")
    owner.goto(f"{BASE}/o/{first}/team")
    expect(owner.get_by_role("heading", name="Team")).to_be_visible()
    capture(owner, "team")
    owner.goto(f"{BASE}/o/{first}/settings")
    expect(owner.get_by_role("heading", name="Organization settings")).to_be_visible()
    capture(owner, "settings")
    print("FLOW 1 passed: registration, email verification, company, empty dashboard")

    owner.goto(BASE + "/organizations")
    owner.get_by_role("link", name="Create company").click()
    second = company(owner, "Finora QA Two")
    owner.get_by_label("Switch organization").select_option(first)
    owner.wait_for_url(f"**/o/{first}/overview")
    expect(owner.get_by_text("Overview / Finora QA One")).to_be_visible()
    owner.get_by_label("Switch organization").select_option(second)
    owner.wait_for_url(f"**/o/{second}/overview")
    expect(owner.get_by_text("Overview / Finora QA Two")).to_be_visible()
    print("FLOW 2 passed: second company and isolated organization switch")

    editor_context, editor, editor_email = register(browser, "editor")
    token = invite(owner, first, editor_email, "editor")
    accept(editor, token)
    editor.goto(f"{BASE}/o/{first}/overview")
    expect(editor.get_by_text("Overview / Finora QA One")).to_be_visible()
    print("FLOW 3 passed: editor invitation email and access")

    viewer_context, viewer, viewer_email = register(browser, "viewer")
    token = invite(owner, first, viewer_email, "viewer")
    accept(viewer, token)
    viewer.goto(f"{BASE}/o/{first}/overview")
    expect(viewer.get_by_text("Overview / Finora QA One")).to_be_visible()
    expect(viewer.get_by_role("link", name="Team")).to_have_count(0)
    denied = viewer.request.get(f"{BASE}/api/v1/organizations/{first}/memberships")
    assert denied.status in (403, 404), denied.status
    print("FLOW 4 passed: viewer read-only access and owner endpoint denied")

    owner.goto(f"{BASE}/o/{first}/team")
    row = owner.get_by_role("row").filter(has=owner.get_by_role("cell", name=editor_email))
    row.get_by_role("button", name="Revoke", exact=True).click()
    owner.get_by_role("button", name="Confirm").click()
    expect(row.get_by_role("cell", name="revoked")).to_be_visible()
    denied = editor.request.get(f"{BASE}/api/v1/organizations/{first}")
    assert denied.status in (403, 404), denied.status
    editor.goto(f"{BASE}/o/{first}/overview")
    editor.wait_for_url("**/organizations")
    print("FLOW 5 passed: active editor session immediately denied after revocation")

    old_session = owner_context.new_page()
    expect(old_session.request.get(f"{BASE}/api/v1/organizations/{first}")).to_be_ok()
    recovery = browser.new_context().new_page()
    recovery.goto(BASE + "/forgot-password")
    recovery.get_by_label("Work email").fill(owner_email)
    recovery.get_by_role("button", name="Reset your password").click()
    expect(recovery.get_by_text("If the account is eligible", exact=False)).to_be_visible()
    reset_token = email_token(owner_email, "reset-password")
    recovery.goto(BASE + "/reset-password?token=" + reset_token)
    recovery.get_by_label("Password").fill("Another safe passphrase #927")
    recovery.get_by_role("button", name="Set a new password").click()
    recovery.wait_for_url("**/reset-success")
    assert old_session.request.get(f"{BASE}/api/v1/organizations/{first}").status in (401, 403)
    login(recovery, owner_email, "Another safe passphrase #927")
    print("FLOW 6 passed: email reset, new login and prior session invalidation")

    mobile_context, mobile, _ = register(browser, "mobile", mobile=True)
    mobile_org = company(mobile, "Finora Mobile QA")
    mobile.get_by_role("button", name="Toggle menu").click()
    expect(mobile.get_by_role("link", name="All organizations").last).to_be_visible()
    assert mobile.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
    print("FLOW 7 passed: mobile registration, verification, onboarding and menu")

    outsider_context, outsider, _ = register(browser, "outsider")
    assert outsider.request.get(f"{BASE}/api/v1/organizations/{first}").status in (403, 404)
    assert outsider.request.get(f"{BASE}/api/v1/organizations/{first}/memberships").status in (403, 404)
    outsider.goto(f"{BASE}/o/{first}/team")
    expect(outsider.get_by_role("heading", name="Access denied")).to_be_visible()
    capture(outsider, "permission-denied")
    outsider.goto(f"{BASE}/o/{first}/overview")
    outsider.wait_for_url("**/organizations")
    print("FLOW 8 passed: forged organization URL and API access denied")

    for context in (owner_context, editor_context, viewer_context, mobile_context, outsider_context):
        context.close()
    browser.close()
