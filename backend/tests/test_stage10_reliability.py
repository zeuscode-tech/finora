"""Synthetic PostgreSQL/Redis fault drill with real Celery prefork workers."""
import os
import signal
import subprocess
import sys
import tempfile
import time
import unittest
import uuid
from pathlib import Path
from urllib.parse import urlsplit

from django.db import connection
from django.test import TransactionTestCase

from apps.billing.models import BillingInvoice, BillingProviderEvent
from config.celery import app
from tests import test_billing_recovery as fixture

LAUNCH = """
import os, time
from pathlib import Path
from datetime import timedelta
import django
django.setup()
from config.celery import app
if os.environ.get('DRILL_MARKER'):
    from apps.billing import delivery
    original = delivery.accept_local_event
    delivery.LEASE_DURATION = timedelta(seconds=8)
    def checkpoint(*args, **kwargs):
        out = original(*args, **kwargs)
        Path(os.environ['DRILL_MARKER']).write_text('uncommitted')
        time.sleep(30)
        return out
    delivery.accept_local_event = checkpoint
app.worker_main(['worker', '--pool=prefork', '--concurrency=1', '--loglevel=ERROR',
                 '--without-gossip', '--without-mingle', '--without-heartbeat',
                 '-Q', os.environ['DRILL_QUEUE'], '-n', os.environ['DRILL_NODE']])
"""


@unittest.skipUnless(os.getenv("FINORA_STAGE10_REDIS_DRILL") == "1", "Dedicated disposable Redis drill")
class RedisBillingRecovery(TransactionTestCase):
    def setUp(self):
        if (connection.vendor != "postgresql" or not connection.settings_dict["NAME"].startswith("test_")
                or os.environ.get("DJANGO_SETTINGS_MODULE") != "config.settings.ci"
                or urlsplit(app.conf.broker_url).hostname not in {"localhost", "127.0.0.1", "::1"}):
            self.fail("Refusing the drill outside the disposable PostgreSQL/Redis CI profile")
        fixture.BillingRecoveryTests.setUp(self)

    def until(self, predicate, seconds, failure):
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            if predicate():
                return
            time.sleep(.1)
        self.fail(failure)

    def test_kill_uncommitted_projection_then_recover_via_redis(self):
        suffix = uuid.uuid4().hex
        queue = "finora-drill-" + suffix
        env = dict(os.environ, POSTGRES_DB=connection.settings_dict["NAME"],
                   FINORA_BILLING_MODE="local_test", FINORA_BILLING_ISOLATED_TEST="1",
                   FINORA_BILLING_LOCAL_WEBHOOK_SECRET=fixture.SECRET, DRILL_QUEUE=queue)
        task = "apps.billing.tasks.drain_local_billing_deliveries"
        with tempfile.TemporaryDirectory() as temp:
            marker = Path(temp) / "checkpoint"

            def launch(mode, fault=False):
                node = "drill-" + mode + "-" + suffix + "@localhost"
                proc = subprocess.Popen([sys.executable, "-c", LAUNCH], env=dict(
                    env, DRILL_NODE=node, DRILL_MARKER=str(marker) if fault else ""),
                    cwd=Path(__file__).resolve().parents[1], start_new_session=True)
                self.addCleanup(self.stop_tree, proc)
                self.until(lambda: bool(app.control.ping(destination=[node], timeout=.45)),
                           20, "Redis-backed worker did not start")
                return proc

            def status():
                self.job.refresh_from_db()
                return self.job.status

            first = launch("first", True)
            app.send_task(task, queue=queue, ignore_result=True)
            self.until(marker.is_file, 15, "Worker never entered uncommitted projection")
            self.assertEqual(status(), "leased")
            self.assertFalse(BillingInvoice.objects.filter(organization=self.org).exists())
            committed_lease_until = self.job.lease_until
            self.stop_tree(first)
            self.assertLess(first.returncode, 0)
            self.assertFalse(BillingProviderEvent.objects.filter(organization=self.org).exists())

            launch("replacement")
            # Wait for the actual recorded lease to expire, never change DB success state.
            from django.utils import timezone
            self.until(lambda: timezone.now() >= committed_lease_until, 12, "Real lease did not expire")
            # Dispatch the same broker task that Beat periodically publishes.
            app.send_task(task, queue=queue, ignore_result=True)
            self.until(lambda: status() == "processed", 15, "Replacement failed to drain")
            replay = app.send_task(task, queue=queue)
            self.assertEqual(replay.get(timeout=15), 0)
            self.sub.refresh_from_db()
            self.assertEqual((self.job.attempts, self.sub.revision), (2, 1))
            self.assertEqual(BillingProviderEvent.objects.filter(organization=self.org).count(), 1)
            self.assertEqual(BillingInvoice.objects.filter(organization=self.org).count(), 1)

    @staticmethod
    def stop_tree(proc):
        if proc.poll() is None:
            os.killpg(proc.pid, signal.SIGKILL)
            proc.wait(timeout=5)


from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from http.cookiejar import CookieJar
import json
import math
from urllib.error import HTTPError
from urllib.request import HTTPCookieProcessor, Request, build_opener

