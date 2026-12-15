"""Independent mixed-currency release journey through the real FX and reporting UI."""
import re

from playwright.sync_api import expect

import fx_flows as fx
from foundation_support import company
from relationship_flows import acct, api, record
from reporting_fixture import DATE, capture, get, snapshot_href
from reporting_flows import amount, evidence_rows, open_evidence, route
from transaction_flows import button, loc


def mixed_history(page):
    org = company(page, "Stage 10 Mixed Native and Historical FX")
    usd = acct(page, org, "Stage 10 Native USD", opening="500")
    eur = acct(page, org, "Stage 10 Native EUR", ccy="EUR")
    valued = record(page, org, eur, "100", "Stage 10 EUR with reference", "operating_revenue")
    missing = record(page, org, eur, "20", "Stage 10 EUR without reference", "operating_revenue", day="02")
    whole_scope = DATE | {"display": "base_flow"}
    scope = whole_scope | {"account_id": eur["id"]}
    snap_path = "reports/snapshots/"

    overview = get(page, org, "dashboard", whole_scope)
    assert overview["native"]["USD"]["closing"] == "500.00"
    assert overview["native"]["EUR"]["closing"] == "120.00"
    assert overview["base_flow"]["operating_known"]["margin_percent"] is None
    route(page, org, "dashboard", whole_scope)
    for code, number in (("USD", "500.00"), ("EUR", "120.00")):
        expect(page.locator(f'[data-currency="{code}"] [data-metric="native-closing"]')).to_contain_text(number)

    route(page, org, "cash-flow", scope)
    original = get(page, org, "cash-flow", scope)
    assert original["native"]["EUR"]["closing"] == "120.00"
    assert original["base_flow"]["net"] == "110.00"
    assert original["base_flow"]["missing_count"] == 1
    old = capture(page, org, original)["id"]
    assert api(page, org, snap_path + old)["projection"]["base_flow"]["net"] == "110.00"
    old_sources = evidence_rows(page, org, old)

    loc(page, org, "exchange-rates")
    button(page, "Missing FX").click()
    page.get_by_role("link", name="Stage 10 EUR without reference", exact=True).click()
    expect(page.locator(".fx-panel").get_by_text("Unavailable", exact=True)).to_be_visible()
    modal = fx.edit(page, "1.20", "Reviewed explicit release local-rate evidence")
    button(modal, "Confirm valuation").click()
    expect(modal).to_have_count(0)
    expect(page.locator(".fx-panel").get_by_text("USD 24.00", exact=True)).to_be_visible()

    route(page, org, "cash-flow", scope)
    fresh = get(page, org, "cash-flow", scope)
    assert fresh["base_flow"]["net"] == "134.00" and fresh["base_flow"]["missing_count"] == 0
    assert fresh["native"]["EUR"]["closing"] == "120.00"
    latest = capture(page, org, fresh)["id"]
    assert latest != old
    assert api(page, org, snap_path + latest)["projection"]["base_flow"]["net"] == "134.00"
    assert {r["transaction_id"] for r in evidence_rows(page, org, latest) if r["type"] == "posting"} == {
        valued["id"], missing["id"],
    }
    page.goto(snapshot_href(org, "cash-flow", latest))
    amount(page, "134.00")
    dialog = open_evidence(page, historical=True)
    positions = dialog.locator(".r-evidence > li").filter(
        has=page.locator('a[href*="/transactions/"]'))
    expect(positions).to_have_count(2)
    matched = positions.filter(has=page.locator(f'a[href$="/transactions/{missing["id"]}"]'))
    expect(matched).to_have_count(1)
    matched.locator("summary").click()
    matched.get_by_role("link", name="Open current posting", exact=True).click()
    page.wait_for_url(re.compile(r"/transactions/" + re.escape(missing["id"]) + r"(?:[?#].*)?$"))
    expect(page.locator(".fx-panel").get_by_text("USD 24.00", exact=True)).to_be_visible()

    page.goto(snapshot_href(org, "cash-flow", old))
    amount(page, "110.00")
    assert evidence_rows(page, org, old) == old_sources
    assert api(page, org, snap_path + old)["projection"]["base_flow"]["missing_count"] == 1
    final = get(page, org, "dashboard", whole_scope)
    assert final["base_flow"]["operating_known"]["margin_percent"] is None
    assert final["native"]["USD"]["closing"] == "500.00" and final["native"]["EUR"]["closing"] == "120.00"
    assert api(page, org, "accounts/" + usd["id"])["ledger_balance"]["amount"] == "500.00"
    return {"native_usd": "500.00", "native_eur": "120.00", "frozen_known_usd": "110.00",
            "resolved_usd": "134.00", "margin": None, "source_drilldown": True}
