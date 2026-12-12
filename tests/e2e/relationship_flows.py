"""Thirteen Stage 05.3 journeys. Seed synthetic cash events through the authenticated HTTP API;
create/correct relationships through the rendered UI. Never intercept success responses.
"""

import os, re
from uuid import uuid4
from playwright.sync_api import expect, sync_playwright
from foundation_support import (
    BASE,
    company,
    register,
    accept,
    invite,
    capture as foundation_capture,
)
from transaction_flows import loc, button


def capture(page, name):
    widths = (1440, 1280, 768, 390)
    for width in widths:
        page.set_viewport_size({"width": width, "height": 900 if width > 390 else 844})
        bad = page.locator(
            ".tx-total,.stock,.rel-entry strong,.finance-dialog button"
        ).evaluate_all(
            "(els)=>els.filter(e=>e.getClientRects().length && e.clientWidth && e.scrollWidth>e.clientWidth+1).map(e=>e.textContent)"
        )
        assert not bad, f"Clipped financial values or controls at {width}: {bad}"
    foundation_capture(page, name, widths)


def api(p, org, path, body=None, method=None, revision=None, expected=None):
    method = method or ("POST" if body is not None else "GET")
    response = p.evaluate(
        """async v=>{
      const csrf=await (await fetch('/api/v1/auth/csrf')).json();
      const headers={'Content-Type':'application/json','X-CSRFToken':csrf.csrfToken,'Idempotency-Key':v.key};
      if(v.revision!==null)headers['If-Match']='"'+v.revision+'"';
      const r=await fetch('/api/v1/organizations/'+v.org+'/'+v.path,{method:v.m,headers,credentials:'same-origin',...(v.body===null?{}:{body:JSON.stringify(v.body)})});
      return {status:r.status,data:await r.json()};
    }""",
        dict(
            org=org, path=path, body=body, m=method, revision=revision, key=str(uuid4())
        ),
    )
    assert response["status"] == (
        expected or (201 if method == "POST" else 200)
    ), response
    return response["data"]


def acct(p, org, name, kind="bank", ccy="USD", opening="0"):
    return api(
        p,
        org,
        "accounts",
        dict(
            name=name,
            type=kind,
            currency=ccy,
            opening_balance=opening,
            opening_on="2020-01-01",
        ),
    )


def record(p, org, a, amount, name, kind=None, day="01"):
    t = api(
        p,
        org,
        "transactions",
        dict(
            account_id=a["id"],
            amount=amount,
            currency=a["currency"],
            effective_at="2024-04-" + day + "T12:00:00Z",
            description=name,
        ),
    )
    if kind:
        t = api(
            p,
            org,
            "transactions/" + t["id"] + "/classifications",
            dict(
                expected_revision=1,
                reason="Synthetic source reviewed",
                allocations=[dict(component_no=1, kind=kind, amount=amount)],
            ),
            revision=1,
        )["transaction"]
    return t


def matching(p, org, a, b, rate=None):
    loc(p, org, "transfers")
    p.get_by_label("Outgoing leg", exact=True).select_option(a["id"])
    p.get_by_label("Incoming leg", exact=True).select_option(b["id"])
    if rate:
        p.get_by_label("Execution rate", exact=False).fill(rate)
    button(p, "Review transfer").click()
    expect(p.get_by_role("dialog")).to_be_visible()
    if rate:
        capture(p, "relationships-cross-currency")
    button(p, "Confirm relationship").click()
    expect(p.get_by_role("dialog")).to_have_count(0)
    expect(p.get_by_role("link", name=a["description"], exact=False)).to_be_visible()


def refund(p, org, a, b, kind="customer", excess=False):
    loc(p, org, "refunds")
    p.get_by_label("Refund type", exact=True).select_option(kind)
    p.get_by_label("Original transaction").select_option(a["id"])
    p.get_by_label("Original allocation").select_option("1")
    p.get_by_label("Refund movement").select_option(b["id"])
    if excess:
        expect(
            p.get_by_text("This refund exceeds the remaining refundable amount.")
        ).to_be_visible()
        expect(button(p, "Review refund")).to_be_disabled()
        return
    capture(p, "relationships-refund-" + kind)
    button(p, "Review refund").click()
    button(p, "Confirm relationship").click()
    expect(p.get_by_role("dialog")).to_have_count(0)
    expect(p.get_by_role("link", name=b["description"], exact=False)).to_be_visible()


def loan(p, org, name, direction):
    loc(p, org, "loans")
    button(p, "Create loan").click()
    p.get_by_label("Loan name").fill(name)
    p.get_by_label("Direction", exact=True).select_option(direction)
    p.get_by_label("Opening date").fill("2024-01-01")
    button(p, "Save loan").click()
    p.wait_for_url(re.compile(r"/loans/[0-9a-f-]{36}$"))
    expect(p.get_by_role("heading", name=name, exact=True)).to_be_visible()
    return p.url.rsplit("/", 1)[1]


