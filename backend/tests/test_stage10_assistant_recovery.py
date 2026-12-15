"""Deterministic assistant recovery with disposable PostgreSQL and Redis."""
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from urllib.parse import urlsplit
from uuid import uuid4

from django.db import connection
from django.test import TransactionTestCase, override_settings
from django.utils import timezone

from apps.assistant import jobs, lifecycle
from apps.assistant.models import AssistantJob, AssistantTurn, ExternalDay
from apps.audit.models import AuditLog
from config.celery import app
from tests import test_assistant_lifecycle as fixture
from tests.test_accounts import FinancialFixture
from tests import test_stage10_reliability_report as report_fixture


WORKER = """
import os, time
from pathlib import Path
import django
django.setup()
from apps.assistant import jobs
from config.celery import app
app.conf.task_default_queue = os.environ['DRILL_QUEUE']
if os.environ.get('DRILL_MARKER'):
    publish = jobs.publish
    def checkpoint(*args, **kwargs):
        Path(os.environ['DRILL_MARKER']).touch()
        time.sleep(35)
        return publish(*args, **kwargs)
    jobs.publish = checkpoint
app.worker_main(['worker','--pool=prefork','--concurrency=1','--loglevel=ERROR',
                 '--without-gossip','--without-mingle','--without-heartbeat',
                 '-Q',os.environ['DRILL_QUEUE'],'-n',os.environ['DRILL_NODE']])
"""


@unittest.skipUnless(os.getenv("FINORA_STAGE10_REDIS_DRILL") == "1", "Dedicated Redis drill")
@override_settings(ASSISTANT_MODE="deterministic")
class AssistantWorkerRecovery(FinancialFixture, TransactionTestCase):
    thread = fixture.PrivateLifecycle.thread
    submit = fixture.PrivateLifecycle.submit
    until = report_fixture.RedisReportRecovery.until
    stop_tree = staticmethod(report_fixture.RedisReportRecovery.stop_tree)

    def setUp(self):
        if (connection.vendor != "postgresql" or not connection.settings_dict["NAME"].startswith("test_")
                or os.environ.get("DJANGO_SETTINGS_MODULE") != "config.settings.ci"
                or urlsplit(app.conf.broker_url).hostname not in {"localhost", "127.0.0.1", "::1"}):
            self.fail("Refusing to run outside disposable CI PostgreSQL and localhost Redis")
        super().setUp()
        import base64
        import json
        from unittest.mock import patch
        directory = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.marker = directory / "calculation-finished"
        keyring = directory / "assistant-keys.json"

        def key():
            return base64.b64encode(os.urandom(32)).decode()

        keyring.write_text(json.dumps({"active": "test", "keys": {"test": key()}, "lookup": key()}))
        keyring.chmod(0o600)
        self.enterContext(patch.dict(os.environ, {
            "FINORA_ASSISTANT_KEYRING_FILE": str(keyring),
            "FINORA_ASSISTANT_MODE": "deterministic",
            "FINORA_ASSISTANT_ISOLATED_TEST": "1",
        }))

    def test_process_loss_before_fenced_answer_publication_recovers_once(self):
        from unittest.mock import patch
        account = self.create()
        thread = self.thread()
        with patch("apps.assistant.tasks.dispatch"):
            turn_data, _ = self.submit(thread, scope={"from": "2020-01-01", "to_exclusive": "2020-01-03",
                                                      "account_id": [account["id"]]})
        job = AssistantJob.objects.get(turn_id=turn_data["id"])
        turn = AssistantTurn.objects.get(pk=turn_data["id"])
        org = str(self.org.pk)
        suffix = uuid4().hex
        queue = "finora-assistant-drill-" + suffix
        args = dict(org_id=self.org.pk, user=self.owner, thread_id=thread["id"], turn_id=turn.pk)
        env = dict(os.environ, POSTGRES_DB=connection.settings_dict["NAME"], DRILL_QUEUE=queue,
                   FINORA_ASSISTANT_LEASE_SECONDS="10")

        def launch(mode, fault=False):
            node = "assistant-" + mode + "-" + suffix + "@localhost"
            proc = subprocess.Popen([sys.executable, "-c", WORKER], env=dict(
                env, DRILL_NODE=node, DRILL_MARKER=str(self.marker) if fault else ""),
                cwd=Path(__file__).resolve().parents[1], start_new_session=True)
            self.addCleanup(self.stop_tree, proc)
            self.until(lambda: bool(app.control.ping(destination=[node], timeout=.45)),
                       25, "Assistant worker did not start")
            return proc

        recover = "apps.assistant.tasks.recover_assistant_jobs"
        first = launch("fault", True)
        app.send_task(recover, queue=queue, ignore_result=True)
        self.until(self.marker.exists, 20, "Assistant worker did not reach prepublication checkpoint")
        turn.refresh_from_db()
        job.refresh_from_db()
        self.assertEqual((job.state, job.attempts, turn.state), ("processing", 1, "processing"))
        self.assertIsNone(turn.answer_box)
        self.assertIsNone(lifecycle.get_turn(**args)["answer"])
        lease, expiry = job.lease, job.lease_until
        self.stop_tree(first)
        self.assertLess(first.returncode, 0)
        turn.refresh_from_db()
        self.assertIsNone(turn.answer_box)

        launch("replacement")
        self.until(lambda: timezone.now() >= expiry, 15, "Actual assistant lease did not expire")
        app.send_task(recover, queue=queue, ignore_result=True)

        def ready():
            turn.refresh_from_db()
            return turn.state == "ready"

        self.until(ready, 20, "Assistant recovery did not publish")
        job.refresh_from_db()
        self.assertEqual((job.state, job.attempts, job.lease), ("ready", 2, None))
        self.assertFalse(job.external_reserved)
        self.assertFalse(ExternalDay.objects.exists())
        self.assertTrue(turn.answer_box and turn.answer_digest)
        self.assertFalse(jobs.publish(org, str(job.pk), lease, {}))
        self.assertIsNone(jobs.claim(org, str(job.pk)))

        answer = lifecycle.get_turn(**args)["answer"]
        self.assertEqual(answer["provider_mode"], "deterministic")
        fact = next(f for f in answer["facts"] if f["value"] == "1000.00" and f["unit"] == "USD")
        self.assertTrue(lifecycle.get_turn_evidence(**args, handle=fact["handle"]))
        self.assertEqual(AuditLog.objects.filter(organization=self.org, action="assistant.turn_ready").count(), 1)
        print("FINORA_ASSISTANT_RECOVERY actual_workers=2 claims=2 publications=1 external_calls=0", flush=True)
