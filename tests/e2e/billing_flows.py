"""Real Compose/Chromium billing journeys; no intercepted APIs or payment network."""
from contextlib import closing
import json
import os
from pathlib import Path
import subprocess
import time
from uuid import uuid4

from playwright.sync_api import expect, sync_playwright
from foundation_support import BASE, PASSWORD, accept, capture, company, invite, register
from financial_flows import account

PRICE = {'starter': 2900, 'team': 5900, 'scale': 11900}
EVIDENCE = Path(__file__).parent / 'screenshots' / 'billing-journeys.json'
JOURNEYS = []


def passed(slug, description):
    assert slug not in JOURNEYS, slug
    JOURNEYS.append(slug)
    print(f'BILLING FLOW passed: {description}', flush=True)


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
    passed('anonymous-denied', 'anonymous request cannot read tenant billing')


def local_operator(*args):
    subprocess.run(['docker', 'compose', 'exec', '-T', 'api', 'python', 'manage.py', *args], check=True)



def apply_through_worker(page, org, intent_id, expected):
    # Enqueue a real Celery task via Redis. Never call the task body in the
    # browser runner: a missing worker or broker must make this journey fail.
    local_operator('shell', '-c',
        'from apps.billing.tasks import drain_local_billing_deliveries; drain_local_billing_deliveries.delay()')
    expires = time.monotonic() + 30
    while time.monotonic() < expires:
        reply = page.request.get(f'{BASE}/api/v1/organizations/{org}/billing/checkout/{intent_id}')
        assert reply.status == 200, reply.status
        state = reply.json()['status']
        if state == expected:
            return
        assert state == 'pending', state
        time.sleep(.25)
    raise AssertionError('Billing worker did not publish the expected final status in time')

def managed_checkout(page, org, email):
    local_operator('billing_test', 'trial', '--organization', org, '--owner', email, '--plan', 'team')
    billing_screen(page, org)
    subscription = page.get_by_role('region', name='Subscription status')
    expect(subscription).to_contain_text('Trial ends')
    expect(subscription).to_contain_text('Current plan: team')
    passed('no-card-trial', 'existing synthetic owner starts a labeled no-card trial')

    checkout = page.get_by_role('region', name='Local test checkout')
    review = checkout.get_by_role('form', name='Confirm local checkout')
    checkout.get_by_role('button', name='Review local checkout').click()
    expect(review).to_contain_text('USD 59.00')
    review.get_by_role('button', name='Back without confirming').click()
    expect(review).to_have_count(0)
    expect(checkout.get_by_text('Pending synthetic evidence')).to_have_count(0)
    passed('abandon-quote', 'abandon an exact plan quote without creating checkout')

    checkout.get_by_role('button', name='Review local checkout').click()
    review.get_by_label('Confirm with your account password').fill('incorrect synthetic password')
    review.get_by_role('button', name='Confirm local test intent').click()
    expect(checkout.get_by_role('alert')).to_contain_text('Password verification failed')
    expect(checkout.get_by_text('Pending synthetic evidence')).to_have_count(0)
    passed('password-rejected', 'password rejection does not create a checkout')

    review.get_by_label('Confirm with your account password').fill(PASSWORD)
    with page.expect_response(lambda r: r.url.endswith('/billing/checkout') and r.request.method == 'POST') as confirmation:
        review.get_by_role('button', name='Confirm local test intent').click()
    response = confirmation.value
    assert response.status == 201, response.status
    intent = response.json()['id']
    expect(checkout.get_by_role('status')).to_contain_text('Pending synthetic evidence')
    assert dashboard(page, org).json()['subscription']['state'] == 'trial'
    capture(page, 'billing-owner-pending')
    passed('pending-checkout', 'confirmed pending local checkout does not grant paid access')

    local_operator('billing_test', 'pay', '--organization', org, '--owner', email,
                   '--plan', 'team', '--intent', intent)
    apply_through_worker(page, org, intent, 'paid')
    checkout.get_by_role('button', name='Refresh test status').click()
    expect(checkout.get_by_role('status')).to_contain_text('Simulated payment verified')
    page.reload()
    expect(subscription).to_contain_text('active')
    expect(page.get_by_role('row').filter(has_text='simulated_paid')).to_contain_text('USD 59.00')
    capture(page, 'billing-owner-active')
    passed('verified-invoice', 'worker applied signed evidence and verified invoice survives reload')

    changes = page.get_by_role('form', name='Confirm billing change')
    page.get_by_role('button', name='Review cancellation').click()
    changes.get_by_label('Confirm billing change with your account password').fill(PASSWORD)
    changes.get_by_role('button', name='Confirm simulated change').click()
    expect(subscription).to_contain_text('Cancellation is scheduled')
    expect(page.get_by_role('row').filter(has_text='simulated_paid')).to_have_count(1)
    capture(page, 'billing-owner-cancel')
    passed('cancel-at-boundary', 'cancellation schedules the boundary without removing verified history')

    page.get_by_role('button', name='Review resumption').click()
    changes.get_by_label('Confirm billing change with your account password').fill(PASSWORD)
    changes.get_by_role('button', name='Confirm simulated change').click()
    expect(subscription.get_by_text('Cancellation is scheduled', exact=False)).to_have_count(0)
    expect(subscription).to_contain_text('active')
    expect(page.get_by_role('row').filter(has_text='simulated_paid')).to_have_count(1)
    passed('reopen-renewal', 'resume cancels the future cutoff without charging again')

    page.get_by_role('button', name='Review starter').click()
    changes.get_by_label('Confirm billing change with your account password').fill(PASSWORD)
    changes.get_by_role('button', name='Confirm simulated change').click()
    expect(subscription).to_contain_text('Scheduled plan: starter')
    expect(subscription).to_contain_text('Current plan: team')
    capture(page, 'billing-owner-downgrade')
    passed('scheduled-downgrade', 'downgrade does not retroactively change the active plan')