def principal(p, org, t, l, amount, interest=None, interest_kind=None):
    loc(p, org, "transactions/" + t["id"])
    button(p, "Edit classification").click()
    if interest:
        button(p, "Split amount").click()
        p.get_by_label("Signed amount 1", exact=True).fill(amount)
        p.get_by_label("Signed amount 2", exact=True).fill(interest)
        p.get_by_label("Kind 2", exact=True).select_option(interest_kind)
    p.get_by_label("Kind 1", exact=True).select_option("loan_principal")
    p.get_by_label("Verified loan 1", exact=True).select_option(l)
    p.get_by_label("Reason for classification").fill("Verified signed loan term sheet")
    if interest:
        capture(p, "relationships-loan-split")
    button(p, "Save classification").click()
    expect(
        p.get_by_role("link", name="Verified loan · component 1", exact=True)
    ).to_be_visible()


def main():
    with sync_playwright() as pw:
        browser = pw.chromium.launch(
            headless=True, executable_path=os.getenv("FINORA_TEST_CHROMIUM") or None
        )
        oc, owner, _ = register(browser, "rel-owner")
        org = company(owner, "Financial relationship QA")
        ec, ed, email = register(browser, "rel-editor")
        accept(ed, invite(owner, org, email, "editor"))
        vc, viewer, email = register(browser, "rel-viewer")
        accept(viewer, invite(owner, org, email, "viewer"))
        bank = acct(owner, org, "Operating USD", opening="1000")
        cash = acct(owner, org, "Cash drawer", "cash")
        euro = acct(owner, org, "Euro reserve", ccy="EUR")
        proc = acct(owner, org, "Processor clearing", "processor")
        a = record(owner, org, bank, "-100", "Domestic outgoing", "transfer")
        b = record(owner, org, cash, "100", "Domestic incoming", "transfer")
        matching(owner, org, a, b)
        capture(owner, "relationships-transfers")
        assert (
            api(owner, org, "accounts/" + bank["id"])["ledger_balance"]["amount"]
            == "900.00"
            and api(owner, org, "accounts/" + cash["id"])["ledger_balance"]["amount"]
            == "100.00"
        )
        print(
            "RELATIONSHIP FLOW 1 passed: same-currency match without reposting",
            flush=True,
        )
        c = record(owner, org, bank, "-110", "USD execution", "transfer")
        d = record(owner, org, euro, "100", "EUR execution", "transfer")
        matching(ed, org, c, d, "1.10")
        print(
            "RELATIONSHIP FLOW 2 passed: editor verified directed cross-currency evidence",
            flush=True,
        )
        rev = record(owner, org, bank, "200", "Customer sale", "operating_revenue")
        cr = record(
            owner,
            org,
            bank,
            "-20",
            "Customer refund evidence",
            "refund_revenue",
            day="02",
        )
        refund(owner, org, rev, cr)
        expect(
            owner.get_by_text("Remaining refundable: 180.00 USD", exact=False)
        ).to_be_visible()
        print("RELATIONSHIP FLOW 3 passed: partial customer refund", flush=True)
        exp = record(owner, org, bank, "-80", "Supplier invoice", "operating_expense")
        sr = record(
            owner, org, bank, "10", "Supplier rebate", "refund_expense", day="02"
        )
        refund(ed, org, exp, sr, "supplier")
        expect(
            ed.get_by_text("Remaining refundable: 70.00 USD", exact=False)
        ).to_be_visible()
        print(
            "RELATIONSHIP FLOW 4 passed: supplier refund and remaining basis",
            flush=True,
        )
        excess = record(
            owner, org, bank, "-190", "Excess refund", "refund_revenue", day="02"
        )
        refund(owner, org, rev, excess, excess=True)
        assert len(api(owner, org, "refunds")["items"]) == 2
        print(
            "RELATIONSHIP FLOW 5 passed: excess refund cannot be submitted", flush=True
        )
        bl = loan(owner, org, "Borrowed bridge", "borrowed")
        draw = record(owner, org, bank, "300", "Loan received")
        rep = record(owner, org, bank, "-55", "Borrowed repayment", day="03")
        principal(owner, org, draw, bl, "300")
        principal(owner, org, rep, bl, "-50", "-5", "operating_expense")
        loc(owner, org, "loans/" + bl)
        expect(owner.locator(".tx-total")).to_have_text("250.00 USD")
        capture(owner, "relationships-loan-history")
        print(
            "RELATIONSHIP FLOW 6 passed: borrowed loan, drawdown and split repayment",
            flush=True,
        )
        ll = loan(ed, org, "Lent working capital", "lent")
        given = record(ed, org, bank, "-400", "Loan issued")
        back = record(ed, org, bank, "110", "Lent repayment", day="03")
        principal(ed, org, given, ll, "-400")
        principal(ed, org, back, ll, "100", "10", "nonoperating_cash")
        loc(ed, org, "loans/" + ll)
        expect(ed.locator(".tx-total")).to_have_text("300.00 USD")
        print(
            "RELATIONSHIP FLOW 7 passed: editor confirmed lent principal and interest",
            flush=True,
        )
        record(owner, org, proc, "100", "Gross processor receipt", "operating_revenue")
        fee = record(owner, org, proc, "-3", "Processor fee", "operating_expense")
        pa = record(owner, org, proc, "-97", "Processor payout debit", "transfer")
        pb = record(owner, org, bank, "97", "Payout bank receipt", "transfer")
        matching(owner, org, pa, pb)
        expect(
            owner.get_by_role("heading", name="Processor payout · matched")
        ).to_be_visible()
        loc(owner, org, "transactions/" + fee["id"])
        expect(
            owner.get_by_role("heading", name="Processor fee", exact=True)
        ).to_be_visible()
        assert (
            api(owner, org, "accounts/" + proc["id"])["ledger_balance"]["amount"]
            == "0.00"
        )
        print(
            "RELATIONSHIP FLOW 8 passed: payout is a transfer, fee remains separate",
            flush=True,
        )
        loc(owner, org, "transfers")
        card = owner.locator("article").filter(
            has=owner.get_by_role("link", name="Domestic outgoing", exact=False)
        )
        card.get_by_role("button", name="Unmatch transfer").click()
        owner.keyboard.press("Tab")
        assert owner.get_by_role("dialog").evaluate(
            "(d)=>d.contains(document.activeElement)"
        )
        capture(owner, "relationships-correction")
        button(owner, "Cancel").click()
        expect(card.get_by_role("button", name="Unmatch transfer")).to_be_focused()
        card.get_by_role("button", name="Unmatch transfer").click()
        owner.get_by_label("Correction reason").fill("Statement review: wrong pair")
        button(owner, "Confirm correction").click()
        expect(
            card.get_by_role("heading", name="Internal transfer · unmatched")
        ).to_be_visible()
        card.locator("summary").click()
        expect(
            card.get_by_text("Statement review: wrong pair", exact=False)
        ).to_be_visible()
        print(
            "RELATIONSHIP FLOW 9 passed: logical correction and accessible history",
            flush=True,
        )
        loc(owner, org, "transactions/" + pa["id"])
        button(owner, "Void movement").click()
        owner.get_by_label("Void reason").fill("Verify linkage guard")
        button(owner, "Confirm compensation").click()
        expect(
            owner.get_by_role("alert").filter(has_text=re.compile("unlink", re.I))
        ).to_be_visible()
        assert api(owner, org, "transactions/" + pa["id"])["status"] == "posted"
        print(
            "RELATIONSHIP FLOW 10 passed: protected movement cannot be voided",
            flush=True,
        )
        for scope, control in (
            ("transfers", "Review transfer"),
            ("refunds", "Review refund"),
            ("loans", "Create loan"),
        ):
            loc(viewer, org, scope)
            expect(viewer.get_by_text("Read-only workspace access")).to_be_visible()
            expect(button(viewer, control)).to_have_count(0)
        loc(viewer, org, "loans/" + ll)
        expect(viewer.locator(".tx-total")).to_have_text("300.00 USD")
        expect(button(viewer, "Rename loan")).to_have_count(0)
        print(
            "RELATIONSHIP FLOW 11 passed: Viewer read-only register and history",
            flush=True,
        )
        other = company(owner, "Isolated relationship QA")
        loc(owner, other, "loans")
        expect(owner.get_by_text("No loans match this view.")).to_be_visible()
        loc(owner, other, "loans/" + bl)
        expect(owner.get_by_role("alert")).to_be_visible()
        api(owner, other, "loans/" + bl, expected=404)
        print(
            "RELATIONSHIP FLOW 12 passed: organization switch and foreign direct access",
            flush=True,
        )
        owner.set_viewport_size({"width": 390, "height": 844})
        mobile = loan(owner, other, "Mobile register", "borrowed")
        loc(owner, other, "loans/" + mobile)
        expect(owner.locator(".tx-total")).to_have_text("0.00 USD")
        assert owner.evaluate("document.documentElement.scrollWidth <= innerWidth")
        loc(owner, other, "loans")
        capture(owner, "relationships-mobile-loans")
        print("RELATIONSHIP FLOW 13 passed: mobile loan register", flush=True)
        for ctx in (vc, ec, oc):
            ctx.close()
        browser.close()


if __name__ == "__main__":
    main()
