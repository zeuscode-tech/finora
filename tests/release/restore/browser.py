"""Actual restored UI, isolated browser container, no TLS errors bypass."""
from __future__ import annotations

import hashlib
import json
import re

from pathlib import Path
import ssl
import subprocess
import sys
import tempfile
import time
import traceback
from urllib.request import urlopen
from uuid import UUID

from playwright.sync_api import expect, sync_playwright

BASE = "https://staging.finora.test"
CA = Path("/run/finora-trust/ca.pem")
EMAIL = "owner@restore.finora.test"


def proof(credentials):
    assert hashlib.sha256(ssl.PEM_cert_to_DER_cert(CA.read_text())).hexdigest() == credentials["ca_sha256"]
    org, account, report, snapshot = (str(UUID(credentials[k])) for k in
                                      ("organization_id", "account_id", "csv_id", "snapshot_id"))
    # Chromium versions may read either XDG or legacy NSS shared trust.
    cert_dirs = (Path.home() / ".local/share/pki/nssdb", Path.home() / ".pki/nssdb")
    for nss in cert_dirs:
        nss.mkdir(mode=0o700, parents=True)
        slot = f"sql:{nss}"
        subprocess.run(["certutil", "-N", "-d", slot, "--empty-password"], check=True, stdout=subprocess.DEVNULL)
        subprocess.run(["certutil", "-A", "-d", slot, "-n", "Finora disposable run root",
                        "-t", "C,,", "-a", "-i", str(CA)], check=True, stdout=subprocess.DEVNULL)
    trust = ssl.create_default_context(cafile=str(CA))
    until = time.monotonic() + 30
    while True:
        try:
            with urlopen(BASE + "/login", context=trust, timeout=3) as response:
                assert response.status == 200
            break
        except OSError:
            if time.monotonic() >= until:
                raise
            time.sleep(.5)
    with tempfile.TemporaryDirectory(prefix="finora-downloads-") as directory, sync_playwright() as p:
        browser = p.chromium.launch(downloads_path=directory)
        stale = browser.new_context()
        stale.add_cookies([{"name": "sessionid", "value": credentials["old_session"],
                            "domain": "staging.finora.test", "path": "/", "secure": True, "httpOnly": True}])
        page = stale.new_page()
        denied = page.goto(BASE + "/api/v1/auth/me")
        assert denied is not None and denied.status in (401, 403)
        stale.close()

        clean = browser.new_context(accept_downloads=True)
        page = clean.new_page()
        page.goto(BASE + "/login")
        page.get_by_label("Work email").fill(EMAIL)
        page.get_by_label("Password").fill(credentials["password"])
        with page.expect_response(lambda r: r.url == BASE + "/api/v1/auth/login"
                                  and r.request.method == "POST") as login:
            page.get_by_role("button", name="Welcome back").click()
        assert login.value.status == 200
        page.wait_for_url(BASE + "/onboarding")
        assert any(c["name"] == "sessionid" and c["secure"] and c["httpOnly"] for c in clean.cookies(BASE))
        page.goto(BASE + f"/o/{org}/accounts/{account}")
        expect(page.get_by_test_id("recorded-ledger")).to_contain_text(credentials["known_balance"], timeout=20000)

        snapshot_path = BASE + f"/api/v1/organizations/{org}/reports/snapshots/{snapshot}"
        with page.expect_response(lambda r: r.url == snapshot_path and r.request.method == "GET") as request:
            page.goto(BASE + f"/o/{org}/reports/cash-flow?snapshot={snapshot}")
        frozen = request.value
        assert frozen.status == 200
        doc = frozen.json()
        assert doc["fingerprint"] == credentials["snapshot_fingerprint"]
        assert doc["expires_at"] == credentials["snapshot_expires_at"]
        assert doc["projection"]["native"]["USD"]["closing"] == "1290.00"
        assert doc["projection"]["native"]["USD"]["net"] == "40.00"
        table = page.get_by_role("table", name="Recorded native cash by currency")
        expect(table).to_contain_text(re.compile(r"1[,]?290\.00"), timeout=20000)
        page.get_by_role("button", name="Inspect evidence", exact=True).click()
        evidence = page.get_by_role("dialog", name="Source evidence")
        expect(evidence.get_by_text(re.compile(r"Page 1 ·"))).to_be_visible(timeout=20000)
        expect(evidence.get_by_role("link", name="Open current posting").first).to_be_visible()
        evidence.get_by_role("button", name="Close evidence").click()
        page.goto(BASE + f"/o/{org}/reports/exports/{report}")
        action = page.get_by_role("button", name="Download CSV", exact=True)
        expect(action).to_be_visible(timeout=20000)
        with page.expect_download(timeout=30000) as dl, page.expect_response(
            lambda r: r.url == BASE + f"/api/v1/organizations/{org}/reports/exports/{report}/download"
            and r.request.method == "GET", timeout=30000
        ) as response:
            action.click()
        assert response.value.status == 200
        assert "no-store" in response.value.headers["cache-control"]
        assert "attachment" in response.value.headers["content-disposition"].lower()
        assert response.value.headers.get("x-content-type-options") == "nosniff"
        artifact = dl.value
        digest = hashlib.sha256(Path(artifact.path()).read_bytes()).hexdigest()
        assert digest == credentials["csv_sha256"]
        artifact.delete()
        clean.close()
        return {"restored_browser": "chromium", "browser_version": browser.version,
                "restore_browser_ca_sha256": credentials["ca_sha256"],
                "restored_browser_old_session_denied": True, "restored_browser_fresh_login": True,
                "restored_browser_recorded_balance": credentials["known_balance"],
                "restored_browser_csv_sha256": digest,
                "restored_browser_snapshot_fingerprint": doc["fingerprint"],
                "restored_browser_source_inspected": True}


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Browser assertions must remain enabled.")
    try:
        print(json.dumps(proof(json.load(sys.stdin))))
    except Exception as exc:
        # No private IDs, cookies, credential values, browser trace or response bytes in public evidence.
        frame = next((f for f in reversed(traceback.extract_tb(exc.__traceback__))
                      if f.filename == __file__), None)
        location = f" at browser.py:{frame.lineno}" if frame else ""
        print("Restored browser gate failed: " + type(exc).__name__ + location, file=sys.stderr)
        raise SystemExit(1)
