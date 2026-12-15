"""Real Compose/Chromium billing journeys; no intercepted APIs or payment network."""
from contextlib import closing

from playwright.sync_api import expect, sync_playwright
from foundation_support import BASE, accept, capture, company, invite, register

PRICE = {'starter': 2900, 'team': 5900, 'scale': 11900}


def dashboard(page, org):
    return page.request.get(f'{BASE}/api/v1/organizations/{org}/billing')


def billing_screen(page, org):
    page.goto(f'{BASE}/o/{org}/billing')
    expect(page.get_by_role('heading', name='Plan and usage')).to_be_visible(timeout=25000)
    expect(page.get_by_role('region', name='Subscription status')).to_be_visible()


def change(page, org, body):
    # Use a genuine CSRF challenge and the same signed-in cookies as the document.
    return page.evaluate("""async ({org,body}) => {
       const csrf = await (await fetch('/api/v1/auth/csrf')).json();
       const response = await fetch('/api/v1/organizations/' + org + '/billing/changes', {
         method: 'POST', headers: {'Content-Type': 'application/json', 'X-CSRFToken': csrf.csrfToken},
         body: JSON.stringify(body)
       });
       return response.status;
    }""", {'org': org, 'body': body})


def assert_forbidden_mutation(page, org):
    assert change(page, org, {'cancel': True, 'expected_revision': 0}) == 403


def public_summary_without_auth(browser, org):
    with closing(browser.new_context()) as anonymous:
        reply = anonymous.request.get(f'{BASE}/api/v1/organizations/{org}/billing')
        assert reply.status in (401, 403), reply.status
        assert 'invoices' not in reply.json()
    print('BILLING FLOW passed: anonymous request cannot read tenant billing', flush=True)


def run():
    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True)
        try:
            with closing(register(browser, 'billing-ci')[0]) as context:
                page = context.pages[0]
                org = company(page, 'Synthetic billing CI')
                overview = page.url
                reply = dashboard(page, org)
                assert reply.status == 200, reply.status
                snapshot = reply.json()
                assert snapshot['mode'] == 'legacy_unmetered'
                page.get_by_role('link', name='Billing', exact=True).click()
                expect(page.get_by_role('heading', name='Plan and usage')).to_be_visible(timeout=25000)
                expect(page.get_by_text('Legacy access', exact=False)).to_be_visible()
                expect(page.get_by_role('heading', name='Simulated invoice history')).to_be_visible()
                expect(page.get_by_text('No invoice records yet.')).to_be_visible()
                expect(page.get_by_role('button', name='Review cancellation')).to_have_count(0)
                capture(page, 'billing-owner')
                page.goto(overview)
                expect(page.get_by_text('No consolidated financial results are available.', exact=False)).to_be_visible()
                print('BILLING FLOW passed: owner navigates legacy billing and returns to overview', flush=True)

                billing_screen(page, org)
                catalog = page.request.get(f'{BASE}/api/v1/billing/plans')
                assert catalog.status == 200, catalog.status
                data = catalog.json()
                assert 'Illustrative test prices' in data['notice']
                prices = {p['code']: p['monthly_price_cents'] for p in data['items']}
                for plan, cents in PRICE.items():
                    assert prices.get(plan) == cents, prices
                    article = page.get_by_role('article').filter(has=page.get_by_role('heading', name=plan, exact=False))
                    expect(article).to_contain_text(f'USD {cents // 100}.{cents % 100:02d}')
                expect(page.get_by_text('No live offer, card collection or charge.', exact=False)).to_be_visible()
                print('BILLING FLOW passed: exact illustrative prices and matching catalog displayed', flush=True)

                assert change(page, org, {'cancel': True, 'expected_revision': 0, 'amount': 1}) == 400
                reply = dashboard(page, org)
                assert reply.status == 200 and reply.json() == snapshot
                print('BILLING FLOW passed: owner cannot submit a browser-supplied charge amount', flush=True)

                public_summary_without_auth(browser, org)
                other, outsider, _ = register(browser, 'billing-outsider')
                with closing(other):
                    company(outsider, 'Billing isolated company')
                    rp = dashboard(outsider, org)
                    assert rp.status == 404, rp.status
                    assert 'invoices' not in rp.json() and 'plans' not in rp.json()
                    print('BILLING FLOW passed: verified user from another tenant sees no billing data', flush=True)

                vc, viewer, email = register(browser, 'billing-viewer')
                with closing(vc):
                    accept(viewer, invite(page, org, email, 'viewer'))
                    billing_screen(viewer, org)
                    expect(viewer.get_by_role('heading', name='Plans', exact=True)).to_be_visible()
                    expect(viewer.get_by_role('heading', name='Simulated invoice history')).to_have_count(0)
                    expect(viewer.get_by_role('button', name='Review cancellation')).to_have_count(0)
                    rp = dashboard(viewer, org)
                    assert rp.status == 200 and 'invoices' not in rp.json()
                    assert_forbidden_mutation(viewer, org)
                    print('BILLING FLOW passed: viewer sees plan, cannot see invoices or change subscription', flush=True)

                    page.goto(f'{BASE}/o/{org}/team')
                    row = page.get_by_role('row').filter(has=page.get_by_role('cell', name=email))
                    row.get_by_role('button', name='Revoke', exact=True).click()
                    page.get_by_role('button', name='Confirm').click()
                    expect(row.get_by_role('cell', name='revoked')).to_be_visible()
                    rp = dashboard(viewer, org)
                    assert rp.status == 404 and 'invoices' not in rp.json()
                    print('BILLING FLOW passed: revoked membership denies next request in same browser session', flush=True)

                ec, editor, email = register(browser, 'billing-editor')
                with closing(ec):
                    accept(editor, invite(page, org, email, 'editor'))
                    billing_screen(editor, org)
                    expect(editor.get_by_role('heading', name='Simulated invoice history')).to_have_count(0)
                    rp = dashboard(editor, org)
                    assert rp.status == 200 and 'invoices' not in rp.json()
                    assert_forbidden_mutation(editor, org)
                    print('BILLING FLOW passed: editor cannot mutate billing or obtain restricted invoice history', flush=True)
        finally:
            browser.close()


if __name__ == '__main__':
    run()
