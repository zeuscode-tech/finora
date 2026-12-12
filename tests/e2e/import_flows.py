"""Thirteen synthetic integration stories. Authenticated real API, Celery, private S3, PostgreSQL, Mailpit and Chromium."""

import os, re, signal, subprocess, time
from contextlib import contextmanager
from pathlib import Path
from uuid import uuid4
from zipfile import ZipFile, ZIP_DEFLATED
from io import BytesIO
from xml.sax.saxutils import escape
from playwright.sync_api import sync_playwright, expect
from foundation_support import (
    BASE,
    PASSWORD,
    register,
    company,
    invite,
    accept,
    capture,
)
from relationship_flows import api, acct, record, matching
from transaction_flows import loc, button

ROOT = Path(__file__).resolve().parents[2]
CANON = (ROOT / "tests/fixtures/stage-05-5-bank.csv").read_bytes()
HDR = b"Date,Description,Amount,ID\n"
XML = b"application/vnd.openxmlformats-officedocument.spreadsheetml.sheet".decode()


def xlsx():
    with BytesIO() as f:
        with ZipFile(f, "w", ZIP_DEFLATED) as z:
            main = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
            rel = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
            z.writestr(
                "[Content_Types].xml",
                '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/></Types>',
            )
            z.writestr(
                "xl/workbook.xml",
                f'<workbook xmlns="{main}" xmlns:r="{rel}"><sheets><sheet name="Notes" sheetId="1" r:id="r1"/><sheet name="Entries" sheetId="2" r:id="r2"/></sheets></workbook>',
            )
            z.writestr(
                "xl/_rels/workbook.xml.rels",
                '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                + "".join(
                    f'<Relationship Id="r{i}" Target="worksheets/sheet{i}.xml" Type="{rel}/worksheet"/>'
                    for i in (1, 2)
                )
                + "</Relationships>",
            )
            for i, rows in [
                (1, [["Synthetic notes"]]),
                (
                    2,
                    [
                        ["Date", "Description", "Amount", "ID"],
                        ["02/04/2024", "Synthetic invoice", "1.234,56", "X1"],
                    ],
                ),
            ]:
                ss = "".join(
                    f'<row r="{n}">'
                    + "".join(
                        f'<c r="{chr(65+j)}{n}" t="inlineStr"><is><t>{escape(v)}</t></is></c>'
                        for j, v in enumerate(r)
                    )
                    + "</row>"
                    for n, r in enumerate(rows, 1)
                )
                z.writestr(
                    f"xl/worksheets/sheet{i}.xml",
                    f'<worksheet xmlns="{main}"><sheetData>{ss}</sheetData></worksheet>',
                )
        return f.getvalue()


def poll(p, org, id_, phase=None, verb=None):
    until = time.monotonic() + 75
    while time.monotonic() < until:
        d = api(p, org, "imports/" + id_)
        if d["job"]["phase"] in ("done", "failed") and (
            not verb or d["job"]["action"] == verb
        ):
            if phase:
                assert d["status"] == phase, (d["status"], d["error"], d["job"])
            return d
        p.wait_for_timeout(150)
    raise AssertionError("Timed out waiting for real import worker")


def upload(p, org, a, data, name="synthetic.csv", shot=False, wait=True):
    loc(p, org, "imports/new")
    p.get_by_label("Financial account").select_option(a["id"])
    p.get_by_label("Statement file").set_input_files(
        {
            "name": name,
            "mimeType": XML if name.endswith("xlsx") else "text/csv",
            "buffer": data,
        }
    )
    if shot:
        capture(p, "imports-upload")
    button(p, "Upload privately").click()
    p.wait_for_url(re.compile(r"/imports/[0-9a-f-]{36}$"), timeout=40000)
    id_ = p.url.rsplit("/", 1)[1]
    if wait:
        poll(p, org, id_)
        p.reload()
    return id_


def preview(p, org, id_, scheme=True, sheet=None, material=False, wrong=False):
    form = p.get_by_role("heading", name="Map statement columns")
    expect(form).to_be_visible()
    if scheme:
        p.get_by_label("external_id column", exact=True).fill("4")
        p.get_by_label("Trusted external ID scheme (optional)").fill("synthetic-bank")
    p.get_by_text(
        "Use account currency when the statement has no currency column"
    ).check()
    if sheet:
        p.get_by_label("Worksheet", exact=True).select_option(sheet)
        p.get_by_label("Date format", exact=True).select_option("day_first")
        p.get_by_label("Decimal separator", exact=True).select_option(",")
        p.get_by_label("Grouping separator", exact=True).select_option(".")
    if wrong:
        p.get_by_label("amount column", exact=True).fill("9")
    if material:
        capture(p, "imports-mapping")
    with p.expect_response(
        lambda r: r.url.endswith("/preview") and r.request.method == "POST"
    ) as resp:
        button(p, "Build reviewed preview").click()
    assert resp.value.status == 202, (resp.value.status, resp.value.text())
    d = poll(p, org, id_, verb="preview")
    p.reload()
    return d


