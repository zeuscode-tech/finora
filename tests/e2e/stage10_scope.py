"""Stage 10 scoped race: defer an authentic authenticated response during SPA switch.

The harness never invents an HTTP response. Captured bytes stay in process memory
and were returned by the disposable API using the real user's active session.
"""
from playwright.sync_api import Error, expect
from urllib.parse import urlsplit

from financial_flows import account
from foundation_support import company
from transaction_flows import loc


def delayed_account_switch(page):
    first = company(page, "Stage 10 Response Race Old")
    second = company(page, "Stage 10 Response Race New")
    old_name = "Private Old Cash 1987"
    new_name = "Private New Cash 4732"
    account(page, first, old_name, "USD", "1987")
    account(page, second, new_name, "USD", "4732")
    # Establish that both independent fixture values were actually shown.
    for org, name in ((first, old_name), (second, new_name)):
        loc(page, org, "accounts")
        expect(page.get_by_role("link", name=name, exact=True)).to_be_visible()
    held = []
    old_path = f"/api/v1/organizations/{first}/accounts"
    next_path = f"/o/{second}"
    old_failures = []
    original_responses = []

    def url_matches(url):
        return urlsplit(url).path == old_path

    def hold(route):
        if route.request.method != "GET":
            route.continue_()
            return
        response = route.fetch(timeout=15000)
        assert response.status == 200, "old authenticated account listing did not succeed"
        assert old_name in response.text() and new_name not in response.text()
        held.append((route, response))

    def failed(request):
        if url_matches(request.url):
            old_failures.append(request.failure or "")

    def responded(response):
        if url_matches(response.url):
            original_responses.append(response.status)

    page.route(url_matches, hold)
    page.on("requestfailed", failed)
    page.on("response", responded)
    try:
        loc(page, first, "accounts")
        # Same document must remain alive across the organization switch.
        page.evaluate("""({scope, marker}) => {
          const state = {leaked: false};
          const inspect = () => {
            const main = document.querySelector("main");
            if (location.pathname.startsWith(scope + "/") &&
                main?.innerText.includes(marker)) state.leaked = true;
          };
          const obs = new MutationObserver(inspect);
          obs.observe(document.documentElement, {subtree:true, childList:true, characterData:true});
          window.__finoraStage10Scope = {state, obs, inspect};
        }""", {"scope": next_path, "marker": old_name})
        # React shell fetches independently; require the accounts response to be
        # held before using the actual workspace selector. No status is mocked.
        for _ in range(80):
            if held:
                break
            page.wait_for_timeout(100)
        assert held, "real old workspace response was not held before navigation"
        assert not original_responses, "old response already reached the UI"
        switch = page.get_by_label("Switch organization")
        expect(switch.locator(f"option[value='{second}']")).to_have_count(1)
        switch.select_option(second)
        page.wait_for_url(f"**{next_path}/overview")
        assert page.evaluate("Boolean(window.__finoraStage10Scope)")
        page.get_by_role("link", name="Accounts", exact=True).click()
        page.wait_for_url(f"**{next_path}/accounts")
        expect(page.get_by_role("link", name=new_name, exact=True)).to_be_visible()
        for route, response in held:
            try:
                route.fulfill(response=response)
            except Error:
                # Abort is valid, but verify the browser observed cancellation.
                if not old_failures:
                    raise
        for _ in range(60):
            if original_responses or old_failures:
                break
            page.wait_for_timeout(100)
        assert original_responses or old_failures, "old response did not reach or cancel at browser"
        page.evaluate("() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)))")
        expect(page.get_by_role("link", name=old_name, exact=True)).to_have_count(0)
        expect(page.get_by_role("link", name=new_name, exact=True)).to_be_visible()
        assert page.evaluate("""() => {
          const probe = window.__finoraStage10Scope;
          probe.inspect(); return !probe.state.leaked;
        }"""), "old account marker flashed in the new workspace"
    finally:
        page.unroute(url_matches, hold)
        page.remove_listener("requestfailed", failed)
        page.remove_listener("response", responded)
        page.evaluate("() => window.__finoraStage10Scope?.obs.disconnect()")
    return {"authenticated_response_held": True,
            "late_delivery_observed": bool(original_responses),
            "browser_cancel_observed": bool(old_failures),
            "old_private_account_marker_never_rendered": True}