def browser_post(page, org, path, body, headers=None):
    return page.evaluate("""async ({org,path,body,headers}) => {
        const csrf = await (await fetch('/api/v1/auth/csrf')).json();
        const r = await fetch('/api/v1/organizations/' + org + '/' + path, {
            method: 'POST',
            headers: {'Content-Type': 'application/json', 'X-CSRFToken': csrf.csrfToken, ...headers},
            body: JSON.stringify(body)
        });
        return {status:r.status, body:await r.json(), etag:r.headers.get('etag')};
    }""", {'org': org, 'path': path, 'body': body, 'headers': headers or {}})


def downgrade_over_cap(page, org, email):
    """Renew at a guarded synthetic boundary while preserving over-cap resources."""
    # The current Team plan allows four accounts; Starter allows three.
    names = [f"Stage 10 retained billing account {index}" for index in range(1, 5)]
    for name in names:
        account(page, org, name, "USD", "1.00")
    before = dashboard(page, org).json()
    assert before["usage"]["accounts"] == {"used": 4, "limit": 10}
    assert before["subscription"]["scheduled_plan"] == "starter"
    assert len(before["invoices"]) == 1
    old_invoice = before["invoices"][0]

    # Move only subscription boundary clocks in a named disposable fixture.
    # Provider evidence, the historical invoice, and resources are never edited.
    local_operator("shell", "-c", f"""from datetime import timedelta
from django.conf import settings
from django.utils import timezone
from apps.billing.models import Subscription
assert settings.BILLING_MODE == 'local_test' and settings.BILLING_ENFORCEMENT_ENABLED
past = timezone.now() - timedelta(minutes=1)
assert Subscription.objects.filter(organization_id={org!r},
    organization__name='Stage 10 Billing Boundary', source_mode='local_test',
    status='active', plan__code='team', scheduled_plan__code='starter',
    scheduled_cancel=False, paid_through_at__gt=past).update(
    period_end=past, paid_through_at=past) == 1""")

    billing_screen(page, org)
    checkout = page.get_by_role("region", name="Local test checkout")
    checkout.get_by_role("button", name="Review local checkout").click()
    review = checkout.get_by_role("form", name="Confirm local checkout")
    expect(review).to_contain_text("USD 29.00")
    review.get_by_label("Confirm with your account password").fill(PASSWORD)
    with page.expect_response(lambda r: r.url.endswith("/billing/checkout") and
                              r.request.method == "POST") as event:
        review.get_by_role("button", name="Confirm local test intent").click()
    assert event.value.status == 201
    intent = event.value.json()["id"]
    assert dashboard(page, org).json()["subscription"]["plan"] == "team"
    local_operator("billing_test", "pay", "--organization", org, "--owner", email,
                   "--plan", "starter", "--intent", intent)
    apply_through_worker(page, org, intent, "paid")

    billing_screen(page, org)
    subscription = page.get_by_role("region", name="Subscription status")
    expect(subscription).to_contain_text("Current plan: starter")
    expect(subscription).to_contain_text("active")
    expect(page.get_by_role("row").filter(has_text="simulated_paid")).to_have_count(2)
    expect(page.get_by_text("4 / 3", exact=True)).to_be_visible()
    current = dashboard(page, org).json()
    assert current["subscription"]["scheduled_plan"] is None
    assert current["usage"]["accounts"] == {"used": 4, "limit": 3}
    assert len(current["invoices"]) == 2 and old_invoice in current["invoices"]

    denied = browser_post(page, org, "accounts",
        {"name": "Stage 10 over-cap denied", "type": "bank", "currency": "USD",
         "opening_on": "2020-01-01", "opening_balance": "1.00", "source_kind": "manual"},
        {"Idempotency-Key": str(uuid4())})
    assert denied["status"] == 409
    assert dashboard(page, org).json()["usage"]["accounts"] == {"used": 4, "limit": 3}
    page.goto(f"{BASE}/o/{org}/accounts")
    for name in names:
        expect(page.get_by_text(name, exact=True)).to_be_visible()
    expect(page.get_by_text("Stage 10 over-cap denied", exact=True)).to_have_count(0)
    passed("renewal-over-cap", "verified Starter renewal preserves four accounts and blocks new ones")