def confirm(p, org, id_, excluded=False, material=False):
    expect(button(p, "Review and confirm")).to_be_visible(timeout=30000)
    button(p, "Review and confirm").click()
    dlg = p.get_by_role("dialog")
    if excluded:
        dlg.get_by_role("checkbox").check()
    if material:
        capture(p, "imports-confirm")
    with p.expect_response(
        lambda r: r.url.endswith("/confirm") and r.request.method == "POST"
    ) as resp:
        dlg.get_by_role("button", name="Confirm posting").click()
    assert resp.value.status == 202, (resp.value.status, resp.value.text())
    d = poll(p, org, id_, verb="post")
    p.reload()
    return d


def ledger(p, o, a):
    return api(p, o, "accounts/" + a["id"])["ledger_balance"]["amount"]


@contextmanager
def stopped_worker():
    pid = os.getenv("FINORA_TEST_WORKER_PID")
    if pid:
        os.kill(int(pid), signal.SIGSTOP)
    else:
        subprocess.run(["docker", "compose", "pause", "worker"], check=True)
    try:
        yield
    finally:
        if pid:
            os.kill(int(pid), signal.SIGCONT)
        else:
            subprocess.run(["docker", "compose", "unpause", "worker"], check=True)


def main():
    with sync_playwright() as pw:
        br = pw.chromium.launch(
            headless=True, executable_path=os.getenv("FINORA_TEST_CHROMIUM") or None
        )
        oc, p, owneremail = register(br, "statement-owner")
        org = company(p, "Synthetic statement workshop")
        bank = acct(p, org, "Bank workshop", opening="1000")
        cash = acct(p, org, "Synthetic drawer", kind="cash")
        record(p, org, cash, "100", "Synthetic drawer event")
        one = upload(p, org, bank, CANON, shot=True)
        d = preview(p, org, one, material=True)
        assert (
            d["counts"]["ready"],
            d["counts"]["duplicate"],
            d["counts"]["blocked"],
        ) == (7, 1, 1)
        expect(p.get_by_text("Row 9: duplicate", exact=True)).to_be_visible()
        capture(p, "imports-preview")
        assert ledger(p, org, bank) == "1000.00"
        d = confirm(p, org, one, True, True)
        assert (
            d["counts"]["posted"] == 7
            and ledger(p, org, bank) == "1255.00"
            and ledger(p, org, cash) == "100.00"
        )
        capture(p, "imports-result")
        print(
            "IMPORT FLOW 1 passed: canonical 7/1/1; USD 1255 and separate cash 100",
            flush=True,
        )
        ec, e, ee = register(br, "statement-editor")
        accept(e, invite(p, org, ee, "editor"))
        xacc = acct(p, org, "Second USD account")
        xi = upload(e, org, xacc, xlsx(), "synthetic.xlsx")
        preview(e, org, xi, sheet="Entries")
        confirm(e, org, xi)
        assert ledger(e, org, xacc) == "1234.56"
        print(
            "IMPORT FLOW 2 passed: editor XLSX sheet, date/locale and exact 1234.56",
            flush=True,
        )
        miss = upload(p, org, xacc, HDR + b"2024-04-05,Fix mapping,3,A3")
        d = preview(p, org, miss, wrong=True)
        assert (
            d["error"] == "missing_header_column" and ledger(p, org, xacc) == "1234.56"
        )
        capture(p, "imports-error")
        preview(p, org, miss)
        assert ledger(p, org, xacc) == "1234.56"
        confirm(p, org, miss)
        loc(p, org, "imports/new")
        p.get_by_label("Statement file").set_input_files(
            {
                "name": "unsupported.txt",
                "mimeType": "text/plain",
                "buffer": b"synthetic",
            }
        )
        expect(p.get_by_role("alert").filter(has_text="CSV or XLSX")).to_be_visible()
        print(
            "IMPORT FLOW 3 passed: unsupported file and corrected mapping before posting",
            flush=True,
        )
        again = upload(p, org, bank, CANON)
        assert again == one and ledger(p, org, bank) == "1255.00"
        prior = api(p, org, "imports/" + one)
        api(
            p,
            org,
            "imports/" + one + "/confirm",
            {"digest": prior["digest"], "expected_rows": 7, "accept_errors": True},
            revision=prior["revision"],
            expected=202,
        )
        print("IMPORT FLOW 4 passed: identical file and approval replay", flush=True)
        over = upload(
            p,
            org,
            bank,
            HDR
            + b"2024-04-02,Synthetic payment D,-100,D\\n2024-04-01,Synthetic sale A,201,A".replace(
                b"\\n", b"\n"
            ),
        )
        d = preview(p, org, over)
        assert d["counts"]["duplicate"] == 1 and d["counts"]["blocked"] == 1
        confirm(p, org, over, True)
        assert ledger(p, org, bank) == "1255.00"
        print(
            "IMPORT FLOW 5 passed: overlapping identity skipped, conflicting facts blocked",
            flush=True,
        )
        a = acct(p, org, "Ambiguous events", opening="100")
        dist = upload(
            p, org, a, HDR + b"2024-04-01,Equal,25,ID1\n2024-04-01,Equal,25,ID2"
        )
        preview(p, org, dist)
        confirm(p, org, dist)
        assert ledger(p, org, a) == "150.00"
        amb = upload(p, org, a, HDR + b"2024-04-01,Equal,25,\n2024-04-01,Equal,25,")
        d = preview(p, org, amb)
        assert d["counts"]["possible"] == 2
        for n in (2, 3):
            p.get_by_label(f"Decision for row {n}").select_option("distinct")
            p.get_by_label(f"Reason for row {n}").fill(
                "Independent synthetic event verified"
            )
        with p.expect_response(
            lambda r: r.url.endswith("/preview") and r.request.method == "POST"
        ):
            button(p, "Rebuild with decisions").click()
        poll(p, org, amb, "previewed", "preview")
        p.reload()
        confirm(p, org, amb)
        assert ledger(p, org, a) == "200.00"
        print(
            "IMPORT FLOW 6 passed: multiplicity preserved; no-ID review is explicit",
            flush=True,
        )
        eur = acct(p, org, "EUR example", ccy="EUR")
        fx = upload(
            p,
            org,
            eur,
            HDR + b"2024-04-01,First reference,100,F1\n2024-04-02,Missing sample,20,F2",
        )
        preview(p, org, fx)
        expect(
            p.get_by_role("link", name="Missing reporting FX", exact=False)
        ).to_be_visible()
        capture(p, "imports-missing-fx")
        confirm(p, org, fx)
        fxrows = api(p, org, "imports/" + fx + "/preview")["items"]
        first = api(p, org, "transactions/" + fxrows[0]["transaction_id"])
        second = api(p, org, "transactions/" + fxrows[1]["transaction_id"])
        assert (
            first["valuation"]["current"]["base_amount"] == "110.00"
            and second["valuation"]["current"]["base_amount"] is None
            and ledger(p, org, eur) == "120.00"
        )
        from fx_flows import direct_fx

        assert direct_fx(p, org, second, rate="1.20") == 201
        hist = api(p, org, "transactions/" + second["id"])["valuation"]["history"]
        assert hist[0]["base_amount"] is None and hist[-1]["base_amount"] == "24.00"
        print(
            "IMPORT FLOW 7 passed: native 120; frozen 110, missing pin and explicit 24",
            flush=True,
        )
        stale = upload(p, org, bank, HDR + b"2024-04-01,Stale,1,T9")
        d = preview(p, org, stale)
        acct(p, org, "Revision bump")
        api(
            p,
            org,
            "imports/" + stale + "/confirm",
            {"digest": d["digest"], "expected_rows": 1, "accept_errors": False},
            revision=d["revision"],
            expected=412,
        )
        assert ledger(p, org, bank) == "1255.00"
        print(
            "IMPORT FLOW 8 passed: stale review denied without a movement", flush=True
        )
        rb = acct(p, org, "Rollback example", opening="1000")
        rbid = upload(p, org, rb, HDR + b"2024-04-01,One,200,R1\n2024-04-01,Two,-80,R2")
        preview(p, org, rbid)
        confirm(p, org, rbid)
        record(p, org, rb, "30", "Other entry")
        assert ledger(p, org, rb) == "1150.00"
        loc(p, org, "imports/" + rbid)
        button(p, "Review rollback").click()
        dlg = p.get_by_role("dialog")
        dlg.get_by_label("Rollback reason").fill("Synthetic batch confirmed in error")
        dlg.get_by_label("Current password").fill(PASSWORD)
        capture(p, "imports-rollback")
        dlg.get_by_role("button", name="Confirm rollback").click()
        d = poll(p, org, rbid, "rolled_back", "rollback")
        p.reload()
        assert (
            d["counts"]["ledger_after"] == "1030.00" and ledger(p, org, rb) == "1030.00"
        )
        api(
            p,
            org,
            "imports/" + rbid + "/rollback",
            {
                "reason": "Repeat correction after refresh",
                "confirm": True,
                "password": PASSWORD,
            },
            revision=d["revision"],
            expected=202,
        )
        print(
            "IMPORT FLOW 9 passed: only owned originals reversed; 1150 → 1030",
            flush=True,
        )
        rows = api(p, org, "imports/" + one + "/preview")["items"]
        out = api(p, org, "transactions/" + rows[1]["transaction_id"])
        out = api(
            p,
            org,
            "transactions/" + out["id"] + "/classifications",
            {
                "expected_revision": 1,
                "reason": "Synthetic transfer candidate",
                "allocations": [
                    {"component_no": 1, "kind": "transfer", "amount": out["amount"]}
                ],
            },
            revision=out["revision"],
        )["transaction"]
        inc = record(p, org, cash, "80", "Incoming synthetic transfer", kind="transfer")
        matching(p, org, out, inc)
        b = api(p, org, "imports/" + one)
        api(
            p,
            org,
            "imports/" + one + "/rollback",
            {
                "reason": "Blocked relationship rollback",
                "confirm": True,
                "password": PASSWORD,
            },
            revision=b["revision"],
            expected=409,
        )
        loc(e, org, "imports/" + one)
        expect(button(e, "Review rollback")).to_have_count(0)
        api(
            e,
            org,
            "imports/" + one + "/rollback",
            {"reason": "Role is not owner", "confirm": True, "password": PASSWORD},
            revision=b["revision"],
            expected=403,
        )
        print(
            "IMPORT FLOW 10 passed: verified link protects batch; editor denied",
            flush=True,
        )
        vc, v, ve = register(br, "statement-viewer")
        accept(v, invite(p, org, ve, "viewer"))
        loc(v, org, "imports")
        expect(v.get_by_role("heading", name="Statement imports")).to_be_visible()
        expect(v.get_by_role("link", name="New import")).to_have_count(0)
        capture(v, "imports-history")
        loc(v, org, "imports/" + one)
        expect(v.get_by_text("Row 10: invalid", exact=True)).to_be_visible()
        expect(button(v, "Review rollback")).to_have_count(0)
        foreign = company(p, "Distinct organization")
        api(v, foreign, "imports/" + one, expected=404)
        api(p, foreign, "imports/" + one, expected=404)
        print(
            "IMPORT FLOW 11 passed: read-only history/errors; foreign URLs denied",
            flush=True,
        )
        p.set_viewport_size({"width": 390, "height": 844})
        mobile = upload(p, org, cash, HDR + b"2024-04-02,Mobile row,1,M1")
        preview(p, org, mobile)
        capture(p, "imports-mobile", widths=(390,))
        button(p, "Review and confirm").click()
        p.keyboard.press("Tab")
        assert p.get_by_role("dialog").evaluate("e=>e.contains(document.activeElement)")
        p.keyboard.press("Escape")
        expect(button(p, "Review and confirm")).to_be_focused()
        confirm(p, org, mobile)
        print(
            "IMPORT FLOW 12 passed: mobile creation, focus and confirmation", flush=True
        )
        with stopped_worker():
            delayed = upload(
                p, org, cash, HDR + b"2024-04-02,Delayed,1,REC", wait=False
            )
            d = api(p, org, "imports/" + delayed)
            assert d["job"]["phase"] == "queued" and d["preview_revision"] == 0
        d = poll(p, org, delayed, "uploaded", "inspect")
        assert d["job"]["phase"] == "done"
        p.reload()
        preview(p, org, delayed)
        confirm(p, org, delayed)
        print(
            "IMPORT FLOW 13 passed: real worker interrupted, durable queued work resumes",
            flush=True,
        )
        br.close()


if __name__ == "__main__":
    main()
