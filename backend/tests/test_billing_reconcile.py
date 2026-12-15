import json
import uuid
from datetime import timedelta
from io import StringIO

from django.contrib.auth import get_user_model
from django.core.management import CommandError, call_command
from django.test import TestCase, override_settings
from django.utils import timezone

from apps.billing.models import BillingInvoice, CheckoutIntent, Plan, Subscription, SubscriptionEvent
from apps.billing.provider import LocalTestProvider, canonical_payload
from apps.billing.webhook import accept_local_event
from apps.fx.models import Currency
from apps.organizations.models import Organization, OrganizationMembership


@override_settings(BILLING_MODE="local_test", BILLING_ENFORCEMENT_ENABLED=True)
class ReconciliationTests(TestCase):
    def setUp(self):
        self.owner = get_user_model().objects.create_user(
            "billing-owner-reconcile@example.test", "synthetic long test phrase 786!",
            verified_at=timezone.now(),
        )
        self.currency, _ = Currency.objects.get_or_create(
            code="USD", defaults={"name": "US Dollar", "minor_units": 2},
        )
        self.org = self.organization("Owner organization")
        self.other = self.organization("Unrelated organization")
        self.member = OrganizationMembership.objects.create(
            organization=self.org, user=self.owner, role="owner",
        )
        self.plan = Plan.objects.create(
            code="starter", version=282, monthly_price_cents=2900, catalog_digest="b" * 64,
        )
        self.sub = Subscription.objects.create(
            organization=self.org, plan=self.plan, source_mode="local_test",
        )
        self.intent = self.make_intent()

    def organization(self, name):
        return Organization.objects.create(
            name=name, base_currency=self.currency, reporting_start=timezone.localdate(),
            timezone="UTC",
        )

    def make_intent(self):
        return CheckoutIntent.objects.create(
            organization=self.org, actor=self.owner, plan=self.plan, nonce=uuid.uuid4().hex,
            idempotency_key=uuid.uuid4().hex, quoted_cents=2900, currency="USD",
            expires_at=timezone.now() + timedelta(minutes=15),
        )

    def apply(self, outcome, days=30, intent=None):
        intent = intent or self.intent
        stamp = int(timezone.now().timestamp())
        secret = "test-only synthetic signing secret"
        provider = LocalTestProvider(secret)
        evidence = provider.event(
            intent_id=str(intent.pk), outcome=outcome, occurred_at=stamp,
            period_start=stamp, period_end=stamp + days * 86400,
        )
        payload = {key: value for key, value in vars(evidence).items() if key != "environment"}
        return accept_local_event(
            canonical_payload(payload), timestamp=stamp, signature=provider.sign(payload, stamp),
            secret=secret, now=stamp,
        )

    def report(self, org):
        out = StringIO()
        call_command("billing_reconcile", organization=org.pk, owner=self.owner.email, stdout=out)
        return json.loads(out.getvalue())

    def test_paid_evidence_links_exact_invoice_and_discloses_no_details(self):
        event, created = self.apply("paid")
        self.assertTrue(created)
        self.assertEqual(event.status, "processed")
        self.assertEqual(BillingInvoice.objects.get().external_invoice_id, event.event_id)
        report = self.report(self.org)
        self.assertEqual(report["missing_invoices"], 0)
        self.assertEqual(report["invoices_without_evidence"], 0)
        self.assertFalse(report["coverage_mismatch"])
        self.assertNotIn(event.event_id, json.dumps(report))
        with self.assertRaises(CommandError):
            self.report(self.other)

    def test_revoked_initial_actor_is_unresolved_without_sale(self):
        self.member.state = "revoked"
        self.member.save(update_fields=["state"])
        row, _ = self.apply("paid")
        self.assertEqual((row.status, row.safe_reason), ("unresolved", "checkout_owner_not_current"))
        self.assertFalse(BillingInvoice.objects.exists())
        self.assertFalse(SubscriptionEvent.objects.exists())
        with self.assertRaises(CommandError):
            self.report(self.org)

    def test_initial_failure_is_immutable_unresolved_and_no_grace(self):
        row, _ = self.apply("failed")
        self.assertEqual((row.status, row.safe_reason), ("unresolved", "no_verified_renewal_boundary"))
        self.sub.refresh_from_db()
        self.assertIsNone(self.sub.grace_ends_at)
        self.assertEqual(self.sub.revision, 0)
        self.assertEqual(self.report(self.org)["review_queue"][0]["count"], 1)

    def test_conflicting_terminal_evidence_never_supersedes_paid(self):
        self.apply("paid")
        row, _ = self.apply("canceled")
        self.assertEqual((row.status, row.safe_reason), ("unresolved", "intent_already_terminal"))
        self.assertEqual(BillingInvoice.objects.count(), 1)
        self.assertEqual(SubscriptionEvent.objects.count(), 1)
        self.intent.refresh_from_db()
        self.assertEqual(self.intent.status, "paid")

    def test_revoked_renewal_actor_cannot_extend_a_verified_previous_period(self):
        now = timezone.now()
        self.sub.period_start = now - timedelta(days=31)
        self.sub.period_end = self.sub.paid_through_at = now - timedelta(days=1)
        self.sub.provider_state = "verified"
        self.sub.save()
        old_deadline = self.sub.paid_through_at
        self.member.state = "revoked"
        self.member.save(update_fields=["state"])
        event, _ = self.apply("paid")
        self.assertEqual((event.status, event.safe_reason), ("unresolved", "checkout_owner_not_current"))
        self.sub.refresh_from_db()
        self.assertEqual(self.sub.paid_through_at, old_deadline)
        self.assertFalse(BillingInvoice.objects.exists())

    def test_early_decline_at_the_exact_renewal_boundary_preserves_paid_period(self):
        now = timezone.now()
        stamp = int(now.timestamp())
        self.sub.period_start = now - timedelta(days=29)
        self.sub.period_end = self.sub.paid_through_at = now.replace(microsecond=0) + timedelta(days=1)
        self.sub.provider_state = "verified"
        self.sub.save()
        boundary = int(self.sub.paid_through_at.timestamp())
        secret = "only synthetic worker test environment"
        provider = LocalTestProvider(secret)
        evidence = provider.event(intent_id=str(self.intent.pk), outcome="failed",
                                  occurred_at=stamp, period_start=boundary, period_end=boundary+30*86400)
        payload = {key:value for key,value in vars(evidence).items() if key!="environment"}
        event, _ = accept_local_event(canonical_payload(payload), timestamp=stamp,
            signature=provider.sign(payload,stamp), secret=secret, now=stamp)
        self.assertEqual(event.status, "processed")
        self.sub.refresh_from_db()
        self.assertEqual(self.sub.grace_ends_at, self.sub.paid_through_at + timedelta(days=7))
        self.assertFalse(BillingInvoice.objects.exists())

    def test_cross_tenant_invoice_and_historical_edits_are_rejected_in_postgres(self):
        from django.db import IntegrityError, transaction

        event, _ = self.apply("paid")
        invoice = BillingInvoice.objects.get(external_invoice_id=event.event_id)
        with self.assertRaises(IntegrityError), transaction.atomic():
            BillingInvoice.objects.create(organization=self.other, subscription=self.sub,
                provider="local_test", external_invoice_id="synthetic-wrong-tenant",
                currency="USD", status="simulated_paid", total_cents=2900, paid_cents=2900)
        with self.assertRaises(IntegrityError), transaction.atomic():
            BillingInvoice.objects.filter(pk=invoice.pk).update(total_cents=1)
        with self.assertRaises(IntegrityError), transaction.atomic():
            SubscriptionEvent.objects.filter(subscription=self.sub).delete()
        with self.assertRaises(IntegrityError), transaction.atomic():
            CheckoutIntent.objects.filter(pk=self.intent.pk).update(status="pending")
        self.assertEqual(BillingInvoice.objects.get(pk=invoice.pk).total_cents, 2900)
        self.assertEqual(SubscriptionEvent.objects.filter(subscription=self.sub).count(), 1)
