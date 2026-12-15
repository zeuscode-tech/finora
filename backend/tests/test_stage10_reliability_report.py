"""Real broker and prefork process-loss export drill, with private S3 transport."""
import base64
import hashlib
import os
import signal
import subprocess
import sys
import tempfile
import time
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch
from urllib.parse import urlsplit

from django.db import connection
from django.test import TransactionTestCase
from django.utils import timezone

from apps.reporting import objects, tasks
from apps.reporting.models import ReportArtifact, ReportExportJob
from config.celery import app
from tests import test_financial_engine as financial
from tests import test_report_export_domain as fixture


LAUNCH = """
import os, time
from datetime import timedelta
from pathlib import Path
import django
django.setup()
from apps.reporting import tasks
from config.celery import app
app.conf.task_default_queue = os.environ['DRILL_QUEUE']
if os.environ.get('DRILL_MARKER'):
    tasks.LEASE = timedelta(seconds=10)
    before_finish = tasks.finish
    def checkpoint(*args, **kwargs):
        if kwargs.get('sha') and kwargs.get('size'):
            Path(os.environ['DRILL_MARKER']).touch()
            time.sleep(40)
        return before_finish(*args, **kwargs)
    tasks.finish = checkpoint
app.worker_main(['worker','--pool=prefork','--concurrency=1','--loglevel=ERROR',
                 '--without-gossip','--without-mingle','--without-heartbeat',
                 '-Q',os.environ['DRILL_QUEUE'],'-n',os.environ['DRILL_NODE']])
"""


@unittest.skipUnless(os.getenv("FINORA_STAGE10_EXPORT_DRILL") == "1", "Dedicated Redis/private S3 drill")
class RedisReportRecovery(financial.Reading, TransactionTestCase):
    req = fixture.ReportCopies.req
    reviewed = fixture.ReportCopies.reviewed
    snapshot = fixture.ReportCopies.snapshot
    job_input = staticmethod(fixture.ReportCopies.job_input)

    def setUp(self):
        db = connection.settings_dict
        s3 = urlsplit(os.environ.get("FINORA_STATEMENT_ENDPOINT", ""))
        if (connection.vendor != "postgresql" or not db["NAME"].startswith("test_")
                or os.environ.get("DJANGO_SETTINGS_MODULE") != "config.settings.ci"
                or urlsplit(app.conf.broker_url).hostname not in {"localhost", "127.0.0.1", "::1"}
                or s3.scheme != "http" or s3.hostname not in {"localhost", "127.0.0.1", "::1"}):
            self.fail("Refusing to run outside a disposable CI PG/Redis/loopback object-store profile")
        super().setUp()
        self.root = self.prefix + "/reports/"
        self.query = {"from": "2024-04-01", "to_exclusive": "2024-05-01", "display": "native", "bucket": "month"}
        env = patch.dict(os.environ, {
            "FINORA_STATEMENT_KEY": base64.b64encode(os.urandom(32)).decode(),
            "FINORA_STATEMENT_DEV_BOOTSTRAP": "0",
        })
        env.start()
        self.addCleanup(env.stop)

    def until(self, predicate, seconds, failure):
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            if predicate():
                return
            time.sleep(.1)
        self.fail(failure)

    @staticmethod
    def stop_tree(proc):
        if proc.poll() is None:
            os.killpg(proc.pid, signal.SIGKILL)
            proc.wait(timeout=5)

    def test_verified_upload_survives_worker_loss_but_only_recovery_publishes(self):
        self.movement("25.35", "operating_revenue")
        snapshot = self.snapshot()
        org = str(self.org.pk)
        suffix = uuid.uuid4().hex
        queue = "finora-export-drill-" + suffix
        env = dict(os.environ, POSTGRES_DB=connection.settings_dict["NAME"], DRILL_QUEUE=queue)
        with tempfile.TemporaryDirectory() as temp:
            marker = Path(temp) / "uploaded"

            def launch(mode, fault=False):
                node = "export-" + mode + "-" + suffix + "@localhost"
                proc = subprocess.Popen([sys.executable, "-c", LAUNCH], env=dict(
                    env, DRILL_NODE=node, DRILL_MARKER=str(marker) if fault else ""),
                    cwd=Path(__file__).resolve().parents[1], start_new_session=True)
                self.addCleanup(self.stop_tree, proc)
                self.until(lambda: bool(app.control.ping(destination=[node], timeout=.45)),
                           25, "Report worker did not start")
                return proc

            worker = launch("fault", True)
            with patch.object(tasks, "dispatch"):
                # Suppress the initial broker wake so the dedicated test queue is isolated.
                queued = self.req("exports", self.job_input(snapshot), 202, uuid.uuid4())
            pk = queued["id"]
            app.send_task("apps.reporting.tasks.recover", queue=queue, ignore_result=True)
            self.until(marker.exists, 20, "Worker did not verify its private upload before publication")
            row = ReportExportJob.objects.get(pk=pk)
            self.assertEqual((row.status, row.attempt, row.ready_artifact), ("processing", 1, None))
            old = ReportArtifact.objects.get(job=row)
            self.addCleanup(objects.delete, objects.key(org, pk, old.pk))
            fence_expires = row.lease_until
            self.stop_tree(worker)
            self.assertLess(worker.returncode, 0)
            self.assertEqual(ReportExportJob.objects.get(pk=pk).status, "processing")

            launch("replacement")
            self.until(lambda: timezone.now() >= fence_expires, 15, "Lease did not expire")
            app.send_task("apps.reporting.tasks.recover", queue=queue, ignore_result=True)

            def ready():
                row.refresh_from_db()
                return row.status == "ready"

            self.until(ready, 20, "Periodic recovery task did not publish a replacement export")
            self.assertEqual(row.attempt, 2)
            self.assertNotEqual(row.ready_artifact, old.pk)
            self.assertEqual(ReportArtifact.objects.filter(job=row).count(), 2)
            self.addCleanup(objects.delete, objects.key(org, pk, row.ready_artifact))
            self.assertFalse(tasks.finish(org, pk, old, size=row.size_bytes, sha=row.sha256))
            ready_view = self.client.get(self.root + "exports/" + pk).json()
            download = self.client.get(ready_view["download_path"])
            self.assertEqual(download.status_code, 200)
            data = b"".join(download.streaming_content) if download.streaming else download.content
            self.assertEqual(hashlib.sha256(data).hexdigest(), row.sha256)
            self.assertIn(b"25.35", data)
            # Old object was private and not published. Verify it's still authenticated
            # against identical content; guarded retention decides when it may be removed.
            self.assertEqual(objects.get(objects.key(org, pk, old.pk), row.size_bytes, row.sha256), data)
            self.assertIsNone(tasks.claim(org, pk))
            self.assertEqual(ReportArtifact.objects.filter(job=row).count(), 2)
            print("FINORA_EXPORT_RECOVERY actual_workers=2 claims=2 publications=1", flush=True)
