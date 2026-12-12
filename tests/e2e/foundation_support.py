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
    expect(page.get_by_text("No consolidated financial results are available.", exact=False)).to_be_visible()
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


