"""Public commands + real PostgreSQL. Unit transport doubles do not stand in for the separate live E2E job."""

import base64, os, secrets, json
from pathlib import Path
from uuid import uuid4
from unittest.mock import patch
from datetime import timedelta
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import connection, transaction, IntegrityError
from django.test import TransactionTestCase, Client
from django.utils import timezone
from jsonschema import Draft202012Validator, RefResolver
from apps.ingestion.models import (
    ImportBatch as B,
    ImportJob as J,
    ImportOutcome as Outcome,
    ImportRecord as R,
    ImportRaw as Raw,
    Transaction as T,
    TransactionSource as S,
)
from apps.ingestion import tasks, retention
from apps.finance.models import TransactionClassification
from apps.fx.models import ExchangeRateSnapshot
from apps.accounts.models import WriteReceipt
from apps.organizations.models import OrganizationMembership
from tests.test_accounts import FinancialFixture
from tests.test_contract import SPEC

files = Path(__file__).resolve().parents[2] / "tests/fixtures"
CANON = (files / "stage-05-5-bank.csv").read_bytes()
ORACLE = json.loads((files / "stage-05-5-import-oracle.json").read_text())
M = dict(
    columns={"date": 0, "description": 1, "amount": 2, "external_id": 3},
    timezone="UTC",
    assume_currency=True,
    scheme="synthetic-bank",
)