def managed_boundaries(browser):
    context, page, email = register(browser, 'billing-boundaries')
    with closing(context):
        org = company(page, 'Billing boundaries')
        local_operator('billing_test', 'trial', '--organization', org, '--owner', email, '--plan', 'starter')
        billing_screen(page, org)
        quote = browser_post(page, org, 'billing/checkout/preview', {})
        assert quote['status'] == 200 and quote['body']['revision'] == 0
        assert change(page, org, {'plan_code': 'team', 'expected_revision': 0, 'password': PASSWORD}) == 200
        key = str(uuid4())
        old = {'review': quote['body']['review'], 'password': PASSWORD}
        stale = browser_post(page, org, 'billing/checkout', old,
                             {'If-Match': quote['etag'], 'Idempotency-Key': key})
        assert stale['status'] == 412, stale
        passed('stale-quote', 'owner cannot confirm a quote after the subscription revision advances')

        fresh = browser_post(page, org, 'billing/checkout/preview', {})
        assert fresh['status'] == 200, fresh
        form = {'review': fresh['body']['review'], 'password': PASSWORD}
        headers = {'If-Match': fresh['etag'], 'Idempotency-Key': str(uuid4())}
        first = browser_post(page, org, 'billing/checkout', form, headers)
        replay = browser_post(page, org, 'billing/checkout', form, headers)
        assert first['status'] == 201 and replay['status'] == 200
        assert first['body']['id'] == replay['body']['id']
        assert dashboard(page, org).json()['subscription']['state'] == 'trial'
        passed('idempotent-replay', 'duplicate confirmation reuses the original pending intent without upgrading')

        local_operator('billing_test', 'fail', '--organization', org, '--owner', email,
                       '--plan', fresh['body']['plan'], '--intent', first['body']['id'])
        apply_through_worker(page, org, first['body']['id'], 'failed')
        intent = page.request.get(f"{BASE}/api/v1/organizations/{org}/billing/checkout/{first['body']['id']}")
        assert intent.status == 200 and intent.json()['status'] == 'failed', intent.status
        state = dashboard(page, org).json()
        assert state['subscription']['state'] == 'trial'
        assert not any(i['status'] == 'simulated_paid' for i in state['invoices'])
        passed('signed-failure', 'signed failure evidence does not grant access or a paid invoice')

        # Status containment across two companies owned by the same authenticated actor.
        other = company(page, 'Billing second tenant')
        r = page.request.get(f"{BASE}/api/v1/organizations/{other}/billing/checkout/{first['body']['id']}")
        assert r.status == 404, r.status
        assert 'quoted_cents' not in r.json()
        passed('foreign-checkout', 'same owner cannot use checkouts across company scope')

        page.goto(f'{BASE}/o/{org}/billing')
        invite(page, org, 'billing-reserve-' + str(uuid4()) + '@example.test', 'viewer')
        seats = dashboard(page, org).json()['usage']['seats']
        assert seats == {'used': 2, 'limit': 2}
        denied = browser_post(page, org, 'invitations',
                              {'email': 'over-cap-' + str(uuid4()) + '@example.test', 'role': 'viewer'})
        assert denied['status'] == 409, denied
        assert dashboard(page, org).json()['usage']['seats'] == seats
        passed('seat-quota', 'pending invitation reserves the last seat without over-allocating')

        for i in range(3):
            account(page, org, f'Billing quota bank {i+1}', 'USD', '1.00')
        summary = dashboard(page, org).json()
        assert summary['usage']['accounts'] == {'used': 3, 'limit': 3}
        payload = {'name': 'Billing quota forbidden', 'type': 'bank', 'currency': 'USD',
                   'opening_on': '2020-01-01', 'opening_balance': '1.00', 'source_kind': 'manual'}
        denied = browser_post(page, org, 'accounts', payload, {'Idempotency-Key': str(uuid4())})
        assert denied['status'] == 409, denied
        assert dashboard(page, org).json()['usage']['accounts'] == {'used': 3, 'limit': 3}
        passed('account-quota', 'account creation stops at the real Starter quota')

        # Backdate this disposable trial via the isolated CI operator, not the API.
        local_operator('shell', '-c', f"""from datetime import timedelta
from django.conf import settings
from django.utils import timezone
from apps.billing.models import Subscription
assert settings.BILLING_MODE == 'local_test' and settings.BILLING_ENFORCEMENT_ENABLED
now = timezone.now()
assert Subscription.objects.filter(organization_id={org!r}, source_mode='local_test',
    status='trial', organization__name='Billing boundaries').update(
    trial_started_at=now-timedelta(days=15), trial_ends_at=now-timedelta(days=1)) == 1""")
        billing_screen(page, org)
        expect(page.get_by_role('region', name='Subscription status')).to_contain_text('restricted')
        denied = browser_post(page, org, 'accounts', payload, {'Idempotency-Key': str(uuid4())})
        assert denied['status'] == 403, denied
        capture(page, 'billing-owner-restricted')
        passed('trial-expiry', 'past trial boundary blocks new financial growth without waiting for a worker')

        page.goto(f'{BASE}/o/{org}/accounts')
        expect(page.get_by_text('Billing quota bank 1', exact=True)).to_be_visible()
        expect(page.get_by_text('Billing quota bank 3', exact=True)).to_be_visible()
        passed('expired-history', 'authorized historical accounts remain accessible after expiry')

        billing_screen(page, org)
        checkout = page.get_by_role('region', name='Local test checkout')
        checkout.get_by_role('button', name='Review local checkout').click()
        review = checkout.get_by_role('form', name='Confirm local checkout')
        expect(review).to_contain_text('USD 59.00')
        review.get_by_label('Confirm with your account password').fill(PASSWORD)
        with page.expect_response(lambda r: r.url.endswith('/billing/checkout') and r.request.method == 'POST') as result:
            review.get_by_role('button', name='Confirm local test intent').click()
        assert result.value.status == 201, result.value.status
        local_operator('billing_test', 'pay', '--organization', org, '--owner', email,
                       '--plan', 'team', '--intent', result.value.json()['id'])
        apply_through_worker(page, org, result.value.json()['id'], 'paid')
        page.reload()
        subscription = page.get_by_role('region', name='Subscription status')
        expect(subscription).to_contain_text('active')
        expect(subscription).to_contain_text('Current plan: team')
        expect(page.get_by_role('row').filter(has_text='simulated_paid')).to_contain_text('USD 59.00')
        capture(page, 'billing-owner-recovered')
        passed('synthetic-recovery', 'verified post-expiry evidence restores access to the scheduled plan')


