"""Explicit synthetic PostgreSQL workload; not collected by ordinary test discovery.

Run the Docker/CI settings against a disposable local PostgreSQL 17 with:
    FINORA_RUN_BILLING_WORKLOAD=1 python manage.py test tests.billing_workload

Usage identities exercise admission, not accounting postings. A populated real
financial fixture is fingerprinted separately before and after billing.
"""
import hashlib
import json
import os
import resource
import time
from dataclasses import asdict
from datetime import datetime, timedelta, timezone
from statistics import median
from uuid import UUID

from django.conf import settings
from django.core.serializers.json import DjangoJSONEncoder
from django.db import connection, transaction
from django.test import TransactionTestCase, override_settings

from apps.accounts.models import AccountBalanceSnapshot, FinancialAccount, OpeningBalance
from apps.billing.models import BillingDelivery, BillingInvoice, BillingProviderEvent, CheckoutIntent, Plan, Subscription, SubscriptionEvent, UsageEvent, UsageWindow
from apps.billing.provider import LocalTestProvider, canonical_payload
from apps.billing.quota import QuotaExceeded, admit_original
from apps.billing.delivery import enqueue, process_one
from apps.billing.service import effective_state
from apps.finance.models import TransactionClassification
from apps.ingestion.models import Transaction, TransactionSource
from tests.test_transactions import Base

COUNT = 20_000
AT = datetime(2035, 1, 25, tzinfo=timezone.utc)
SECRET = b"finora-workload-synthetic-fixture-only"


def financial_snapshot():
    output = {}
    for model in (FinancialAccount, OpeningBalance, AccountBalanceSnapshot, Transaction, TransactionSource, TransactionClassification):
        digest = hashlib.sha256()
        count = 0
        for row in model.objects.order_by("pk").values().iterator(chunk_size=1000):
            digest.update(json.dumps(row, cls=DjangoJSONEncoder, sort_keys=True).encode())
            digest.update(b"\n")
            count += 1
        output[model._meta.label] = (count, digest.hexdigest())
    return output


def timed(items, operation):
    samples = []
    for item in items:
        start = time.perf_counter()
        operation(item)
        samples.append(time.perf_counter() - start)
    return {
        "count":len(samples),
        "first_after_seed_ms": round(samples[0] * 1000, 3),
        "median_ms": round(median(samples) * 1000, 3),
        "max_ms": round(max(samples) * 1000, 3),
        "operation_seconds": round(sum(samples), 3),
    }


