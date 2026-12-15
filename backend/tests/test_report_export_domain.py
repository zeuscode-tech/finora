"""Temporary report copies over real PostgreSQL, real authorization and the financial engine.

Only broker wakeup and S3 *transport* are replaced in deterministic failure/race
cases. Envelopes, bytes, fingerprints, permissions and transactions are real.
Compose separately exercises authenticated private MinIO, workers and expiry.
"""

import base64
import csv
import hashlib
import io
import json
import os
from datetime import timedelta
from unittest.mock import patch
from uuid import uuid4

from apps.audit.models import AuditLog
from apps.organizations.models import OrganizationMembership
from apps.organizations.services import mutate_member
from apps.reporting import objects, render, services, tasks
from apps.reporting.models import (
    ReportArtifact,
    ReportEvidence,
    ReportExportJob,
    ReportSnapshot,
)
from django.core.cache import cache
from django.db import DatabaseError, transaction
from django.test import TransactionTestCase
from django.utils import timezone

from tests.test_financial_engine import Reading


class PrivateTransport:
    def __init__(self):
        self.data = {}

    def put_object(self, *, Bucket, Key, Body, ContentType):
        self.data[Key] = bytes(Body)

    def get_object(self, *, Bucket, Key):
        b = self.data[Key]
        return {"ContentLength": len(b), "Body": io.BytesIO(b)}

    def delete_object(self, *, Bucket, Key):
        self.data.pop(Key, None)


