"""Release composition test: real HTTP, PostgreSQL, export projection and encryption.

The unit of isolation is a disposable tenant. Only private object transport and
broker wakeup are replaced here; the release browser lane must run both services.
"""
import csv
from decimal import Decimal
from hashlib import sha256
import io
import json
import subprocess
from unittest.mock import patch

from django.test import TransactionTestCase

from apps.reporting import tasks
from tests import test_report_export_domain
from tests.test_reporting_numerical_oracles import ReportInputs


class Stage10FinancialAcceptance(ReportInputs, TransactionTestCase):
    def export(self, snap, kind):
        from uuid import uuid4

        endpoint = self.prefix + "/reports/exports"
        queued = self.must(self.client.post(
            endpoint, test_report_export_domain.ReportCopies.job_input(snap, kind),
            content_type="application/json", HTTP_IDEMPOTENCY_KEY=str(uuid4()),
        ), 202)
        self.assertEqual(queued["status"], "queued")
        tasks.execute(str(self.org.pk), queued["id"])
        ready = self.must(self.client.get(endpoint + "/" + queued["id"]), 200)
        self.assertEqual(ready["status"], "ready")
        return ready

    def download(self, job):
        response = self.client.get(job["download_path"])
        self.assertEqual(response.status_code, 200)
        self.assertIn("no-store", response["Cache-Control"])
        data = b"".join(response.streaming_content)
        self.assertEqual(sha256(data).hexdigest(), job["sha256"])
        self.assertEqual(len(data), job["size_bytes"])
        return data

    def test_canonical_cash_then_correction_does_not_rewrite_actual_downloads(self):
        store = test_report_export_domain.PrivateTransport()
        self.enterContext(patch("apps.ingestion.storage.client", return_value=store))
        self.enterContext(patch.object(tasks, "dispatch"))

        drawer, loan, _ = self.canonical()
        self.attest(self.a)
        self.attest(drawer)
        self.confirm(self.pin(self.a, "1255.00"))
        self.confirm(self.pin(drawer, "100.00"))

        report = self.read("operating-result")
        self.assertEqual(report["status"], "complete")
        self.assertEqual(Decimal(report["native"]["USD"]["closing"]), Decimal("1355"))
        self.assertEqual(Decimal(self.loan_info(loan)["principal_outstanding"]), Decimal("250"))
        self.assertEqual(report["base_flow"]["operating_known"]["margin_percent"], "58.33")
        snapshot = self.capture(report)
        page_rows = self.evidence(snapshot)
        csv_job = self.export(snapshot, "csv")
        pdf_job = self.export(snapshot, "pdf")
        csv_before = self.download(csv_job)
        pdf_before = self.download(pdf_job)

        rows = list(csv.DictReader(io.StringIO(csv_before.decode("utf-8-sig"))))
        fields = {r["path"]: r["value"] for r in rows if r["section"] == "projection"}
        # Literal expected values, not differences from a second report.
        for path, amount in {
            "native.USD.opening": "1000",
            "native.USD.inflows": "610",
            "native.USD.outflows": "255",
            "native.USD.closing": "1355",
            "base_flow.external_known.inflows": "510",
            "base_flow.external_known.outflows": "155",
            "base_flow.operating_known.revenue": "180",
            "base_flow.operating_known.expense": "75",
            "base_flow.operating_known.surplus": "105",
        }.items():
            self.assertEqual(Decimal(fields[path]), Decimal(amount), path)
        pdf_text = subprocess.run(
            ["pdftotext", "-layout", "-", "-"], input=pdf_before,
            capture_output=True, timeout=20, check=True,
        ).stdout.decode()
        self.assertRegex(pdf_text, r"Native USD\s*•\s*closing\s+1,?355\.00")
        self.assertRegex(pdf_text, r"Base flow USD\s*•[^\n]*surplus\s+105\.00")
        self.assertEqual(len(store.data), 2)
        self.assertTrue(all(data.startswith(b"F55\x01") for data in store.data.values()))

        self.movement("-1", "operating_expense", day="03")
        latest = self.read("operating-result")
        self.assertEqual(Decimal(latest["native"]["USD"]["closing"]), Decimal("1354"))
        self.assertNotEqual(latest["fingerprint"], snapshot["fingerprint"])
        self.assertEqual(self.evidence(snapshot), page_rows)
        self.assertEqual(self.download(csv_job), csv_before)
        self.assertEqual(self.download(pdf_job), pdf_before)
        self.assertEqual(
            [json.loads(row["details_json"]) for row in rows if row["section"] == "evidence"],
            [{key: value for key, value in row.items() if key != "position"} for row in page_rows],
        )

    def test_mixed_currency_corrections_preserve_authorized_export_lineage(self):
        from apps.fx import services as fx
        from tests import test_fx

        self.enterContext(patch("apps.ingestion.storage.client",
                                return_value=test_report_export_domain.PrivateTransport()))
        self.enterContext(patch.object(tasks, "dispatch"))
        self.enterContext(self.settings(FX_FIXTURE_MODE=True))

        eur = self.create(name="Euro release account", currency="EUR", opening_balance="0")
        fx.ingest(test_fx.quote())
        domestic = self.movement("30", "operating_revenue")
        quoted = self.movement("100", "operating_revenue", eur)
        unresolved = self.movement("20", "operating_revenue", eur, day="02")
        scope = [self.a["id"], eur["id"]]
        states = [
            ("140", 1, {domestic["id"]: "30", quoted["id"]: "110", unresolved["id"]: None}),
            ("164", 0, {domestic["id"]: "30", quoted["id"]: "110", unresolved["id"]: "24"}),
            ("166", 0, {domestic["id"]: "30", quoted["id"]: "112", unresolved["id"]: "24"}),
        ]
        snapshots = []
        for i, (net, missing, amounts) in enumerate(states):
            if i == 1:
                self.must(self.changefx(unresolved, "1.20"))
            elif i == 2:
                self.must(self.changefx(quoted, "1.12"))
            live = self.read(ids=scope)
            self.assertNotIn("closing", live["base_flow"])
            self.assertEqual(Decimal(live["native"]["EUR"]["closing"]), Decimal("120"))
            self.assertEqual(Decimal(live["native"]["USD"]["closing"]), Decimal("1030"))
            self.assertEqual(Decimal(live["base_flow"]["net"]), Decimal(net))
            self.assertEqual(live["base_flow"]["missing_count"], missing)
            snap = self.capture(live)
            job = self.export(snap, "csv")
            data = self.download(job)
            rows = list(csv.DictReader(io.StringIO(data.decode("utf-8-sig"))))
            fields = {r["path"]: r["value"] for r in rows if r["section"] == "projection"}
            self.assertEqual(Decimal(fields["base_flow.net"]), Decimal(net))
            self.assertNotIn("base_flow.closing", fields)
            evidence = [json.loads(r["details_json"]) for r in rows if r["section"] == "evidence"]
            postings = {r["transaction_id"]: r for r in evidence if r["type"] == "posting"}
            self.assertEqual(set(postings), set(amounts))
            for tx_id, expected in amounts.items():
                actual = postings[tx_id]["base_amount"]
                if expected is None:
                    self.assertIsNone(actual)
                    self.assertEqual(postings[tx_id]["valuation"]["kind"], "missing")
                else:
                    self.assertEqual(Decimal(actual), Decimal(expected))
            lineage = {tx_id: row["source_id"] for tx_id, row in postings.items()}
            self.assertTrue(all(lineage.values()))
            if snapshots:
                self.assertEqual(lineage, snapshots[0][3])
            snapshots.append((snap, job, data, lineage))

        self.assertEqual(len({s[0]["fingerprint"] for s in snapshots}), 3)
        for snap, job, data, _ in snapshots:
            self.assertEqual(self.download(job), data)
            self.assertEqual(self.frozen(snap)["fingerprint"], snap["fingerprint"])
