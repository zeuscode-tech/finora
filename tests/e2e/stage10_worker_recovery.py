"""Browser-visible export recovery after killing a disposable Celery worker."""
import csv
import io
import os
import re
import subprocess
import time
from contextlib import contextmanager
from urllib.parse import urlsplit
from uuid import UUID, uuid4

from playwright.sync_api import expect

from foundation_support import BASE
from import_flows import stopped_worker
from relationship_flows import acct, api, record
from reporting_flows import download, queue, route


WORKER = """
import sys, time
from datetime import timedelta
from pathlib import Path
import django
django.setup()
from apps.reporting import tasks
from config.celery import app
queue, target, mode = sys.argv[1:]
app.conf.task_default_queue = queue
if mode == "fault":
    tasks.LEASE = timedelta(seconds=22)
    finish = tasks.finish
    def checkpoint(org_id, job_id, *args, **kwargs):
        if str(job_id) == target and kwargs.get("sha") and kwargs.get("size"):
            # Celery redirects stdout at WARNING, which an ERROR logger discards.
            Path("/tmp/finora-e2e-export-upload-verified").touch()
            time.sleep(90)
        return finish(org_id, job_id, *args, **kwargs)
    tasks.finish = checkpoint
app.worker_main(["worker", "--pool=prefork", "--concurrency=1", "--loglevel=ERROR",
                 "--without-gossip", "--without-mingle", "--without-heartbeat", "-Q", queue,
                 "-n", queue + "-" + mode + "@%h"])
"""
SEND = """
import sys
from config.celery import app
queue, org, job, phase = sys.argv[1:]
if phase == "initial":
    app.send_task("apps.reporting.tasks.execute", args=[org,job], queue=queue, ignore_result=True)
else:
    app.send_task("apps.reporting.tasks.recover", queue=queue, ignore_result=True)
"""
STATUS = """
import json, sys, django
django.setup()
from django.utils import timezone
from apps.reporting.models import ReportExportJob, ReportArtifact
job = ReportExportJob.objects.get(pk=sys.argv[2], organization_id=sys.argv[1])
print(json.dumps({
    "lease_due": bool(job.lease_until and job.lease_until <= timezone.now()),
    "has_publication": bool(job.ready_artifact),
    "attempt": job.attempt,
    "reservations": ReportArtifact.objects.filter(job=job).count(),
}))
"""


def docker(*args, check=True, timeout=30):
    # Keep Compose/service logs and ephemeral identifiers out of evidence.
    return subprocess.run(["docker", *args], stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                          text=True, check=check, timeout=timeout).stdout.strip()


@contextmanager
def worker(name, work_queue, job, phase):
    docker("compose", "run", "--detach", "--no-deps", "--no-TTY", "--name", name, "worker",
           "python", "-c", WORKER, work_queue, job, phase, timeout=60)
    try:
        yield
    finally:
        docker("rm", "--force", name, check=False)


def succeeded(*args, timeout=10):
    return subprocess.run(["docker", *args], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                          check=False, timeout=timeout).returncode == 0


def until(predicate, seconds, label):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if predicate():
            return
        time.sleep(.25)
    raise AssertionError(label)


def export_worker_recovery(page, org):
    """A genuine report-worker recovery journey through browser export/download."""
    if (urlsplit(BASE).hostname != "localhost" or
            (os.getenv("GITHUB_ACTIONS") != "true" and os.getenv("FINORA_STAGE10_EXPORT_BROWSER") != "1")
            or os.getenv("FINORA_TEST_WORKER_PID")):
        raise RuntimeError("This drill requires an explicit disposable loopback Compose stack")
    org = str(UUID(org))
    nonce = uuid4().hex
    work_queue = "finora-e2e-export-" + nonce
    account = acct(page, org, "Recovery synthetic cash account", opening="1000")
    record(page, org, account, "25.35", "Recovery synthetic receipt", "operating_revenue")
    # Filter the report to this independent fixture even if the workspace has other history.
    route(page, org, "cash-flow", {"from":"2024-04-01","to_exclusive":"2024-05-01",
                                   "account_id":[account["id"]]})
    with stopped_worker():
        initial = queue(page, "csv")
        job = str(UUID(initial["id"]))
        export_path = "reports/exports/" + job
        expect(page.get_by_text("Queued. The worker has not started rendering this file.", exact=True)).to_be_visible()
        expect(page.get_by_role("button", name="Download CSV")).to_have_count(0)

        def job_progress():
            return api(page, org, export_path)

        def backend_proof():
            import json
            return json.loads(docker("compose","exec","-T","api","python","-c",STATUS,org,job))

        fault_name = work_queue + "-fault"
        with worker(fault_name, work_queue, job, "fault"):
            docker("compose","exec","-T","api","python","-c",SEND,work_queue,org,job,"initial")
            try:
                until(lambda: succeeded("exec", fault_name, "test", "-f",
                                        "/tmp/finora-e2e-export-upload-verified"),
                      35, "First worker never verified its actual uploaded object")
            except AssertionError:
                # Only fixed categories and scoped counters, never logs or job identifiers.
                state = docker("inspect", "--format={{.State.Status}}", fault_name, check=False)
                safe_state = state if state in {"created", "running", "exited", "dead", "restarting"} else "unknown"
                proof = backend_proof()
                print(f"FINORA_BROWSER_EXPORT_RECOVERY checkpoint=missing worker_state={safe_state} "
                      f"attempt={proof['attempt']} reservations={proof['reservations']} "
                      f"has_publication={int(proof['has_publication'])}", flush=True)
                raise
            expect(page.get_by_text(re.compile(r"^Processing the captured report\. Attempt 1\."))).to_be_visible()
            first = backend_proof()
            assert first == {"lease_due": False, "attempt": 1, "has_publication": False, "reservations": 1}
            docker("kill","--signal=KILL",fault_name)
            assert docker("inspect","--format={{.State.ExitCode}}",fault_name) == "137"
            snapshot = job_progress()
            assert snapshot["status"] == "processing" and not snapshot["download_path"]
            expect(page.get_by_role("button", name="Download CSV")).to_have_count(0)

        with worker(work_queue + "-replacement", work_queue, job, "replacement"):
            until(lambda: backend_proof()["lease_due"], 30, "Durable lease never elapsed")
            docker("compose","exec","-T","api","python","-c",SEND,work_queue,org,job,"recover")
            data, ready = download(page, org, initial, "csv", ready_timeout=40000)
            expect(page.get_by_text(
                "Ready. Download is checked against your current workspace access.", exact=True)).to_be_visible()
            assert (ready["status"], ready["attempt"], ready["id"]) == ("ready", 2, job)
            assert backend_proof() == {"lease_due": False, "attempt": 2, "has_publication": True, "reservations": 2}
            rows = list(csv.reader(io.StringIO(data.decode("utf-8-sig"))))
            assert any("25.35" in row and "USD" in row for row in rows), "Independent receipt absent in recovered CSV"
    print("FINORA_BROWSER_EXPORT_RECOVERY queued=1 process_loss=1 recovered=1 attempts=2", flush=True)