class StatementFlows(FinancialFixture, TransactionTestCase):
    def setUp(self):
        super().setUp()
        self.account = self.create()
        self.root = self.base.rsplit("/", 1)[0] + "/imports"
        self.data = {}
        for p in (
            patch.dict(
                os.environ,
                {
                    "FINORA_STATEMENT_KEY": base64.b64encode(
                        secrets.token_bytes(32)
                    ).decode()
                },
            ),
            patch(
                "apps.ingestion.services.storage.put",
                side_effect=lambda k, v: self.data.update({k: v}),
            ),
            patch(
                "apps.ingestion.services.storage.get",
                side_effect=lambda k: self.data[k],
            ),
            patch(
                "apps.ingestion.services.storage.delete",
                side_effect=lambda k: self.data.pop(k, None),
            ),
            patch("apps.ingestion.tasks.dispatch"),
        ):
            p.start()
            self.addCleanup(p.stop)
        self.owner.set_password("Synthetic fixture pass 05!")
        self.owner.save(update_fields=["password"])
        self.client.force_login(self.owner)

    def upload(self, raw=CANON, aid=None, must=True):
        res = self.client.post(
            self.root,
            {
                "account_id": aid or self.account["id"],
                "file": SimpleUploadedFile(
                    "synthetic.csv", raw, content_type="text/csv"
                ),
            },
            HTTP_IDEMPOTENCY_KEY=str(uuid4()),
        )
        if not must:
            return res
        self.assertEqual(res.status_code, 202, res.content)
        return B.objects.get(pk=res.json()["id"])

    def worker(self, b):
        j = J.objects.filter(batch=b).order_by("-created_at").first()
        tasks.execute(str(b.organization_id), str(j.pk))
        b.refresh_from_db()
        j.refresh_from_db()
        return j

    def call(self, b, verb, body, code=202, rev=None):
        res = self.client.post(
            self.root + "/" + str(b.pk) + "/" + verb,
            body,
            content_type="application/json",
            HTTP_IF_MATCH='"%s"' % (b.revision if rev is None else rev),
            HTTP_IDEMPOTENCY_KEY=str(uuid4()),
        )
        self.assertEqual(res.status_code, code, res.content)
        b.refresh_from_db()
        return res

    def preview(self, raw=CANON, cfg=M, account=None):
        b = self.upload(raw, account)
        self.assertEqual(self.worker(b).phase, "done")
        self.call(b, "preview", {"inline_mapping": cfg})
        self.assertEqual(self.worker(b).phase, "done")
        self.assertEqual(b.status, "previewed")
        return b

    def approval(self, b):
        return {
            "digest": b.previews.get(version=b.preview_revision).digest,
            "expected_rows": b.summary["ready"],
            "accept_errors": True,
        }

    def post_rows(self, b):
        self.call(b, "confirm", self.approval(b))
        self.assertEqual(self.worker(b).phase, "done")
        return b

    def balance(self):
        return self.client.get(self.base + "/" + self.account["id"]).json()[
            "ledger_balance"
        ]

    def test_a_poll_cannot_mix_an_old_batch_status_with_a_new_job_outcome(self):
        from apps.ingestion import services

        finished = self.post_rows(self.preview())
        self.call(
            finished,
            "rollback",
            {
                "confirm": True,
                "reason": "Synthetic statement was entered twice.",
                "password": "Synthetic fixture pass 05!",
            },
        )
        prior = B.objects.get(pk=finished.pk)
        self.assertEqual(prior.status, "completed_with_errors")
        self.assertEqual(self.worker(finished).phase, "done")
        response = services.serial(prior)
        self.assertEqual(
            (response["status"], response["job"]["action"], response["job"]["phase"]),
            ("rolled_back", "rollback", "done"),
        )

    def test_canonical_contract_pipeline(self):
        b = self.preview()
        self.assertEqual(T.objects.count(), 0)
        for k in ("ready", "duplicate", "blocked"):
            self.assertEqual(b.summary[k], ORACLE["A"][k])
        self.call(b, "confirm", self.approval(b) | {"accept_errors": False}, 409)
        self.post_rows(b)
        self.assertEqual(b.status, "completed_with_errors")
        self.assertEqual(
            (b.summary["posted"], b.summary["skipped"], b.summary["errors"]), (7, 1, 1)
        )
        self.assertEqual(
            (
                T.objects.count(),
                S.objects.count(),
                ExchangeRateSnapshot.objects.count(),
                TransactionClassification.objects.count(),
            ),
            (7, 7, 7, 7),
        )
        ledger = self.balance()
        self.assertEqual(
            (
                ledger["amount"],
                ledger["inflows"],
                ledger["outflows"],
                ledger["coverage"],
            ),
            ("1255.00", "510.00", "-255.00", "not_assessed"),
        )
        self.assertEqual(Raw.objects.filter(ciphertext__isnull=False).count(), 9)
        for url, path in (
            (self.root, "/organizations/{orgId}/imports"),
            (self.root + "/" + str(b.pk), "/organizations/{orgId}/imports/{id}"),
            (
                self.root + "/" + str(b.pk) + "/preview?limit=1",
                "/organizations/{orgId}/imports/{id}/preview",
            ),
        ):
            res = self.client.get(url)
            self.assertEqual(res.status_code, 200, res.content)
            schema = SPEC["paths"][path]["get"]["responses"]["200"]["content"][
                "application/json"
            ]["schema"]
            Draft202012Validator(
                schema, resolver=RefResolver.from_schema(SPEC)
            ).validate(res.json())
        self.assertEqual(
            self.client.post(
                self.root.rsplit("/", 1)[0]
                + "/transactions/"
                + str(T.objects.first().pk)
                + "/void",
                {"reason": "Not allowed"},
                content_type="application/json",
                HTTP_IF_MATCH='"1"',
                HTTP_IDEMPOTENCY_KEY=str(uuid4()),
            ).status_code,
            409,
        )

    def test_replay_after_receipt_expiry_and_overlap(self):
        b = self.post_rows(self.preview())
        WriteReceipt.objects.update(expires_at=timezone.now() - timedelta(hours=1))
        self.assertEqual(self.upload().pk, b.pk)
        self.worker(b)
        second = self.preview(
            b"Date,Description,Amount,ID\n2024-04-02,Synthetic payment D,-100,D\n2024-04-01,Synthetic sale A,201,A"
        )
        self.assertEqual(
            (
                second.summary["ready"],
                second.summary["duplicate"],
                second.summary["blocked"],
            ),
            (0, 1, 1),
        )
        self.post_rows(second)
        self.assertEqual(self.balance()["amount"], "1255.00")

    def test_distinct_and_ambiguous(self):
        header = b"Date,Description,Amount,ID\n"
        b = self.post_rows(
            self.preview(header + b"2024-04-01,Equal,25,A\n2024-04-01,Equal,25,B")
        )
        self.assertEqual(self.balance()["amount"], "1050.00")
        n = self.preview(header + b"2024-04-01,Equal,25,\n2024-04-01,Equal,25,")
        self.assertEqual(n.summary["possible"], 2)
        self.call(n, "confirm", self.approval(n), 409)
        self.call(
            n,
            "preview",
            {
                "mapping_id": str(
                    n.previews.get(version=n.preview_revision).mapping_id
                ),
                "decisions": {
                    str(i): {
                        "action": "distinct",
                        "reason": "Verified separate occurrences",
                    }
                    for i in (2, 3)
                },
            },
        )
        self.assertEqual(self.worker(n).phase, "done")
        self.post_rows(n)
        self.assertEqual(self.balance()["amount"], "1100.00")

    def test_rollback_only_owned(self):
        b = self.post_rows(
            self.preview(
                b"Date,Description,Amount,ID\n2024-04-01,First,200,A\n2024-04-02,Second,-80,B"
            )
        )
        other = self.post_rows(
            self.preview(
                b"Date,Description,Amount,ID\n2024-04-01,First,200,A\n2024-04-03,Other,30,C"
            )
        )
        self.assertEqual(self.balance()["amount"], ORACLE["F"]["before"])
        body = {
            "reason": "Duplicate record set confirmed",
            "confirm": True,
            "password": "Synthetic fixture pass 05!",
        }
        self.client.force_login(self.editor)
        self.call(b, "rollback", body, 403)
        self.client.force_login(self.owner)
        self.call(b, "rollback", body)
        self.assertEqual(self.worker(b).phase, "done")
        self.assertEqual(b.summary["ledger_after"], ORACLE["F"]["after"])
        self.call(b, "rollback", body)
        self.assertEqual(T.objects.filter(reverses__isnull=False).count(), 2)

    def test_stale_revoke_and_org_scope(self):
        b = self.preview()
        self.call(b, "confirm", self.approval(b), 412, rev=b.revision - 1)
        self.call(b, "confirm", self.approval(b))
        OrganizationMembership.objects.filter(
            organization=self.org, user=self.owner
        ).update(state="revoked")
        j = self.worker(b)
        self.assertEqual((j.error, T.objects.count()), ("authorization_lost", 0))
        self.assertEqual(self.client.get(self.root + "/" + str(b.pk)).status_code, 404)
        self.client.force_login(self.other)
        self.assertEqual(
            self.client.get(self.root + "/" + str(b.pk) + "/preview").status_code, 404
        )
        self.client.force_login(self.viewer)
        self.assertEqual(self.upload(must=False).status_code, 403)

    def test_immutable_and_scoped_direct_writes(self):
        b = self.post_rows(self.preview())
        r = R.objects.filter(decision="ready").first()
        with self.assertRaises(IntegrityError), transaction.atomic():
            R.objects.filter(pk=r.pk).update(row_hash="a" * 64)
        with self.assertRaises(IntegrityError), transaction.atomic():
            Raw.objects.filter(record=r).update(organization=self.org2)
        with self.assertRaises(IntegrityError), transaction.atomic():
            Outcome.objects.filter(record=r).delete()
        with self.assertRaises(IntegrityError), transaction.atomic():
            Raw.objects.filter(record=r).update(
                ciphertext=None, purged_at=timezone.now()
            )

    def test_stale_between_confirmation_and_execution(self):
        b = self.preview()
        self.call(b, "confirm", self.approval(b))
        self.create(name="Parallel account")
        self.assertEqual(self.worker(b).error, "stale_preview")
        self.assertFalse(T.objects.exists())
        self.assertEqual(b.confirmed_digest, "")

    def test_atomic_failure_and_recovery(self):
        b = self.preview()
        self.call(b, "confirm", self.approval(b))
        with patch(
            "apps.finance.services.post_records",
            side_effect=RuntimeError("synthetic kill before commit"),
        ):
            self.assertEqual(self.worker(b).phase, "queued")
        self.assertFalse(T.objects.exists())
        self.assertFalse(Outcome.objects.exists())
        self.assertEqual(self.worker(b).phase, "done")
        self.worker(b)
        self.assertEqual(T.objects.count(), 7)

    def test_retention_dry_run(self):
        b = self.upload()
        self.assertEqual(retention.sweep()["originals"], 0)
        self.assertTrue(retention.sweep()["dry_run"])
        self.assertIn(b.object_key, self.data)

    def test_auth_and_upload_limits(self):
        denied = Client(enforce_csrf_checks=True)
        denied.force_login(self.owner)
        self.assertEqual(denied.post(self.root, {}).status_code, 403)
        self.assertEqual(self.upload(b"PK\x03\x04abc", must=False).status_code, 415)
        self.assertFalse(T.objects.exists())

    def test_concurrent_overlaps_serialized(self):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Barrier
        from django.db import close_old_connections

        a = self.preview(b"Date,Description,Amount,ID\n2024-04-02,Same,50,S1")
        b = self.preview(b"Date,Description,Amount,ID\n2024-04-02,Same,50,S1\n")
        for batch in (a, b):
            self.call(batch, "confirm", self.approval(batch))
        barrier = Barrier(2)

        def run(pk):
            close_old_connections()
            try:
                j = J.objects.get(batch_id=pk, verb="post")
                barrier.wait(timeout=15)
                tasks.execute(str(j.organization_id), str(j.pk))
            finally:
                close_old_connections()

        with ThreadPoolExecutor(2) as pool:
            list(pool.map(run, (a.pk, b.pk)))
        a.refresh_from_db()
        b.refresh_from_db()
        self.assertEqual({a.status, b.status}, {"completed", "failed"})
        self.assertEqual(self.balance()["amount"], "1050.00")
        self.assertEqual(S.objects.filter(source_type="statement").count(), 1)
        stale = a if a.status == "failed" else b
        self.call(stale, "preview", {"inline_mapping": M})
        self.assertEqual(self.worker(stale).phase, "done")
        self.assertEqual((stale.summary["ready"], stale.summary["duplicate"]), (0, 1))

    def test_revoke_while_worker_waits_for_org_lock(self):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Event
        from django.db import close_old_connections
        from apps.organizations.services import locked_org

        b = self.preview()
        self.call(b, "confirm", self.approval(b))
        j = J.objects.get(batch=b, verb="post")
        begun = Event()

        def run():
            close_old_connections()
            try:
                begun.set()
                tasks.execute(str(b.organization_id), str(j.pk))
            finally:
                close_old_connections()

        with ThreadPoolExecutor(1) as pool:
            with transaction.atomic():
                locked_org(self.org.id)
                future = pool.submit(run)
                self.assertTrue(begun.wait(5))
                OrganizationMembership.objects.filter(
                    organization=self.org, user=self.owner
                ).update(state="revoked")
            future.result(timeout=20)
        j.refresh_from_db()
        self.assertEqual(j.error, "authorization_lost")
        self.assertEqual(T.objects.count(), 0)

    def test_expiry_purges_ciphertext_not_financial_facts(self):
        b = self.post_rows(self.preview())
        before = tuple(S.objects.order_by("id").values_list("fingerprint", flat=True))
        future = timezone.now() + timedelta(days=91)
        with patch("django.utils.timezone.now", return_value=future):
            preview = retention.sweep(dry=True)
            self.assertEqual((preview["originals"], preview["raw_rows"]), (1, 9))
            self.assertIn(b.object_key, self.data)
            done = retention.sweep(dry=False)
            self.assertEqual((done["originals"], done["raw_rows"]), (1, 9))
        b.refresh_from_db()
        self.assertIsNotNone(b.purged_at)
        self.assertNotIn(b.object_key, self.data)
        self.assertEqual(Raw.objects.filter(ciphertext=None).count(), 9)
        self.assertEqual(
            tuple(S.objects.order_by("id").values_list("fingerprint", flat=True)),
            before,
        )
        self.assertEqual(self.balance()["amount"], "1255.00")

    def test_envelope_and_quarantine_boundaries(self):
        from apps.ingestion import storage

        msg = b"Synthetic, not a real statement"
        enc = storage.seal(msg, "a")
        self.assertNotIn(msg, enc)
        self.assertNotEqual(enc, storage.seal(msg, "a"))
        self.assertEqual(storage.unseal(enc, "a"), msg)
        from cryptography.exceptions import InvalidTag

        with self.assertRaises(InvalidTag):
            storage.unseal(enc, "different")
        with patch("apps.ingestion.storage.put", side_effect=OSError("fixture outage")):
            self.assertEqual(self.upload(must=False).status_code, 503)
            self.assertFalse(B.objects.exists())

    def test_quarantine_expired_cannot_confirm(self):
        b = self.preview()
        with patch("apps.ingestion.services.timezone", wraps=timezone) as clock:
            clock.now.return_value = timezone.now() + timedelta(hours=25)
            self.call(b, "confirm", self.approval(b), 409)
        self.assertFalse(T.objects.exists())

    def test_archive_between_approval_and_work(self):
        b = self.preview()
        self.call(b, "confirm", self.approval(b))
        self.patch(
            self.account["id"], {"state": "archived"}, rev=self.account["revision"]
        )
        self.assertEqual(self.worker(b).error, "guard_conflict")
        self.assertFalse(T.objects.exists())

    def test_failed_after_max_retries_requires_independent_recovery(self):
        b = self.preview()
        self.call(b, "confirm", self.approval(b))
        with patch(
            "apps.finance.services.post_records",
            side_effect=RuntimeError("fixture failure"),
        ):
            for i in range(3):
                self.worker(b)
        self.assertEqual(
            (b.status, b.error, T.objects.count()),
            ("failed", "infrastructure_failure", 0),
        )
        self.call(b, "retry", {"confirm": True})
        self.assertEqual(self.worker(b).phase, "done")
        self.assertEqual(self.balance()["amount"], "1255.00")

    def test_empty_and_foreign_mapping(self):
        b = self.preview()
        other = self.org2.id
        self.client.force_login(self.other)
        self.assertEqual(self.client.get(self.root + "/").status_code, 404)
        target = self.base.replace(str(self.org.id), str(other))
        response = self.client.post(
            target,
            self.payload,
            content_type="application/json",
            HTTP_IDEMPOTENCY_KEY=str(uuid4()),
        )
        self.assertEqual(response.status_code, 201)
        self.root = self.root.replace(str(self.org.id), str(other))
        otherbatch = self.upload(aid=response.json()["id"])
        self.worker(otherbatch)
        self.call(
            otherbatch,
            "preview",
            {"mapping_id": str(b.previews.get(version=1).mapping_id)},
            404,
        )

    def test_scoped_provenance_and_unsupported_currency(self):
        b = self.preview(
            b"Date,Description,Amount,Currency\n2024-04-01,Sample,12,EUR",
            M
            | {
                "columns": {"date": 0, "description": 1, "amount": 2, "currency": 3},
                "scheme": "",
            },
        )
        self.assertEqual(b.summary["blocked"], 1)
        self.post_rows(b)
        self.assertEqual(T.objects.count(), 0)
        from apps.ingestion.models import ImportMapping as Mapping

        mapping = b.previews.get(version=1).mapping
        with self.assertRaises(IntegrityError), transaction.atomic():
            Mapping.objects.filter(pk=mapping.pk).update(config={"bad": True})

    def test_two_different_accounts_can_upload_identical_bytes(self):
        a = self.preview()
        other = self.create(name="Second account")
        b = self.preview(account=other["id"])
        self.assertNotEqual(a.pk, b.pk)
        self.assertEqual(a.sha256, b.sha256)
