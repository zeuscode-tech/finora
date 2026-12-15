"""Public commands + real PostgreSQL. Unit transport doubles do not stand in for the separate live E2E job."""

import base64, os, secrets, json
from pathlib import Path
from uuid import uuid4
from unittest.mock import patch
from datetime import timedelta
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import connection, transaction, IntegrityError
from django.test import TransactionTestCase, Client, override_settings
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

    def test_import_and_posting_list_query_counts_do_not_grow_per_row(self):
        from django.test.utils import CaptureQueriesContext
        for i in (1, 2, 3):
            raw = f"Date,Description,Amount,ID\n2024-04-01,Fixture {i},{20*i},Q{i}".encode()
            self.post_rows(self.preview(raw))
        for url in (self.root, self.root.rsplit("/", 1)[0] + "/transactions"):
            counts = []
            for limit in (1, 3):
                with CaptureQueriesContext(connection) as queries:
                    response = self.client.get(url, {"limit": limit})
                    self.assertEqual(response.status_code, 200, response.content)
                    self.assertEqual(len(response.json()["items"]), limit)
                counts.append(len(queries))
            self.assertEqual(counts[0], counts[1], f"{url}: N+1 in a normal scoped page")
            self.assertLessEqual(counts[1], 12, f"{url}: unexpected read budget")

    def obligation_rollback_setup(self):
        from tests.settlement_dependency_fixture import command, opened
        owned = self.post_rows(self.preview(
            b"Date,Description,Amount,ID\n2024-04-01,First,200,A\n2024-04-02,Second,-80,B"))
        other = self.post_rows(self.preview(
            b"Date,Description,Amount,ID\n2024-04-01,First,200,A\n2024-04-03,Other,30,C"))
        prefix = self.root.rsplit("/", 1)[0]
        t = T.objects.get(source__import_record__batch=owned, amount=200)
        url = f'{prefix}/transactions/{t.id}'
        before = self.client.get(url).json()
        payment = command(self, url + "/classifications", {
            "expected_revision": before["current_revision"], "reason": "Reviewed synthetic receipt",
            "allocations": [{"component_no": 1,"amount":"200","kind":"operating_revenue"}],
        }, rev=before["revision"])["transaction"]
        self.assertEqual(payment["source"]["import_lineage"]["batch_id"], str(owned.pk))
        self.assertEqual(self.balance()["amount"], ORACLE["F"]["before"])
        body = {"reason":"Reviewed duplicate upload correction", "confirm":True, "password":"Synthetic fixture pass 05!"}
        return owned, other, prefix, payment, opened(self, prefix), body

    def batch_detail(self, batch):
        res = self.client.get(f"{self.root}/{batch.pk}")
        self.assertEqual(res.status_code,200,res.content)
        self.assertEqual(res["ETag"], '"%s"' % res.json()["revision"])
        return res.json()

    def test_settlement_blocks_entire_owned_rollback_before_and_after_queue_then_release(self):
        from tests.settlement_dependency_fixture import link, release
        owned, other, prefix, t, item, body = self.obligation_rollback_setup()
        other_revision = self.batch_detail(other)["revision"]
        self.call(owned,"rollback",body,rev=self.batch_detail(owned)["revision"])
        before = self.batch_detail(owned)["revision"]
        joined = link(self, prefix, item, t, amount="200")
        self.assertEqual(self.batch_detail(other)["revision"], other_revision)  # other only skipped this payment
        ids = [{"transaction_id":t["id"],"obligation_id":item["id"],"settlement_id":joined["settlement"]["id"]}]
        self.assertEqual(self.batch_detail(owned)["revision"], before+1)
        job = self.worker(owned)
        self.assertEqual((job.phase,job.error,owned.status),("failed","settlement_dependency","completed"))
        self.assertEqual(self.balance()["amount"], ORACLE["F"]["before"])
        self.assertEqual(T.objects.filter(reverses__isnull=False).count(),0)
        detail = self.batch_detail(owned)
        self.assertEqual(detail["rollback_blockers"],ids)
        jobs = J.objects.filter(batch=owned,verb="rollback").count()
        self.call(owned,"rollback",body,412,rev=before)
        block = self.call(owned,"rollback",body,409,rev=detail["revision"]).json()
        self.assertEqual((block["code"],block["blocking_links"]),("settlement_dependency",ids))
        self.assertEqual(J.objects.filter(batch=owned,verb="rollback").count(),jobs)
        release(self, prefix, joined, t)
        self.assertEqual(self.batch_detail(other)["revision"],other_revision)
        current = self.batch_detail(owned)
        self.assertEqual(current["rollback_blockers"],[])
        self.assertEqual(current["revision"],detail["revision"]+1)
        self.call(owned,"rollback",body,412,rev=detail["revision"])
        self.call(owned,"rollback",body,rev=current["revision"])
        self.assertEqual(self.worker(owned).phase,"done")
        self.assertEqual(self.balance()["amount"],ORACLE["F"]["after"])
        self.assertEqual(sorted(T.objects.filter(reverses__isnull=False).values_list("amount",flat=True)),[-200,80])
        self.assertEqual(T.objects.get(source__import_record__batch=other,amount=30).status,"posted")
        self.assertEqual(str(Outcome.objects.get(record__batch=other,result="skipped").movement_id),t["id"])

    def test_review_epoch_cannot_be_reused_after_attach_then_release_while_queued(self):
        from tests.settlement_dependency_fixture import link, release
        owned, other, prefix, t, item, body = self.obligation_rollback_setup()
        self.call(owned, "rollback", body, rev=self.batch_detail(owned)["revision"])
        joined = link(self,prefix,item,t,amount="120")
        # The other batch skips this payment, but owns +30; it can roll back only +30.
        self.call(other,"rollback",body,rev=self.batch_detail(other)["revision"])
        self.assertEqual(self.worker(other).phase,"done")
        self.assertEqual(self.balance()["amount"],"1120.00")
        release(self,prefix,joined,t)
        job = self.worker(owned)
        self.assertEqual((job.phase,job.error),("failed","stale_rollback_review"))
        self.assertEqual(T.objects.filter(reverses__isnull=False).count(),1)
        self.assertEqual(self.balance()["amount"],"1120.00")
        self.call(owned,"rollback",body,rev=self.batch_detail(owned)["revision"])
        self.assertEqual(self.worker(owned).phase,"done")
        self.assertEqual(self.balance()["amount"],"1000.00")

    def test_large_dependency_pages_are_bounded_without_sampling_money_or_rollback(self):
        from tests.settlement_dependency_fixture import command, link, opened, release
        owned, other, prefix, t, first, body = self.obligation_rollback_setup()
        tx_url = f'{prefix}/transactions/{t["id"]}'
        batch_url = f'{self.root}/{owned.pk}'
        # Component numbers are identifiers (up to 32767), not positional indexes 1..100.
        t = command(self,tx_url + "/classifications",{
            "expected_revision":t["current_revision"], "reason":"Reviewed component identity",
            "allocations":[{"component_no":127,"amount":"200","kind":"operating_revenue"}],
        },rev=t["revision"])["transaction"]
        refund_source = T.objects.get(source__import_record__batch=owned, amount=-80)
        refund_url = f'{prefix}/transactions/{refund_source.pk}'
        refund = self.client.get(refund_url).json()
        command(self,refund_url + "/classifications",{
            "expected_revision":refund["current_revision"], "reason":"Reviewed refund candidate",
            "allocations":[{"component_no":1,"amount":"-80","kind":"refund_revenue"}],
        },rev=refund["revision"])
        # The owner queues while clear. Then 53 independent one-dollar commitments
        # use 53 dollars of the *same* 200-dollar source; no additional posting.
        self.call(owned, "rollback", body, rev=self.batch_detail(owned)["revision"])
        all_links = [link(self, prefix, first if i == 0 else opened(self, prefix, face="1"), t, amount="1", component=127) for i in range(53)]
        expected = {x["settlement"]["id"] for x in all_links}
        self.assertEqual(self.balance()["amount"], "1150.00")
        detail = self.client.get(tx_url).json()
        def check_pages(first_rows, second_rows):
            self.assertEqual((len(first_rows), len(second_rows)), (50,3))
            a = {x["settlement_id"] for x in first_rows}
            b = {x["settlement_id"] for x in second_rows}
            self.assertFalse(a & b)
            self.assertEqual(a | b, expected)
        meta = detail["obligation_links_meta"]
        self.assertEqual((meta["total"], meta["has_more"]), (53,True))
        tx_cursor = {"obligation_links_cursor":meta["next_cursor"]}
        second = self.client.get(tx_url, tx_cursor).json()
        self.assertEqual(second["obligation_links_meta"], {"total":53,"has_more":False})
        check_pages(detail["obligation_links"], second["obligation_links"])
        for row in (detail, second):
            component = row["settlement_components"][0]
            self.assertEqual((component["allocated_native"], component["available_native"]), ("53.00","147.00"))
            self.assertTrue(row["obligation_protected"])
            self.assertEqual(row["refundable_components"], [])
        # A conflict for a *specific* refund component continues on the existing posting route.
        refund_conflict = command(self,prefix + "/refunds",{
            "original_transaction_id":t["id"],"refund_transaction_id":str(refund_source.pk),
            "original_revision":t["current_revision"],"original_component_no":127,
            "amount_original_currency":"80","kind":"customer",
        },status=409)
        self.assertTrue(refund_conflict["blocking_links_next"].startswith(tx_url + "?obligation_links_cursor="))
        tail = self.client.get(refund_conflict["blocking_links_next"])
        self.assertEqual(tail.status_code,200,tail.content)
        check_pages(refund_conflict["blocking_links"],tail.json()["obligation_links"])
        rev = self.batch_detail(owned)["revision"]
        error = self.call(owned, "rollback", body, 409, rev=rev).json()
        self.assertEqual((error["blocking_links_meta"]["total"], error["blocking_links_meta"]["has_more"]), (53,True))
        # Works even before the worker has recorded an error; URL stays in this workspace.
        self.assertTrue(error["blocking_links_next"].startswith(batch_url + "?rollback_blockers_cursor="))
        more = self.client.get(error["blocking_links_next"]).json()
        check_pages(error["blocking_links"], more["rollback_blockers"])
        self.assertEqual(more["rollback_blockers_meta"], {"total":53,"has_more":False})
        self.assertEqual(self.worker(owned).error, "settlement_dependency")
        self.assertEqual(T.objects.filter(reverses__isnull=False).count(),0)
        live = self.batch_detail(owned)
        self.assertEqual((len(live["rollback_blockers"]),live["rollback_blockers_meta"]["total"]), (50,53))
        batch_cursor = {"rollback_blockers_cursor":live["rollback_blockers_meta"]["next_cursor"]}
        check_pages(live["rollback_blockers"], self.client.get(batch_url, batch_cursor).json()["rollback_blockers"])
        listed = next(item for item in self.client.get(self.root).json()["items"] if item["id"] == str(owned.pk))
        self.assertEqual((len(listed["rollback_blockers"]),listed["rollback_blockers_meta"]["total"]),(50,53))
        release(self, prefix, all_links[0], t)
        self.assertEqual(self.client.get(tx_url, tx_cursor).status_code,412)
        self.assertEqual(self.client.get(batch_url,batch_cursor).status_code,412)
        refreshed = self.client.get(tx_url).json()
        self.assertEqual(refreshed["obligation_links_meta"]["total"],52)
        self.assertEqual(refreshed["settlement_components"][0]["available_native"],"148.00")
        self.assertEqual(self.balance()["amount"],"1150.00")

    @override_settings(BILLING_ENFORCEMENT_ENABLED=True)
    def test_billing_quota_rejects_whole_import_but_preserves_historical_read_and_rollback(self):
        from apps.billing.models import Plan, Subscription, UsageEvent, UsageWindow

        first = self.preview(b"Date,Description,Amount,ID\n2024-04-01,Initial,200,A")
        org = first.organization
        plan = Plan.objects.create(code="import_quota_fixture", version=1, limits={"postings": 2, "accounts": 3, "seats": 2})
        sub = Subscription.objects.create(organization=org, plan=plan, status="trial", source_mode="local_test",
                                          trial_started_at=timezone.now(), trial_ends_at=timezone.now()+timedelta(days=14))
        prior = self.post_rows(first)
        denied = self.preview(b"Date,Description,Amount,ID\n2024-04-02,Second,-80,B\n2024-04-03,Third,30,C")
        self.assertEqual(denied.summary["ready"], 2)
        self.call(denied, "confirm", self.approval(denied))
        failed = self.worker(denied)
        self.assertEqual((failed.phase, failed.error), ("failed", "quota_exceeded"))
        self.assertEqual(T.objects.filter(organization=org).count(), 1)
        self.assertEqual(UsageEvent.objects.filter(organization=org).count(), 1)
        self.assertEqual(UsageWindow.objects.get(organization=org).consumed, 1)

        Subscription.objects.filter(pk=sub.pk).update(trial_ends_at=timezone.now())
        self.assertEqual(self.client.get(self.base + "/" + self.account["id"]).status_code, 200)
        self.call(prior, "rollback", {"confirm": True, "reason": "Synthetic corrective rollback",
                                         "password": "Synthetic fixture pass 05!"})
        self.assertEqual(self.worker(prior).phase, "done")
        self.assertEqual(T.objects.filter(organization=org, reverses__isnull=False).count(), 1)
        self.assertEqual(UsageWindow.objects.get(organization=org).consumed, 1)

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
