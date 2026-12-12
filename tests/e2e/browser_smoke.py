"""Real Chromium smoke and responsive captures against the running Compose stack."""

from pathlib import Path

from playwright.sync_api import sync_playwright, expect

BASE = "http://localhost:3000"
OUT = Path(__file__).parent / "screenshots"
OUT.mkdir(exist_ok=True)

with sync_playwright() as playwright:
    browser = playwright.chromium.launch(headless=True)
    page = browser.new_page(viewport={"width": 1440, "height": 900}, device_scale_factor=1)
    page.goto(BASE, wait_until="networkidle")
    assert page.get_by_role("heading", name="Know where your business cash stands.").is_visible()
    page.get_by_role("link", name="Create your workspace").click()
    page.wait_for_url("**/register")
    assert page.url.endswith("/register")
    page.goto(BASE + "/login")
    page.get_by_label("Work email").fill("smoke@example.test")
    page.get_by_label("Password").fill("Safe long passphrase #927")
    page.get_by_role("button", name="Welcome back").click()
    page.wait_for_url("**/onboarding")
    page.goto(BASE + "/organizations")
    page.get_by_role("link", name="Smoke Company", exact=False).click()
    page.wait_for_url("**/overview")
    expect(page.get_by_text("No consolidated financial results are available.", exact=False)).to_be_visible()
    overview_url = page.url
    for width in (1440, 1280, 768, 390):
        page.set_viewport_size({"width": width, "height": 900})
        page.goto(overview_url, wait_until="networkidle")
        expect(page.get_by_role("heading", name="Welcome to Finora")).to_be_visible()
        assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth"), f"Horizontal page overflow at {width}px"
        page.screenshot(path=str(OUT / f"overview-{width}.png"), full_page=True)
    page.set_viewport_size({"width": 390, "height": 844})
    page.goto(BASE + "/login")
    assert page.get_by_label("Work email").is_visible()
    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth"), "Mobile login overflow"
    page.screenshot(path=str(OUT / "login-390.png"), full_page=True)
    page.goto(overview_url)
    page.get_by_role("button", name="Toggle menu").click()
    assert page.get_by_role("link", name="All organizations").last.is_visible()
    browser.close()
print("Chromium smoke passed: landing, login, organization, responsive overview and mobile menu")
