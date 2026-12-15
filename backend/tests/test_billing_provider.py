"""Synthetic provider contract without external network."""
import os
import unittest
from unittest.mock import patch
from apps.billing.provider import LocalTestProvider, ProviderError, StripeSandboxProvider


class ProviderContractTests(unittest.TestCase):
    def test_deterministic_identity_and_coverage(self):
        provider = LocalTestProvider('synthetic-secret')
        first = provider.event(intent_id='synthetic-intent', outcome='paid', occurred_at=1700000000)
        self.assertEqual(first, provider.event(intent_id='synthetic-intent', outcome='paid', occurred_at=1700000000))
        self.assertNotEqual(first.event_id, provider.event(intent_id='other', outcome='paid', occurred_at=1700000000).event_id)
        with self.assertRaises(ProviderError):
            provider.event(intent_id='synthetic-intent', outcome='paid', occurred_at=1700000000, period_end=1700000000)

    def test_signature_and_timestamp(self):
        provider = LocalTestProvider('synthetic-secret')
        payload = {'outcome': 'paid'}
        sig = provider.sign(payload, 1700000000)
        self.assertTrue(provider.verify(payload, 1700000000, sig, now=1700000000))
        for body, stamp, signature in [(payload, 1700000500, sig), ({'outcome': 'failed'}, 1700000000, sig), (payload, 1700000000, '0'*64)]:
            with self.assertRaises(ProviderError):
                provider.verify(body, stamp, signature, now=1700000000)

    def test_network_disabled(self):
        with patch.dict(os.environ, {}, clear=True):
            with self.assertRaises(ProviderError):
                StripeSandboxProvider(enabled=True, secret_key='sk_test_synthetic')
        with patch.dict(os.environ, {'FINORA_STRIPE_SANDBOX_NETWORK':'enabled'}):
            with self.assertRaises(ProviderError):
                StripeSandboxProvider(enabled=True, secret_key='sk_live_synthetic')
            with self.assertRaises(ProviderError):
                StripeSandboxProvider(enabled=True, secret_key='sk_test_synthetic').checkout()

    def sandbox(self, **kwargs):
        return StripeSandboxProvider(
            enabled=True, secret_key='sk_test_synthetic', account_id='acct_fixture',
            price_ids={'starter:1': 'price_fixture'},
            return_urls=('https://finora.invalid/billing/success', 'https://finora.invalid/billing/cancel'),
            **kwargs,
        )

    @staticmethod
    def checkout_payload(**kwargs):
        payload = {'id': 'cs_test_fixture', 'url': 'https://checkout.stripe.com/c/pay/cs_test_fixture',
                   'livemode': False, 'mode': 'subscription', 'object': 'checkout.session',
                   'customer': 'cus_fixture', 'client_reference_id': 'intent-1'}
        return {**payload, **kwargs}

    @patch.dict(os.environ, {'FINORA_STRIPE_SANDBOX_NETWORK': 'enabled'})
    def test_sandbox_checkout_form_and_boundary(self):
        from unittest.mock import Mock
        from urllib.parse import parse_qs
        from apps.billing.provider import canonical_payload

        transport = Mock(return_value=(200, canonical_payload(self.checkout_payload())))
        p = self.sandbox(transport=transport)
        session = p.checkout(intent_id='intent-1', plan_version='starter:1', customer_id='cus_fixture')
        self.assertEqual(session.session_id, 'cs_test_fixture')
        call = transport.call_args.kwargs
        self.assertEqual(call['url'], 'https://api.stripe.com/v1/checkout/sessions')
        self.assertEqual(call['method'], 'POST')
        self.assertEqual(call['headers']['Stripe-Version'], p.API_VERSION)
        self.assertEqual(call['headers']['Idempotency-Key'], 'finora-checkout-intent-1')
        self.assertEqual(call['headers']['Stripe-Account'], 'acct_fixture')
        self.assertFalse(call['follow_redirects'])
        self.assertEqual(call['timeout'], 5)
        self.assertEqual(call['max_body'], p.MAX_BODY)
        form = parse_qs(call['body'].decode())
        self.assertEqual(form['line_items[0][price]'], ['price_fixture'])
        self.assertEqual(form['metadata[finora_intent_id]'], ['intent-1'])
        self.assertNotIn('amount', form)

    @patch.dict(os.environ, {'FINORA_STRIPE_SANDBOX_NETWORK': 'enabled'})
    def test_sandbox_rejects_live_redirect_mismatches_and_oversize(self):
        from unittest.mock import Mock
        from apps.billing.provider import canonical_payload

        bad = (
            (302, b'{}'), (200, b'x' * (StripeSandboxProvider.MAX_BODY + 1)),
            (200, canonical_payload(self.checkout_payload(livemode=True))),
            (200, canonical_payload(self.checkout_payload(livemode=None))),
            (200, canonical_payload(self.checkout_payload(client_reference_id='other'))),
            (200, canonical_payload(self.checkout_payload(url='https://checkout.stripe.com.evil.invalid'))),
        )
        for response in bad:
            with self.subTest(response=response[0]):
                p = self.sandbox(transport=Mock(return_value=response))
                with self.assertRaises(ProviderError):
                    p.checkout(intent_id='intent-1', plan_version='starter:1', customer_id='cus_fixture')

    @patch.dict(os.environ, {'FINORA_STRIPE_SANDBOX_NETWORK': 'enabled'})
    def test_sandbox_refuses_unconfigured_price_before_transport(self):
        from unittest.mock import Mock

        transport = Mock()
        p = self.sandbox(transport=transport)
        with self.assertRaises(ProviderError):
            p.checkout(intent_id='intent-1', plan_version='invented', customer_id='cus_fixture')
        transport.assert_not_called()
        with patch.dict(os.environ, {'FINORA_STRIPE_SANDBOX_NETWORK': 'disabled'}):
            with self.assertRaises(ProviderError):
                p.checkout(intent_id='intent-1', plan_version='starter:1', customer_id='cus_fixture')
        transport.assert_not_called()
