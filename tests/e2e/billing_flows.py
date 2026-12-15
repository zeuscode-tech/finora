"""Real Compose/Chromium billing smoke; synthetic organization, no payment network."""
import json
from playwright.sync_api import expect, sync_playwright
from foundation_support import BASE, capture, company, register


def run():
    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True)
        context, page, _ = register(browser, 'billing-ci')
        try:
            org_id = company(page, 'Synthetic billing CI')
            response = page.request.get(f'{BASE}/api/v1/organizations/{org_id}/billing')
            assert response.status == 200, f'Authenticated billing read: {response.status}'
            snapshot = response.json()
            assert isinstance(snapshot.get('plans'), list), 'Billing catalog missing'
            page.goto(f'{BASE}/o/{org_id}/billing')
            expect(page.get_by_role('heading', name='Plan and usage')).to_be_visible(timeout=25000)
            expect(page.get_by_text('No live offer, card collection or charge.', exact=False)).to_be_visible()
            expect(page.get_by_text('Legacy access', exact=False)).to_be_visible()
            expect(page.get_by_role('heading', name='Simulated invoice history')).to_be_visible()
            expect(page.get_by_text('No invoice records yet.')).to_be_visible()
            expect(page.get_by_role('button', name='Review cancellation')).to_have_count(0)
            capture(page, 'billing-owner')
            catalog = page.request.get(f'{BASE}/api/v1/billing/plans')
            assert catalog.status == 200
            assert 'Illustrative test prices' in catalog.json()['notice']
            print('BILLING FLOW passed: authenticated owner, synthetic catalog, invoice state, four responsive widths', flush=True)
        finally:
            context.close()
            browser.close()

if __name__ == '__main__':
    run()