class ReportCopies(Reading, TransactionTestCase):
    def setUp(self):
        super().setUp()
        cache.clear()
        self.env = patch.dict(
            os.environ,
            {
                "FINORA_STATEMENT_KEY": base64.b64encode(os.urandom(32)).decode(),
                "FINORA_STATEMENT_DEV_BOOTSTRAP": "0",
            },
        )
        self.env.start()
        self.addCleanup(self.env.stop)
        self.broker = patch.object(tasks, "dispatch")
        self.wake = self.broker.start()
        self.addCleanup(self.broker.stop)
        self.store = PrivateTransport()
        self.s3 = patch("apps.ingestion.storage.client", return_value=self.store)
        self.s3.start()
        self.addCleanup(self.s3.stop)
        self.root = self.prefix + "/reports/"
        self.query = {
            "from": "2024-04-01",
            "to_exclusive": "2024-05-01",
            "display": "native",
            "bucket": "month",
        }

    def req(self, path, body, status, key=None):
        opts = {"HTTP_IDEMPOTENCY_KEY": str(key)} if key is not None else {}
        res = self.client.post(self.root + path, body, content_type="application/json", **opts)
        self.assertEqual(res.status_code, status, res.content[:1200])
        return res.json()

    def reviewed(self, typ="cash-flow", q=None):
        query = self.query if q is None else q
        r = self.client.get(self.root + typ, query)
        self.assertEqual(r.status_code, 200, r.content[:1200])
        v = r.json()
        return dict(
            type=typ,
            query=v["query"],
            report_token=v["report_token"],
            expected_data_revision=v["scope"]["data_revision"],
            expected_fingerprint=v["fingerprint"],
        )

    def snapshot(self, typ="cash-flow"):
        return self.req("snapshots", self.reviewed(typ), 201)

    @staticmethod
    def job_input(s, fmt="csv", ack=True):
        return {
            "type": s["type"],
            "format": fmt,
            "snapshot_id": s["id"],
            "expected_data_revision": s["data_revision"],
            "expected_fingerprint": s["fingerprint"],
            "acknowledge_incomplete": ack,
        }

    def run_ready(self, s, fmt="csv"):
        j = self.req("exports", self.job_input(s, fmt), 202, uuid4())
        self.assertEqual(j["status"], "queued")
        tasks.execute(str(self.org.pk), j["id"])
        details = self.client.get(self.root + "exports/" + j["id"]).json()
        self.assertEqual(details["status"], "ready", details)
        return details

    def test_capture_sealed_index_and_stable_keyset_after_financial_edit(self):
        self.movement("25.35", "operating_revenue")
        self.movement("-4.14", "operating_expense")
        s = self.snapshot()
        pk = s["id"]
        r = self.root + "snapshots/" + pk
        blob = ReportSnapshot.objects.get(pk=pk)
        self.assertTrue(bytes(blob.projection_ciphertext).startswith(b"F55\x01"))
        self.assertNotIn(b"Operating account", bytes(blob.projection_ciphertext))
        self.assertEqual(s["projection"]["native"]["USD"]["net"], "21.21")
        page = self.client.get(r + "/evidence", {"limit": 1}).json()
        ids = [page["items"][0]["position"]]
        self.assertIsNotNone(page["next_cursor"])
        self.movement("3.00", "operating_revenue")
        for _ in range(s["evidence_count"]):
            if not page["next_cursor"]:
                break
            page = self.client.get(r + "/evidence", {"limit": 1, "cursor": page["next_cursor"]}).json()
            ids.extend(row["position"] for row in page["items"])
        self.assertEqual(ids, list(range(1, s["evidence_count"] + 1)))
        self.assertTrue(self.client.get(r).json()["current_revision_changed"])
        self.assertEqual(self.client.get(r).json()["projection"]["native"]["USD"]["net"], "21.21")
        got = self.client.get(
            r + "/evidence",
            {
                "metric": "revenue",
                "category_id": "uncategorized",
                "nature": "operating",
                "period": "current",
            },
        ).json()
        self.assertEqual(got["total"], 1, got)
        self.assertEqual(got["items"][0]["native_amount"], "25.35")
        self.assertEqual(
            self.client.get(r + "/evidence", {"metric": "expense", "nature": "financing"}).json()[
                "total"
            ],
            0,
        )
        for m, changes in ((ReportSnapshot, {"evidence_count": 0}), (ReportEvidence, {"position": 900})):
            with self.assertRaises(DatabaseError), transaction.atomic():
                (
                    m.objects.filter(pk=pk) if m == ReportSnapshot else m.objects.filter(snapshot_id=pk)
                ).update(**changes)

    def test_stale_review_and_ack_failure_leave_no_partial_snapshot_or_job(self):
        req = self.reviewed()
        self.movement("1", "operating_revenue")
        self.req("snapshots", req, 412)
        req = self.reviewed()
        self.req("exports", {**req, "format": "csv", "acknowledge_incomplete": False}, 409, uuid4())
        self.assertFalse(ReportSnapshot.objects.exists())
        self.assertFalse(ReportEvidence.objects.exists())
        self.assertFalse(ReportExportJob.objects.exists())
        self.assertFalse(self.wake.called)
        self.req("snapshots", {**req, "type": "operating-result"}, 400)

    def test_idempotent_explicit_export_reuses_original_capture_after_new_facts(self):
        req = self.reviewed()
        key = uuid4()
        req |= {"format": "csv", "acknowledge_incomplete": True}
        first = self.req("exports", req, 202, key)
        self.movement("3.00", "operating_revenue")
        second = self.req("exports", req, 202, key)
        self.assertEqual(first["id"], second["id"])
        self.assertEqual(first["snapshot_id"], second["snapshot_id"])
        self.req("exports", {**req, "format": "pdf"}, 409, key)
        self.assertEqual(ReportSnapshot.objects.count(), 1)
        self.assertEqual(self.wake.call_count, 1)
        self.assertEqual(
            self.client.get(self.root + "exports/" + first["id"] + "/download").status_code, 409
        )

    def test_csv_is_authenticated_exact_reproducible_and_audited(self):
        self.movement("-7.55", "operating_expense")
        s = self.snapshot()
        j = self.run_ready(s)
        result = self.client.get(j["download_path"])
        self.assertEqual(result.status_code, 200)
        content = b"".join(result.streaming_content)
        self.assertIn("no-store", result["Cache-Control"])
        self.assertIn("private", result["Cache-Control"])
        self.assertEqual(result["X-Content-Type-Options"], "nosniff")
        self.assertTrue(result["Content-Disposition"].endswith('.csv"'))
        self.assertEqual(hashlib.sha256(content).hexdigest(), j["sha256"])
        self.assertEqual(len(content), j["size_bytes"])
        rows = list(csv.DictReader(io.StringIO(content.decode())))
        self.assertEqual(next(r["value"] for r in rows if r["path"] == "native.USD.net"), "-7.55")
        self.assertTrue(
            any(
                json.loads(r["details_json"]).get("native_amount") == "-7.55"
                for r in rows
                if r["section"] == "evidence"
            )
        )
        self.assertNotIn(next(iter(self.store.data)), json.dumps(j))
        self.assertNotIn(b"report_token", content)
        obj = next(iter(self.store.data.values()))
        self.assertTrue(obj.startswith(b"F55\x01"))
        self.assertNotIn(b"-7.55", obj)
        job = ReportExportJob.objects.get(pk=j["id"])
        self.assertEqual(render.render(job.snapshot, "csv", job.render_time), content)
        self.assertTrue(
            AuditLog.objects.filter(action="report.export_downloaded", subject_id=job.pk).exists()
        )
        tasks.execute(str(self.org.pk), j["id"])
        self.assertEqual(ReportArtifact.objects.count(), 1)

    def test_pdf_is_actual_complete_document_scope_and_status_not_raw_input(self):
        self.movement("26.59", "operating_revenue")
        s = self.snapshot("operating-result")
        j = self.run_ready(s, "pdf")
        res = self.client.get(j["download_path"])
        self.assertEqual(res.status_code, 200)
        pdf = b"".join(res.streaming_content)
        self.assertEqual(res["Content-Type"], "application/pdf")
        self.assertTrue(pdf.startswith(b"%PDF-"))
        self.assertTrue(pdf.rstrip().endswith(b"%%EOF"))
        self.assertIn(b"FontFile2", pdf)
        self.assertIn(b"Bitstream", pdf)
        import shutil
        from subprocess import run

        self.assertIsNotNone(
            shutil.which("pdftotext"), "Install poppler-utils for PDF acceptance tests."
        )
        text = run(
            ["pdftotext", "-layout", "-", "-"], input=pdf, capture_output=True, timeout=8, check=True
        ).stdout.decode()
        for required in (
            "26.59",
            "Cash-basis operating result",
            "Known subtotals only",
            "Metric / scope",
            "Captured value",
            "Page 2",
            "Native USD",
            "Base flow USD",
        ):
            self.assertIn(required, text)
        self.assertGreaterEqual(text.count("Metric / scope"), 2)
        self.assertIn("Immutable reviewed snapshot", text)

    def test_actor_scope_and_revocation_before_worker_and_at_download(self):
        self.client.force_login(self.viewer)
        s = self.snapshot()
        j = self.run_ready(s)
        later = self.req("exports", self.job_input(s, "pdf"), 202, uuid4())
        self.client.force_login(self.owner)
        for suffix in (
            "snapshots/" + s["id"],
            "snapshots/" + s["id"] + "/evidence",
            "exports/" + j["id"],
            "exports/" + j["id"] + "/download",
        ):
            self.assertEqual(self.client.get(self.root + suffix).status_code, 404)
        self.assertEqual(self.client.get(self.root + "exports").json()["items"], [])
        self.client.force_login(self.viewer)
        m = OrganizationMembership.objects.get(user=self.viewer, organization=self.org)
        fetch = objects.get

        def revoked_at_fetch(*args):
            data = fetch(*args)
            mutate_member(self.owner, self.org.pk, m.pk, revoke=True, request_id=uuid4())
            return data

        with patch.object(objects, "get", side_effect=revoked_at_fetch):
            self.assertEqual(self.client.get(j["download_path"]).status_code, 404)
        tasks.execute(str(self.org.pk), later["id"])
        self.assertEqual(ReportExportJob.objects.get(pk=later["id"]).error_code, "access_revoked")
        self.assertFalse(AuditLog.objects.filter(action="report.export_downloaded").exists())
        # Simulate reactivation of the SAME membership; creating a new snapshot is fine.
        m.refresh_from_db()
        m.state = "active"
        m.revoked_at = None
        m.save()
        self.assertEqual(self.client.get(j["download_path"]).status_code, 404)
        self.assertEqual(self.client.get(self.root + "exports").json()["items"], [])
        self.assertEqual(self.snapshot()["projection"]["report_type"], "cash-flow")

    def test_lease_recovery_stale_attempt_cannot_attach_or_publish(self):
        j = self.req("exports", self.job_input(self.snapshot()), 202, uuid4())
        # Claim crash with a shorter lease on a disposable test, not an HTTP option.
        with patch.object(tasks, "LEASE", timedelta(milliseconds=30)):
            old = tasks.claim(self.org.pk, j["id"])
        self.assertIsNotNone(old)
        import time

        time.sleep(0.05)
        next_claim = tasks.claim(self.org.pk, j["id"])
        self.assertIsNotNone(next_claim)
        self.assertNotEqual(next_claim[1].lease, old[1].lease)
        self.assertFalse(tasks.finish(self.org.pk, j["id"], old[1], size=10, sha="0" * 64))
        self.assertIsNone(tasks.claim(self.org.pk, j["id"]))
        current = ReportExportJob.objects.get(pk=j["id"])
        self.assertEqual(current.status, "processing")
        self.assertEqual(current.attempt, 2)
        self.assertEqual(old[0].render_time, next_claim[0].render_time)
        self.assertFalse(tasks.finish(self.org.pk, j["id"], next_claim[1], reason="integrity_error"))
        self.assertFalse(ReportExportJob.objects.filter(pk=j["id"], status="ready").exists())

    def test_storage_failure_bounded_and_safe_retry_preserves_financial_facts(self):
        s = self.snapshot()
        j = self.req("exports", self.job_input(s), 202, uuid4())
        with (
            patch.object(tasks, "RETRIES", {1: 0, 2: 0}),
            patch.object(objects, "put", side_effect=OSError("transport unavailable")),
        ):
            for _ in range(6):
                tasks.execute(str(self.org.pk), j["id"])
        rec = self.client.get(self.root + "exports/" + j["id"]).json()
        self.assertEqual(
            (rec["status"], rec["attempt"], rec["error_code"]), ("failed", 3, "storage_unavailable")
        )
        self.assertNotIn("transport unavailable", json.dumps(rec))
        self.assertIsNone(rec["download_path"])
        self.assertEqual(ReportArtifact.objects.count(), 3)
        retry = self.run_ready(s)
        self.assertNotEqual(j["id"], retry["id"])
        self.assertEqual(
            s["data_revision"],
            self.client.get(self.root + "cash-flow", self.query).json()["scope"]["data_revision"],
        )

    def test_corrupted_object_fails_closed_without_download_audit(self):
        j = self.run_ready(self.snapshot())
        key, blob = next(iter(self.store.data.items()))
        self.store.data[key] = blob[:-1] + bytes([blob[-1] ^ 1])
        res = self.client.get(j["download_path"])
        self.assertEqual(res.status_code, 503)
        self.assertNotIn(key.encode(), res.content)
        self.assertNotIn(b"F55", res.content)
        self.assertFalse(AuditLog.objects.filter(action="report.export_downloaded").exists())

    def test_expiry_purges_payload_not_receipt_and_sweeps_late_put(self):
        from unittest.mock import Mock

        clock = Mock(wraps=timezone)
        clock.now.return_value = timezone.now() - timedelta(hours=24) + timedelta(seconds=4)
        # Dedicated historical fixture, not a mutable application clock or DB bypass.
        with patch("apps.finance.reporting.timezone", clock), patch.object(services, "timezone", clock):
            s = self.snapshot()
        key = uuid4()
        body = self.job_input(s)
        j = self.req("exports", body, 202, key)
        old = tasks.claim(self.org.pk, j["id"])
        import time
        from datetime import datetime

        time.sleep(
            max(0, (datetime.fromisoformat(j["expires_at"]) - timezone.now()).total_seconds()) + 0.03
        )
        loc = objects.key(self.org.pk, j["id"], old[1].pk)
        objects.put(loc, b"synthetic late artifact")
        orig = self.store.data[loc]
        self.assertEqual(self.client.get(self.root + "exports/" + j["id"]).json()["status"], "expired")
        for path in (
            "snapshots/" + s["id"],
            "snapshots/" + s["id"] + "/evidence",
            "exports/" + j["id"] + "/download",
        ):
            self.assertEqual(self.client.get(self.root + path).status_code, 410)
        tasks.purge()
        self.assertFalse(ReportEvidence.objects.filter(snapshot_id=s["id"]).exists())
        self.assertFalse(self.store.data)
        saved = ReportSnapshot.objects.get(pk=s["id"])
        self.assertIsNone(saved.projection_ciphertext)
        self.assertEqual(saved.fingerprint, s["fingerprint"])
        self.assertIsNotNone(saved.purged_at)
        replay = self.req("exports", body, 202, key)
        self.assertEqual((replay["status"], replay["id"]), ("expired", j["id"]))
        self.store.data[loc] = orig
        unknown = objects.key(uuid4(), uuid4(), uuid4())
        self.store.data[unknown] = b"unknown"
        with patch.object(objects, "listing", return_value=([loc, unknown], None)):
            tasks.sweep_retired()
        self.assertEqual(list(self.store.data), [unknown])

    def test_audit_failure_rolls_back_rows_and_does_not_wake_worker(self):
        self.movement("2.30", "operating_revenue")
        reviewed = self.reviewed()
        payload = {**reviewed, "format": "csv", "acknowledge_incomplete": True}
        real = services.log

        def flaky(org, user, request_id, action, row, **kw):
            if action == "report.export_requested":
                raise DatabaseError("Synthetic unavailable audit")
            return real(org, user, request_id, action, row, **kw)

        with patch.object(services, "log", side_effect=flaky), self.assertRaises(DatabaseError):
            services.enqueue(self.owner, self.org.pk, payload, uuid4(), uuid4())
        self.assertFalse(AuditLog.objects.filter(action__startswith="report.").exists())
        self.assertFalse(ReportExportJob.objects.exists())
        self.assertFalse(ReportSnapshot.objects.exists())
        self.assertFalse(ReportEvidence.objects.exists())
        self.assertFalse(self.wake.called)
        self.assertEqual(self.req("exports", payload, 202, uuid4())["status"], "queued")

    def test_coherent_capture_refuses_concurrent_posting_and_audit_only_download(self):
        from concurrent.futures import ThreadPoolExecutor

        from apps.accounts.services import Stale
        from apps.finance import reporting
        from apps.reporting.views import deliver
        from django.db import close_old_connections, connection

        self.movement("3.51", "operating_revenue")
        old = self.snapshot()
        j = self.run_ready(old)
        original_count = ReportSnapshot.objects.count()
        for mutation in ("audit", "posting"):
            request = self.reviewed()
            project = reporting.project_in_scope

            def rival():
                close_old_connections()
                try:
                    if mutation == "posting":
                        self.movement("2.19", "operating_revenue")
                    else:
                        response = deliver(self.owner, self.org.pk, j["id"], uuid4())
                        try:
                            self.assertEqual(
                                hashlib.sha256(b"".join(response.streaming_content)).hexdigest(),
                                j["sha256"],
                            )
                        finally:
                            response.close()
                finally:
                    connection.close()

            def while_scanning(*args, **kw):
                projection = project(*args, **kw)
                with ThreadPoolExecutor(max_workers=1) as pool:
                    pool.submit(rival).result(timeout=8)
                return projection

            with (
                self.subTest(mutation=mutation),
                patch.object(reporting, "project_in_scope", side_effect=while_scanning),
                self.assertRaises(Stale),
            ):
                services.capture(self.owner, self.org.pk, request, uuid4())
            self.assertEqual(ReportSnapshot.objects.count(), original_count)
        self.assertEqual(self.snapshot()["projection"]["native"]["USD"]["net"], "5.70")
        links = list(
            AuditLog.objects.filter(organization=self.org)
            .order_by("occurred_at", "id")
            .values_list("prev_hash", "event_hash")
        )
        self.assertEqual([row[0] for row in links], ["", *[row[1] for row in links[:-1]]])

    def test_revocation_after_storage_verification_blocks_ready_publication(self):
        self.client.force_login(self.viewer)
        s = self.snapshot()
        j = self.req("exports", self.job_input(s), 202, uuid4())
        m = OrganizationMembership.objects.get(organization=self.org, user=self.viewer)
        get = objects.get

        def revoke_after_verify(*args):
            result = get(*args)
            mutate_member(self.owner, self.org.pk, m.pk, revoke=True, request_id=uuid4())
            return result

        with patch.object(objects, "get", side_effect=revoke_after_verify):
            tasks.execute(str(self.org.pk), j["id"])
        row = ReportExportJob.objects.get(pk=j["id"])
        self.assertEqual(
            (row.status, row.error_code, row.ready_artifact), ("failed", "access_revoked", None)
        )
        self.assertFalse(
            AuditLog.objects.filter(action="report.export_ready", subject_id=row.pk).exists()
        )
        self.assertEqual(self.client.get(self.root + "exports/" + j["id"]).status_code, 404)

    def test_report_output_limits_and_direct_source_constraints(self):
        from apps.ingestion.models import Transaction

        t1 = self.movement("1.01", "operating_revenue")
        t2 = self.movement("0.05", "operating_revenue")
        with (
            self.assertRaisesMessage(DatabaseError, "Report source is not this posting"),
            transaction.atomic(),
        ):
            ReportEvidence.objects.create(
                organization=self.org,
                snapshot_id=uuid4(),
                position=1,
                transaction_id=t1["id"],
                source_id=Transaction.objects.get(pk=t2["id"]).source_id,
                selectors=[],
                component_selectors=[],
                ciphertext=b"0" * 97,
            )
        saved = self.snapshot()
        copy = ReportSnapshot.objects.get(pk=saved["id"])
        copy.pk = uuid4()
        copy.organization = self.org2
        with self.assertRaisesMessage(DatabaseError, "Invalid report scope"), transaction.atomic():
            copy.save(force_insert=True)
        with patch.object(render, "CSV_ROWS", 2):
            j = self.req("exports", self.job_input(saved), 202, uuid4())
            tasks.execute(str(self.org.pk), j["id"])
        out = self.client.get(self.root + "exports/" + j["id"]).json()
        self.assertEqual(
            (out["status"], out["error_code"], out["download_path"]), ("failed", "output_limit", None)
        )
        self.assertFalse(self.store.data)

    def test_obligation_lifecycle_kind_and_metric_are_on_the_same_source_row(self):
        ob = self.commitment("60")
        s = self.snapshot("obligations")
        ep = self.root + "snapshots/" + s["id"] + "/evidence"
        all_events = self.client.get(ep, {"type": "obligation_event", "obligation_id": ob["id"]}).json()
        self.assertEqual(all_events["total"], 1, all_events)
        frozen = all_events["items"][0]
        kind = frozen["kind"]
        selected = self.client.get(ep, {"kind": kind, "metric": "obligation_history"}).json()
        self.assertEqual(selected["total"], 1, selected)
        self.assertEqual(selected["items"][0]["id"], frozen["id"])
        self.assertEqual(self.client.get(ep, {"kind": kind, "metric": "revenue"}).json()["total"], 0)