def run():
    JOURNEYS.clear()
    EVIDENCE.unlink(missing_ok=True)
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
                passed('legacy-owner', 'owner navigates legacy billing and returns to overview')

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
                passed('exact-catalog', 'exact illustrative prices and matching catalog displayed')

                assert change(page, org, {'cancel': True, 'expected_revision': 0, 'amount': 1}) == 400
                reply = dashboard(page, org)
                assert reply.status == 200 and reply.json() == snapshot
                passed('forged-amount', 'owner cannot submit a browser-supplied charge amount')

                public_summary_without_auth(browser, org)
                other, outsider, _ = register(browser, 'billing-outsider')
                with closing(other):
                    company(outsider, 'Billing isolated company')
                    rp = dashboard(outsider, org)
                    assert rp.status == 404, rp.status
                    assert 'invoices' not in rp.json() and 'plans' not in rp.json()
                    passed('tenant-denied', 'verified user from another tenant sees no billing data')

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
                    passed('viewer-read-only', 'viewer sees plan, cannot see invoices or change subscription')

                    page.goto(f'{BASE}/o/{org}/team')
                    row = page.get_by_role('row').filter(has=page.get_by_role('cell', name=email))
                    row.get_by_role('button', name='Revoke', exact=True).click()
                    page.get_by_role('button', name='Confirm').click()
                    expect(row.get_by_role('cell', name='revoked')).to_be_visible()
                    rp = dashboard(viewer, org)
                    assert rp.status == 404 and 'invoices' not in rp.json()
                    passed('revocation', 'revoked membership denies next request in same browser session')

                ec, editor, email = register(browser, 'billing-editor')
                with closing(ec):
                    accept(editor, invite(page, org, email, 'editor'))
                    billing_screen(editor, org)
                    expect(editor.get_by_role('heading', name='Simulated invoice history')).to_have_count(0)
                    rp = dashboard(editor, org)
                    assert rp.status == 200 and 'invoices' not in rp.json()
                    assert_forbidden_mutation(editor, org)
                    passed('editor-denied', 'editor cannot mutate billing or obtain restricted invoice history')
                if os.environ.get('FINORA_BILLING_BROWSER_SYNTHETIC') == '1':
                    managed_checkout(page, org, owner_email)
                    managed_boundaries(browser)
        finally:
            browser.close()
    if os.environ.get('FINORA_BILLING_BROWSER_SYNTHETIC') == '1':
        assert len(JOURNEYS) == 25, JOURNEYS
        EVIDENCE.write_text(json.dumps(JOURNEYS, indent=2) + "\n", encoding="utf-8")


if __name__ == '__main__':
    run()
