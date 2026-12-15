"""Release onboarding continuation after a real CSV import and UI classification."""

import csv
from decimal import Decimal
from io import StringIO
import json
import re
import subprocess

from playwright.sync_api import expect

import reconciliation_flows as recon
from relationship_flows import api
from reporting_fixture import DATE, capture, get, snapshot_href
from reporting_flows import download, evidence_rows, queue, route


def reconcile_and_export(page, org, bank, movement_id, *, statement_batch):
    """Independently verify UI coverage, observation, review and sealed exports.

    The isolated source register for this USD account has one reviewed receipt;
    expected closing 1,200 and net movement 200 are literal fixture arithmetic.
    Called after the operator has posted and classified that receipt via the UI.
    """
    recon.begin(page, org, bank, DATE["from"], DATE["to_exclusive"])
    expect(page.get_by_test_id("rec-expected")).to_have_text("USD 1,200.00")
    recon.declared(page, batch=statement_batch)
    row = recon.observe(page, "1200")
    assert row["coverage"] == "attested" and row["status"] == "incomplete"
    reviewed = recon.approve(page)
    assert reviewed["previous_id"] == row["id"]
    page.reload()
    expect(page.get_by_test_id("rec-variance")).to_have_text("USD 0.00", timeout=15000)
    expect(page.locator(".rec-badge.rec-ok")).to_have_text("Reconciled")

    route(page, org, "dashboard", DATE)
    overview = get(page, org, "dashboard", DATE)
    assert overview["status"] == "complete"
    assert overview["native"]["USD"]["closing"] == "1200.00"
    expect(page.locator('[data-currency="USD"] [data-metric="native-closing"]')).to_contain_text("1,200.00")

    scope = DATE | {"account_id": bank["id"], "display": "base_flow"}
    route(page, org, "cash-flow", scope)
    projection = get(page, org, "cash-flow", scope)
    saved = capture(page, org, projection)
    source = evidence_rows(page, org, saved["id"])
    movements = [r for r in source if r["type"] == "posting"]
    assert len(movements) == 1 and movements[0]["transaction_id"] == movement_id
    assert Decimal(movements[0]["native_amount"]) == Decimal("200")
    href = snapshot_href(org, "cash-flow", saved["id"])

    page.goto(href)
    csv_bytes, csv_job = download(page, org, queue(page, "csv"), "csv")
    rows = list(csv.DictReader(StringIO(csv_bytes.decode("utf-8-sig"))))
    native = {(r["field"], r["value"]) for r in rows if
              r["section"] == "projection" and r["currency"] == "USD" and r["path"].startswith("native.USD.")}
    assert {("opening", "1000.00"), ("closing", "1200.00"),
            ("inflows", "200.00"), ("outflows", "0.00"), ("net", "200.00")} <= native
    csv_source = [json.loads(r["details_json"]) for r in rows if r["section"] == "evidence"]
    assert {v["transaction_id"]: v for v in csv_source if v["type"] == "posting"} == {
        movement_id: {key: value for key, value in movements[0].items() if key != "position"}
    }
    page.goto(href)
    pdf_bytes, pdf_job = download(page, org, queue(page, "pdf"), "pdf")
    assert pdf_job["id"] != csv_job["id"] and pdf_bytes.startswith(b"%PDF-")
    pdf = subprocess.run(["pdftotext", "-layout", "-", "-"], input=pdf_bytes,
                         capture_output=True, check=True, timeout=30).stdout.decode("utf-8")
    assert "USD" in pdf
    for value in (r"1,?000\.00", r"1,?200\.00", r"200\.00"):
        assert re.search(r"(?<![0-9])" + value + r"(?![0-9])", pdf)
    assert evidence_rows(page, org, saved["id"]) == source
    assert api(page, org, f"reports/snapshots/{saved['id']}")["projection"]["native"]["USD"]["closing"] == "1200.00"
    return {"ui_review": True, "native_closing": "1200.00", "receipt_count": 1,
            "sealed_csv_parity": True, "pdf_actual_amounts": True}