@override_settings(BILLING_ENFORCEMENT_ENABLED=True, CACHES={"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}})
class BillingWorkload(Base, TransactionTestCase):
    def setUp(self):
        if os.environ.get("FINORA_RUN_BILLING_WORKLOAD") != "1":
            self.fail("Requires explicit FINORA_RUN_BILLING_WORKLOAD=1")
        self.assertEqual(connection.vendor, "postgresql")
        self.assertTrue(170000 <= connection.pg_version < 180000)
        self.assertTrue(str(connection.settings_dict["NAME"]).startswith("test_"))
        self.assertIn(settings.DATABASES["default"]["HOST"], ("", "localhost", "127.0.0.1", "db"))
        super().setUp()

    def test_20k_usage_and_20k_signed_provider_events(self):
        self.create_tx("19.30")
        self.assertEqual(self.balance()["amount"], "1019.30")
        before = financial_snapshot()
        plan, _ = Plan.objects.get_or_create(code="scale", version=1, defaults={
            "monthly_price_cents": 11900, "currency": "USD",
            "limits": {"postings": COUNT, "accounts": 30, "seats": 20},
        })
        self.assertEqual(plan.monthly_price_cents, 11900)
        for org in (self.org, self.org2):
            Subscription.objects.update_or_create(organization=org, defaults={
                "plan": plan, "source_mode": "local_test", "status": "trial",
                "trial_started_at": AT - timedelta(days=1), "trial_ends_at": AT + timedelta(days=13),
            })

        def usage(n, expected, org=self.org, actor=self.owner, at=AT):
            with transaction.atomic():
                self.assertIs(admit_original(org, actor, UUID(int=n + 1), now=at), expected)

        results = {"usage_write": timed(range(COUNT), lambda n: usage(n, True))}
        results["usage_replay"] = timed(range(COUNT), lambda n: usage(n, False))
        with self.assertRaises(QuotaExceeded):
            usage(COUNT, True)
        usage(0, True, self.org2, self.other)
        usage(COUNT, True, at=AT.replace(month=2, day=1))
        self.assertEqual(list(UsageWindow.objects.filter(organization=self.org).order_by("starts_at").values_list("consumed", flat=True)), [COUNT, 1])
        self.assertEqual(UsageEvent.objects.filter(organization=self.org).count(), COUNT + 1)
        self.assertEqual(UsageEvent.objects.filter(organization=self.org2).count(), 1)

        CheckoutIntent.objects.bulk_create([
            CheckoutIntent(id=UUID(int=n + 1), organization=self.org, actor=self.owner, plan=plan,
                nonce=f"synthetic-workload-{n}", idempotency_key=f"workload-{n}",
                quoted_cents=11900, currency="USD", expires_at=AT + timedelta(days=1))
            for n in range(COUNT)
        ], batch_size=500)
        provider = LocalTestProvider(SECRET)
        stamped = int(AT.timestamp())

        def provider_event(n, replay=False):
            start = stamped if n == 0 else stamped + 30 * 86400
            fields = asdict(provider.event(intent_id=str(UUID(int=n + 1)),
                outcome="paid" if n == 0 else "failed", occurred_at=stamped,
                period_start=start, period_end=start + 30 * 86400))
            fields.pop("environment")
            job = enqueue(canonical_payload(fields), timestamp=str(stamped),
                signature=provider.sign(fields, stamped), secret=SECRET,
                now=AT + timedelta(microseconds=n))
            self.assertEqual((job.status, job.attempts), ("processed", 1) if replay else ("pending", 0))

        results["provider_enqueue"] = timed(range(COUNT), provider_event)
        self.assertEqual(BillingDelivery.objects.filter(status="pending", attempts=0).count(), COUNT)
        self.assertFalse(BillingProviderEvent.objects.exists())
        processing_now = AT + timedelta(seconds=1)

        def process(_):
            self.assertTrue(process_one(secret=SECRET, now=processing_now))

        results["provider_process"] = timed(range(COUNT), process)
        self.assertFalse(process_one(secret=SECRET, now=processing_now))
        self.assertEqual(BillingDelivery.objects.filter(status="processed", attempts=1).count(), COUNT)
        subscription = Subscription.objects.get(organization=self.org)
        self.assertEqual(subscription.paid_through_at, AT + timedelta(days=30))
        self.assertEqual(subscription.grace_ends_at, AT + timedelta(days=37))
        self.assertEqual(effective_state(subscription, AT + timedelta(days=29)), "active")
        self.assertEqual(effective_state(subscription, AT + timedelta(days=30)), "grace")
        self.assertEqual(effective_state(subscription, AT + timedelta(days=37)), "restricted")
        checkpoint = subscription.revision
        results["provider_replay"] = timed(range(COUNT), lambda n: provider_event(n, replay=True))
        self.assertEqual(BillingDelivery.objects.count(), COUNT)
        self.assertFalse(process_one(secret=SECRET, now=processing_now))
        self.assertEqual(Subscription.objects.get(organization=self.org).revision, checkpoint)
        self.assertEqual(SubscriptionEvent.objects.filter(organization=self.org).count(), COUNT)
        self.assertEqual(BillingInvoice.objects.filter(organization=self.org).count(), 1)
        self.assertFalse(BillingProviderEvent.objects.filter(organization=self.org2).exists())
        qs = BillingProviderEvent.objects.filter(organization=self.org)
        pages = 0
        seen = set()
        cursor = None
        max_bytes = 0
        while True:
            batch = list((qs if cursor is None else qs.filter(pk__gt=cursor)).order_by("pk").values_list("pk", "event_id")[:50])
            if not batch:
                break
            pages += 1
            self.assertTrue(seen.isdisjoint(event_id for _, event_id in batch))
            seen.update(event_id for _, event_id in batch)
            max_bytes = max(max_bytes, len(json.dumps(batch, cls=DjangoJSONEncoder).encode()))
            cursor = batch[-1][0]
        self.assertEqual(len(seen), COUNT)
        self.assertEqual(qs.count(), COUNT)
        self.assertEqual(pages, COUNT // 50)
        self.assertEqual(financial_snapshot(), before)
        self.assertEqual(self.balance()["amount"], "1019.30")
        results.update({"provider_count": len(seen), "provider_queue_processed_once": COUNT, "provider_db_pages": pages, "max_page_json_bytes": max_bytes,
                        "usage_count_primary_month": COUNT, "financial_fixtures": before,
                        "max_rss_kib_linux": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss})
        print("FINORA_BILLING_WORKLOAD", json.dumps(results, sort_keys=True), flush=True)
