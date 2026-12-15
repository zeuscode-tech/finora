"""Billing authorization and legacy compatibility against real Django storage."""
import uuid
import json
from datetime import timedelta
from django.contrib.auth import get_user_model
from django.db import DatabaseError, connection, transaction
from django.test import TestCase, override_settings
from django.utils import timezone
from rest_framework.test import APIRequestFactory, force_authenticate

from apps.fx.models import Currency
from apps.organizations.models import OrganizationMembership
from apps.organizations.services import create_org
from apps.billing.models import Plan, Subscription, BillingInvoice, CheckoutIntent, BillingProviderEvent
from apps.billing.provider import LocalTestProvider, ProviderError
from apps.billing.webhook import accept_local_event
from apps.ingestion.models import TransactionSource
from apps.billing.views import BillingDashboard, BillingChanges, PlanCatalog


@override_settings(BILLING_MODE='local_test', BILLING_ENFORCEMENT_ENABLED=True,
                   CACHES={"default":{"BACKEND":"django.core.cache.backends.locmem.LocMemCache"}})
class BillingHTTPTests(TestCase):
    def setUp(self):
        Currency.objects.create(code='USD', name='US Dollar', minor_units=2)
        User = get_user_model()
        self.owner = User.objects.create_user('billing-owner@example.test',
            'A long synthetic passphrase #87', verified_at=timezone.now())
        self.viewer = User.objects.create_user('billing-viewer@example.test',
            'A long synthetic passphrase #87', verified_at=timezone.now())
        self.other = User.objects.create_user('billing-other@example.test',
            'A long synthetic passphrase #87', verified_at=timezone.now())
        self.org = create_org(self.owner, {'name': 'Synthetic billing', 'base_currency': 'USD',
            'timezone': 'UTC', 'reporting_start': '2026-01-01'}, uuid.uuid4())
        OrganizationMembership.objects.create(organization=self.org, user=self.viewer, role='viewer')
        self.plan = Plan.objects.create(code='starter', version=42, active=True,
            monthly_price_cents=2900, currency='USD', catalog_digest='a' * 64,
            limits={'seats': 2, 'accounts': 3, 'original_postings': 1000})
        self.sub = Subscription.objects.create(organization=self.org, plan=self.plan,
            source_mode='local_test', trial_started_at=timezone.now(),
            trial_ends_at=timezone.now() + timedelta(days=14))
        BillingInvoice.objects.create(organization=self.org, subscription=self.sub,
            provider='local_test', external_invoice_id='synthetic-invoice-1', currency='USD',
            total_cents=2900, paid_cents=2900, status='simulated_paid')
        self.factory = APIRequestFactory()

    def call(self, view, user, *, data=None, org=None):
        request = (self.factory.post('/billing', data, format='json') if data is not None
                   else self.factory.get('/billing'))
        force_authenticate(request, user=user)
        return view.as_view()(request, org_id=org or self.org.pk)

    def test_catalog_and_owner_invoice_visibility(self):
        request = self.factory.get('/billing/plans')
        force_authenticate(request, user=self.owner)
        catalog = PlanCatalog.as_view()(request)
        self.assertEqual(catalog.status_code, 200)
        self.assertEqual(catalog.data['items'][0]['monthly_price_cents'], 2900)
        owner = self.call(BillingDashboard, self.owner)
        self.assertEqual(owner.status_code, 200)
        self.assertEqual(owner.data['subscription']['state'], 'trial')
        self.assertEqual(owner.data['usage']['seats']['used'], 2)
        self.assertEqual(len(owner.data['invoices']), 1)
        viewer = self.call(BillingDashboard, self.viewer)
        self.assertEqual(viewer.status_code, 200)
        self.assertNotIn('invoices', viewer.data)

    def test_cross_tenant_and_unrelated_actor_cannot_read(self):
        self.assertEqual(self.call(BillingDashboard, self.other).status_code, 404)
        self.assertEqual(self.call(BillingDashboard, self.owner, org=uuid.uuid4()).status_code, 404)

    def test_viewer_cannot_mutate_and_stale_revision_fails(self):
        body = {'plan_code': 'team', 'expected_revision': 0}
        self.assertEqual(self.call(BillingChanges, self.viewer, data=body).status_code, 403)
        self.assertEqual(self.call(BillingChanges, self.owner,
            data={'cancel': True, 'expected_revision': 1, 'password':'A long synthetic passphrase #87'}).status_code, 400)
        self.sub.refresh_from_db()
        self.assertEqual(self.sub.revision, 0)

    def test_owner_schedule_is_audit_recorded_and_does_not_bill(self):
        response = self.call(BillingChanges, self.owner,
            data={'cancel': True, 'expected_revision': 0, 'password':'A long synthetic passphrase #87'})
        self.assertEqual(response.status_code, 200)
        self.sub.refresh_from_db()
        self.assertTrue(self.sub.scheduled_cancel)
        self.assertEqual(self.sub.revision, 1)
        self.assertEqual(self.sub.subscriptionevent_set.count(), 1)
        self.assertEqual(BillingInvoice.objects.filter(organization=self.org).count(), 1)

    def local_event(self, intent, outcome, *, start, end, occurred=None):
        secret = 'only-for-synthetic-isolated-test-123456789'
        provider = LocalTestProvider(secret)
        occurred = max(occurred or int(timezone.now().timestamp()), int(intent.created_at.timestamp()))
        evidence = provider.event(intent_id=str(intent.pk), outcome=outcome,
            occurred_at=occurred, period_start=start, period_end=end)
        payload = dict(event_id=evidence.event_id, intent_id=evidence.intent_id,
            outcome=outcome, occurred_at=occurred, period_start=start, period_end=end)
        raw = json.dumps(payload, sort_keys=True, separators=(',', ':')).encode()
        return raw, provider.sign(payload, occurred), occurred, secret

    def intent(self):
        return CheckoutIntent.objects.create(organization=self.org, actor=self.owner,
            plan=self.plan, nonce=uuid.uuid4().hex, idempotency_key=uuid.uuid4().hex,
            quoted_cents=2900, currency='USD', expires_at=timezone.now() + timedelta(minutes=15))

    def test_signed_paid_period_is_simulated_exactly_once_and_not_a_financial_posting(self):
        now = int(timezone.now().timestamp())
        raw, signature, timestamp, secret = self.local_event(self.intent(), 'paid',
            start=now, end=now + 30 * 86400)
        before = TransactionSource.objects.filter(organization=self.org).count()
        first, created = accept_local_event(raw, timestamp=timestamp,
            signature=signature, secret=secret)
        second = None
        for _ in range(100):
            second, repeated = accept_local_event(raw, timestamp=timestamp,
                signature=signature, secret=secret)
            self.assertFalse(repeated)
        self.assertTrue(created)
        self.assertFalse(repeated)
        self.assertEqual(first.pk, second.pk)
        self.sub.refresh_from_db()
        self.assertEqual(self.sub.provider_state, 'verified')
        self.assertEqual(self.sub.revision, 1)
        self.assertEqual(BillingProviderEvent.objects.filter(organization=self.org).count(), 1)
        self.assertEqual(BillingInvoice.objects.filter(organization=self.org).count(), 2)
        self.assertEqual(TransactionSource.objects.filter(organization=self.org).count(), before)

    def test_event_collision_and_wrong_signature_leave_projection_unchanged(self):
        now = int(timezone.now().timestamp())
        raw, signature, timestamp, secret = self.local_event(self.intent(), 'paid',
            start=now, end=now + 30 * 86400)
        with self.assertRaises(ProviderError):
            accept_local_event(raw, timestamp=timestamp, signature='0' * 64, secret=secret)
        self.assertEqual(BillingProviderEvent.objects.filter(organization=self.org).count(), 0)
        accept_local_event(raw, timestamp=timestamp, signature=signature, secret=secret)
        modified = json.loads(raw)
        modified['occurred_at'] += 1
        collision = json.dumps(modified, sort_keys=True, separators=(',', ':')).encode()
        provider = LocalTestProvider(secret)
        with self.assertRaises(ProviderError):
            accept_local_event(collision, timestamp=timestamp,
                signature=provider.sign(modified, timestamp), secret=secret)
        self.sub.refresh_from_db()
        self.assertEqual(self.sub.revision, 1)

    def test_published_plan_terms_reject_direct_sql_change(self):
        self.plan.published_at = timezone.now()
        self.plan.save(update_fields=['published_at'])
        with self.assertRaises(DatabaseError):
            with transaction.atomic():
                with connection.cursor() as cursor:
                    cursor.execute('UPDATE billing_plan SET monthly_price_cents = %s WHERE id = %s',
                                   [1, self.plan.pk])
        self.plan.refresh_from_db()
        self.assertEqual(self.plan.monthly_price_cents, 2900)

    @override_settings(BILLING_LOCAL_WEBHOOK_SECRET='only-for-synthetic-isolated-test-123456789')
    def test_http_delivery_persists_before_worker_and_replay_is_exact_once(self):
        from django.test import Client
        from apps.billing.delivery import process_one
        from apps.billing.models import BillingDelivery

        now = int(timezone.now().timestamp())
        raw, signature, stamp, secret = self.local_event(
            self.intent(), "paid", start=now, end=now + 30 * 86400,
        )
        url = "/api/v1/billing/webhooks/local-test"
        client = Client(enforce_csrf_checks=True)
        args = dict(data=raw, content_type="application/json",
                    HTTP_X_FINORA_TIMESTAMP=str(stamp), HTTP_X_FINORA_SIGNATURE=signature)
        self.assertEqual(client.post(url, **args).status_code, 202)
        self.assertEqual(client.post(url, **args).status_code, 202)
        self.assertEqual(BillingDelivery.objects.count(), 1)
        self.sub.refresh_from_db()
        self.assertEqual(self.sub.revision, 0)
        self.assertTrue(process_one(secret=secret))
        self.assertFalse(process_one(secret=secret))
        self.sub.refresh_from_db()
        self.assertEqual(self.sub.revision, 1)
        self.assertEqual(BillingDelivery.objects.get().status, "processed")

    @override_settings(BILLING_LOCAL_WEBHOOK_SECRET='only-for-synthetic-isolated-test-123456789')
    def test_http_invalid_raw_signature_and_disabled_mode_do_not_enqueue(self):
        from apps.billing.models import BillingDelivery

        now = int(timezone.now().timestamp())
        raw, signature, stamp, _ = self.local_event(
            self.intent(), "paid", start=now, end=now + 30 * 86400,
        )
        url = "/api/v1/billing/webhooks/local-test"
        args = dict(content_type="application/json", HTTP_X_FINORA_TIMESTAMP=str(stamp),
                    HTTP_X_FINORA_SIGNATURE=signature)
        self.assertEqual(self.client.post(url, data=raw + b" ", **args).status_code, 400)
        with self.settings(BILLING_MODE="disabled"):
            self.assertEqual(self.client.post(url, data=raw, **args).status_code, 404)
        self.assertFalse(BillingDelivery.objects.exists())

    def test_delivery_operational_retry_rolls_back_projection(self):
        from unittest.mock import patch
        from django.db import OperationalError
        from apps.billing.delivery import enqueue, process_one
        from apps.billing.models import BillingDelivery

        now = timezone.now()
        stamp = int(now.timestamp())
        raw, signature, _, secret = self.local_event(
            self.intent(), "paid", start=stamp, end=stamp + 30 * 86400, occurred=stamp,
        )
        enqueue(raw, timestamp=str(stamp), signature=signature, secret=secret, now=now)
        with patch("apps.billing.delivery.accept_local_event", side_effect=OperationalError):
            self.assertTrue(process_one(secret=secret, now=now))
        job = BillingDelivery.objects.get()
        self.assertEqual((job.status, job.attempts), ("pending", 1))
        self.assertFalse(process_one(secret=secret, now=now))
        self.assertTrue(process_one(secret=secret, now=now + timedelta(seconds=31)))
        job.refresh_from_db()
        self.assertEqual((job.status, job.attempts), ("processed", 2))

    def test_stale_failure_does_not_remove_a_newer_paid_period(self):
        paid_intent = self.intent()
        fail_intent = self.intent()
        now = int(timezone.now().timestamp())
        raw, sig, stamp, secret = self.local_event(
            paid_intent, "paid", start=now, end=now + 30 * 86400,
        )
        accept_local_event(raw, timestamp=stamp, signature=sig, secret=secret)
        raw, sig, stamp, secret = self.local_event(
            fail_intent, "failed", start=now, end=now + 30 * 86400,
        )
        event, _ = accept_local_event(raw, timestamp=stamp, signature=sig, secret=secret)
        self.assertEqual(event.status, "stale")
        self.sub.refresh_from_db()
        self.assertEqual(self.sub.revision, 1)
        self.assertEqual(self.sub.provider_state, "verified")
        self.assertIsNone(self.sub.grace_ends_at)

    def test_positive_future_coverage_is_not_activated_early(self):
        intent = self.intent()
        now = int(timezone.now().timestamp())
        raw, sig, stamp, secret = self.local_event(
            intent, "paid", start=now + 86400, end=now + 30 * 86400,
        )
        with self.assertRaises(ProviderError):
            accept_local_event(raw, timestamp=stamp, signature=sig, secret=secret)
        self.sub.refresh_from_db()
        self.assertEqual(self.sub.revision, 0)
