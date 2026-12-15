"""Real Compose/Chromium billing journeys; no intercepted APIs or payment network."""
from contextlib import closing
import os
import subprocess

from playwright.sync_api import expect, sync_playwright
from foundation_support import BASE, PASSWORD, accept, capture, company, invite, register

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


def local_operator(*args):
    subprocess.run(['docker', 'compose', 'exec', '-T', 'api', 'python', 'manage.py', *args], check=True)


def managed_checkout(page, org, email):
    local_operator('billing_test', 'trial', '--organization', org, '--owner', email, '--plan', 'team')
    billing_screen(page, org)
    subscription = page.get_by_role('region', name='Subscription status')
    expect(subscription).to_contain_text('Trial ends')
    expect(subscription).to_contain_text('Current plan: team')
    print('BILLING FLOW passed: existing synthetic owner starts a labeled no-card trial', flush=True)

    checkout = page.get_by_role('region', name='Local test checkout')
    review = checkout.get_by_role('form', name='Confirm local checkout')
    checkout.get_by_role('button', name='Review local checkout').click()
    expect(review).to_contain_text('USD 59.00')
    review.get_by_role('button', name='Back without confirming').click()
    expect(review).to_have_count(0)
    expect(checkout.get_by_text('Pending synthetic evidence')).to_have_count(0)
    print('BILLING FLOW passed: abandon an exact plan quote without creating checkout', flush=True)

    checkout.get_by_role('button', name='Review local checkout').click()
    review.get_by_label('Confirm with your account password').fill('incorrect synthetic password')
    review.get_by_role('button', name='Confirm local test intent').click()
    expect(checkout.get_by_role('alert')).to_contain_text('Password verification failed')
    expect(checkout.get_by_text('Pending synthetic evidence')).to_have_count(0)
    print('BILLING FLOW passed: password rejection does not create a checkout', flush=True)

    review.get_by_label('Confirm with your account password').fill(PASSWORD)
    with page.expect_response(lambda r: r.url.endswith('/billing/checkout') and r.request.method == 'POST') as confirmation:
        review.get_by_role('button', name='Confirm local test intent').click()
    response = confirmation.value
    assert response.status == 201, response.status
    intent = response.json()['id']
    expect(checkout.get_by_role('status')).to_contain_text('Pending synthetic evidence')
    assert dashboard(page, org).json()['subscription']['state'] == 'trial'
    capture(page, 'billing-owner-pending')
    print('BILLING FLOW passed: confirmed pending local checkout does not grant paid access', flush=True)

    local_operator('billing_test', 'pay', '--organization', org, '--owner', email,
                   '--plan', 'team', '--intent', intent)
    local_operator('shell', '-c', 'from apps.billing.tasks import drain_local_billing_deliveries; drain_local_billing_deliveries()')
    checkout.get_by_role('button', name='Refresh test status').click()
    expect(checkout.get_by_role('status')).to_contain_text('Simulated payment verified')
    page.reload()
    expect(subscription).to_contain_text('active')
    expect(page.get_by_role('row').filter(has_text='simulated_paid')).to_contain_text('USD 59.00')
    capture(page, 'billing-owner-active')
    print('BILLING FLOW passed: worker applied signed evidence and verified invoice survives reload', flush=True)

    changes = page.get_by_role('form', name='Confirm billing change')
    page.get_by_role('button', name='Review cancellation').click()
    changes.get_by_label('Confirm billing change with your account password').fill(PASSWORD)
    changes.get_by_role('button', name='Confirm simulated change').click()
    expect(subscription).to_contain_text('Cancellation is scheduled')
    expect(page.get_by_role('row').filter(has_text='simulated_paid')).to_have_count(1)
    capture(page, 'billing-owner-cancel')
    print('BILLING FLOW passed: cancellation schedules the boundary without removing verified history', flush=True)

    page.get_by_role('button', name='Review resumption').click()
    changes.get_by_label('Confirm billing change with your account password').fill(PASSWORD)
    changes.get_by_role('button', name='Confirm simulated change').click()
    expect(subscription.get_by_text('Cancellation is scheduled', exact=False)).to_have_count(0)
    expect(subscription).to_contain_text('active')
    expect(page.get_by_role('row').filter(has_text='simulated_paid')).to_have_count(1)
    print('BILLING FLOW passed: resume cancels the future cutoff without charging again', flush=True)

    page.get_by_role('button', name='Review starter').click()
    changes.get_by_label('Confirm billing change with your account password').fill(PASSWORD)
    changes.get_by_role('button', name='Confirm simulated change').click()
    expect(subscription).to_contain_text('Scheduled plan: starter')
    expect(subscription).to_contain_text('Current plan: team')
    capture(page, 'billing-owner-downgrade')
    print('BILLING FLOW passed: downgrade does not retroactively change the active plan', flush=True)


def run():
    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True)
        try:
            owner_context, _, owner_email = register(browser, 'billing-ci')
            with closing(owner_context) as context:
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
                if os.environ.get('FINORA_BILLING_BROWSER_SYNTHETIC') == '1':
                    managed_checkout(page, org, owner_email)
        finally:
            browser.close()


if __name__ == '__main__':
    run()
