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
