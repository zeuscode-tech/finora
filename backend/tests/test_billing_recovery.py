"""PostgreSQL worker recovery tests, including SIGKILL during an actual apply."""
import os
import selectors
import subprocess
import sys
import time
import uuid
from datetime import timedelta
from pathlib import Path

from django.contrib.auth import get_user_model
from django.db import connection
from django.test import TransactionTestCase
from django.utils import timezone

from apps.billing.delivery import apply_claim, claim_one, enqueue
from apps.billing.models import BillingDelivery, BillingInvoice, BillingProviderEvent, CheckoutIntent, Plan, Subscription
from apps.billing.provider import LocalTestProvider, canonical_payload
from apps.fx.models import Currency
from apps.organizations.services import create_org


SECRET = "isolated-test-only-worker-recovery-synthetic"


class BillingRecoveryTests(TransactionTestCase):
    def setUp(self):
        Currency.objects.get_or_create(code="USD", defaults={"name": "US Dollar", "minor_units": 2})
        owner = get_user_model().objects.create_user(
            "recovery@example.test", "A long synthetic passphrase #87", verified_at=timezone.now(),
        )
        self.org = create_org(owner, {
            "name": "Worker recovery fixture", "base_currency": "USD",
            "timezone": "UTC", "reporting_start": "2026-01-01",
        }, uuid.uuid4())
        self.plan = Plan.objects.create(
            code="starter", version=42, active=True, monthly_price_cents=2900,
            currency="USD", catalog_digest="a" * 64, limits={},
        )
        self.sub, _ = Subscription.objects.update_or_create(
            organization=self.org, defaults={"plan": self.plan, "source_mode": "local_test"},
        )
        intent = CheckoutIntent.objects.create(
            organization=self.org, actor=owner, plan=self.plan,
            nonce=uuid.uuid4().hex, idempotency_key=uuid.uuid4().hex,
            quoted_cents=2900, currency="USD", expires_at=timezone.now() + timedelta(minutes=15),
        )
        self.now = timezone.now()
        stamp = int(self.now.timestamp())
        provider = LocalTestProvider(SECRET)
        event = provider.event(intent_id=str(intent.pk), outcome="paid", occurred_at=stamp)
        payload = {k: v for k, v in vars(event).items() if k != "environment"}
        self.job = enqueue(canonical_payload(payload), timestamp=str(stamp),
                           signature=provider.sign(payload, stamp), secret=SECRET, now=self.now)

    def test_expired_token_cannot_apply_after_reclaim(self):
        job_id, first = claim_one(now=self.now)
        self.job.refresh_from_db()
        expired = self.job.lease_until + timedelta(milliseconds=5)
        self.assertEqual(claim_one(now=self.now), (None, None))
        second_id, second = claim_one(now=expired)
        self.assertEqual(job_id, second_id)
        self.assertNotEqual(first, second)
        self.assertFalse(apply_claim(job_id, first, secret=SECRET, now=expired))
        self.assertFalse(BillingInvoice.objects.filter(organization=self.org).exists())
        self.assertTrue(apply_claim(job_id, second, secret=SECRET, now=expired))
        self.assertFalse(apply_claim(job_id, second, secret=SECRET, now=expired))
        self.assertEqual(BillingInvoice.objects.filter(organization=self.org).count(), 1)

    def test_process_kill_rolls_back_projection_and_restart_drains_once(self):
        if connection.vendor != "postgresql":
            self.skipTest("Requires PostgreSQL row locks and rollback on disconnect")
        env = dict(os.environ, POSTGRES_DB=connection.settings_dict["NAME"],
                   FINORA_BILLING_MODE="local_test", FINORA_BILLING_ISOLATED_TEST="1",
                   FINORA_BILLING_LOCAL_WEBHOOK_SECRET=SECRET)
        backend = Path(__file__).resolve().parents[1]
        start = "import django; django.setup(); from apps.billing.tasks import drain_local_billing_deliveries\n"
        crash = start + """from datetime import timedelta
import time
from apps.billing import delivery
original = delivery.accept_local_event
delivery.LEASE_DURATION = timedelta(seconds=5)
def checkpoint(*args, **kwargs):
    result = original(*args, **kwargs)
    print('uncommitted-projection', flush=True)
    time.sleep(30)
    return result
delivery.accept_local_event = checkpoint
drain_local_billing_deliveries.run()
"""
        env.setdefault("DJANGO_SETTINGS_MODULE", "config.settings.development")
        worker = subprocess.Popen([sys.executable, "-c", crash], cwd=backend, env=env,
                                  stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        try:
            with selectors.DefaultSelector() as selector:
                selector.register(worker.stdout, selectors.EVENT_READ)
                self.assertTrue(selector.select(15), "worker never opened the application transaction")
                self.assertEqual(worker.stdout.readline().strip(), "uncommitted-projection")
            self.job.refresh_from_db()
            self.assertEqual((self.job.status, self.job.attempts), ("leased", 1))
            self.assertEqual(BillingProviderEvent.objects.filter(organization=self.org).count(), 0)
        finally:
            worker.kill()
            worker.communicate(timeout=5)
        self.assertLess(worker.returncode, 0)
        self.sub.refresh_from_db()
        self.assertEqual(self.sub.revision, 0)
        self.assertFalse(BillingInvoice.objects.filter(organization=self.org).exists())
        # The durable lease was committed before application; wait for bounded recovery.
        time.sleep(max(0, (self.job.lease_until - timezone.now()).total_seconds()) + .1)
        run = start + "print(drain_local_billing_deliveries.run())"
        first = subprocess.run([sys.executable, "-c", run], cwd=backend, env=env,
                               check=True, capture_output=True, text=True, timeout=15)
        repeat = subprocess.run([sys.executable, "-c", run], cwd=backend, env=env,
                                check=True, capture_output=True, text=True, timeout=15)
        self.assertEqual((first.stdout.strip(), repeat.stdout.strip()), ("1", "0"))
        self.job.refresh_from_db()
        self.sub.refresh_from_db()
        self.assertEqual((self.job.status, self.job.attempts, self.sub.revision), ("processed", 2, 1))
        self.assertEqual(BillingProviderEvent.objects.filter(organization=self.org).count(), 1)
        self.assertEqual(BillingInvoice.objects.filter(organization=self.org).count(), 1)