from django.contrib.auth import get_user_model
from django.test import LiveServerTestCase
from django.utils import timezone

from apps.fx.models import Currency
from apps.organizations.services import create_org


@unittest.skipUnless(os.getenv("FINORA_STAGE10_REDIS_DRILL") == "1", "Dedicated disposable workload")
class ParallelWorkspaceReadback(LiveServerTestCase):
    def test_parallel_sessions_report_reads_and_independent_account_writes(self):
        if connection.vendor != "postgresql" or not connection.settings_dict["NAME"].startswith("test_"):
            self.fail("Workload requires a disposable PostgreSQL test DB")
        Currency.objects.get_or_create(code="USD", defaults={"name": "US Dollar", "minor_units": 2})
        password = "Synthetic CI password #923-Q"
        populations = []
        for i in range(4):
            actor = get_user_model().objects.create_user(f"lane-d-{i}@example.test", password,
                                                        verified_at=timezone.now())
            org = create_org(actor, {"name": f"Isolated workload {i}", "base_currency": "USD",
                                     "timezone": "UTC", "reporting_start": "2020-01-01"}, uuid.uuid4())
            populations.append((actor.email, str(org.pk)))

        def traffic(index):
            email, org_id = populations[index]
            peer_id = populations[(index + 1) % len(populations)][1]
            browser = build_opener(HTTPCookieProcessor(CookieJar()))
            measurements = []

            def call(label, endpoint, payload=None, expected=200, csrf=None):
                headers = {}
                if payload is not None:
                    headers["Content-Type"] = "application/json"
                if csrf:
                    headers["X-CSRFToken"] = csrf
                if label == "write":
                    headers["Idempotency-Key"] = str(uuid.uuid4())
                req = Request(self.live_server_url + "/api/v1/" + endpoint,
                              data=json.dumps(payload).encode() if payload is not None else None,
                              headers=headers)
                t = time.monotonic()
                try:
                    res = browser.open(req, timeout=20)
                except HTTPError as error:
                    res = error
                with res:
                    status, body = res.status, json.load(res)
                measurements.append((label, (time.monotonic() - t) * 1000))
                self.assertEqual(status, expected, f"{label}: unexpected response class")
                return body

            initial_token = call("csrf", "auth/csrf")["csrfToken"]
            call("login", "auth/login", {"email": email, "password": password}, csrf=initial_token)
            token = call("csrf", "auth/csrf")["csrfToken"]
            base = f"organizations/{org_id}/"
            marker = f"synthetic-account-lane-{index}"
            account = call("write", base + "accounts", {"name": marker, "currency": "USD", "type": "bank",
                           "opening_on": "2020-01-01", "opening_balance": "1000"}, expected=201, csrf=token)
            for iteration in range(12):
                page = call("own_read", base + f"accounts/{account['id']}")
                self.assertEqual(page["name"], marker)
                call("expected_denial", f"organizations/{peer_id}/accounts", expected=404)
                if iteration % 4 == 0:
                    call("report", base + "reports/cash-flow?from=2020-01-01&to_exclusive=2020-02-01")
            return measurements

        with ThreadPoolExecutor(max_workers=4) as pool:
            observations = [sample for lane in pool.map(traffic, range(4)) for sample in lane]
        counts = Counter(label for label, _ in observations)
        self.assertEqual(counts, {"csrf": 8, "login": 4, "write": 4, "own_read": 48,
                                  "expected_denial": 48, "report": 12})
        evidence = {}
        for label in sorted(counts):
            sample = sorted(v for k, v in observations if k == label)
            evidence[label] = {"count": len(sample), "p50_ms": round(sample[math.ceil(len(sample)*.50)-1],2),
                               "p95_ms": round(sample[math.ceil(len(sample)*.95)-1],2),
                               "max_ms": round(sample[-1],2)}
        print("FINORA_RELEASE_CONCURRENT " + json.dumps({"clients":4, "workspaces":4,
              "requests":len(observations), "measurements":evidence}, sort_keys=True), flush=True)


class OperationsSignals(TransactionTestCase):
    def test_dependency_fault_is_visible_without_echoing_sensitive_values(self):
        import runpy
        from unittest.mock import patch
        collector = runpy.run_path(str(Path(__file__).resolve().parents[2] /
                                      "tests/release/operations/collect.py"))["collect"]
        canary = "synthetic-sensitive-canary"
        with patch("django.core.cache.cache.get", side_effect=ConnectionError(canary)), \
             patch("apps.ingestion.storage.master", return_value=object()), \
             patch("apps.ingestion.storage.client", side_effect=OSError(canary)):
            result = collector(100, 300)
        self.assertEqual(result["services"]["database"]["status"], "ok")
        self.assertEqual(result["services"]["import_key"]["status"], "ok")
        self.assertEqual(set(result["alerts"]), {"cache_unavailable", "object_store_unavailable"})
        self.assertEqual(set(result["queues"]), {"import", "export", "bank", "assistant", "billing"})
        for queue in result["queues"].values():
            self.assertEqual(queue, {"depth": 0, "oldest_seconds": 0, "max_attempt": 0,
                                     "expired_leases": 0})
        self.assertNotIn(canary, json.dumps(result))
