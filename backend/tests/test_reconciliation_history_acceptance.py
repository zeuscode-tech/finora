"""Independent end-to-end acceptance for stored reconciliation history."""

from datetime import datetime, timedelta
from decimal import Decimal
from uuid import uuid4
from unittest.mock import patch

from django.test import TestCase

from apps.accounts import services as account_services
from apps.audit.models import AuditLog
from apps.finance import reconciliation
from apps.finance.reconciliation_models import Reconciliation
from apps.accounts.models import AccountBalanceSnapshot, WriteReceipt
from apps.ingestion.models import Transaction
from apps.organizations import services as organizations
from apps.organizations.models import OrganizationMembership
from tests.test_transactions import Base


class ReconciliationHistoryAcceptance(Base, TestCase):
    @property
    def checks(self):
        return self.prefix + "/reconciliations"

    def check_body(self, start, end, **extra):
        return {"account_id": self.a["id"], "period_start": start, "period_end": end} | extra

    def preview(self, body):
        res = self.client.get(
            self.checks + "/preview",
            {field: body[field] for field in ("account_id", "period_start", "period_end")},
        )
        self.assertEqual(res.status_code, 200, res.content)
        return res["ETag"]

    def save(self, body, etag, key):
        return self.client.post(
            self.checks,
            body,
            content_type="application/json",
            HTTP_IF_MATCH=etag,
            HTTP_IDEMPOTENCY_KEY=key,
        )

    def get_check(self, check):
        return self.must(self.client.get(f"{self.checks}/{check['id']}"), 200)

    def change_timezone(self, zone):
        organizations.update_org(self.owner, self.org.id, {"timezone": zone}, uuid4())

    def test_dst_day_is_exact_and_saved_timezone_survives_metadata_change(self):
        self.change_timezone("America/New_York")
        # 2024-03-10 was 23 hours in New York; explicit instants here form
        # a literal oracle independent of the application's timezone helper.
        for instant, value in (
            ("2024-03-10T04:59:59.999999Z", "8"),
            ("2024-03-10T05:00:00Z", "10"),
            ("2024-03-11T03:59:59.999999Z", "-3"),
            ("2024-03-11T04:00:00Z", "20"),
        ):
            self.create_tx(value, effective_at=instant)

        body = self.check_body(
            "2024-03-10", "2024-03-11",
            observed_closing="1015.00",
            boundary_claim="before_exclusive_end",
            reason="Synthetic statement close before next local midnight.",
        )
        saved = self.must(self.save(body, self.preview(body), str(uuid4())))
        historical = self.get_check(saved)
        self.assertEqual(historical["timezone"], "America/New_York")
        self.assertEqual(historical["local_start"], "2024-03-10")
        self.assertEqual(historical["local_end"], "2024-03-11")
        start = datetime.fromisoformat(historical["period_start"])
        end = datetime.fromisoformat(historical["period_end"])
        self.assertEqual(end - start, timedelta(hours=23))
        self.assertEqual(
            [Decimal(historical[n]) for n in ("opening_amount", "inflows", "outflows", "net", "expected_closing", "variance")],
            [Decimal(v) for v in (1008, 10, 3, 7, 1015, 0)],
        )
        snapshot = AccountBalanceSnapshot.objects.get(pk=historical["snapshot_id"])
        self.assertEqual(snapshot.as_of, end - timedelta(microseconds=1))
        self.assertEqual(Transaction.objects.filter(organization=self.org).count(), 4)

        self.change_timezone("Asia/Bishkek")
        same = self.get_check(saved)
        for field in ("timezone", "local_start", "local_end", "period_start", "period_end", "expected_closing", "variance"):
            self.assertEqual(same[field], historical[field])

    def test_immutable_record_survives_account_archive_and_replay_revalidates_actor(self):
        self.client.force_login(self.editor)
        body = self.check_body("2024-03-01T00:00:00Z", "2024-04-01T00:00:00Z", observed_closing=None)
        etag, key = self.preview(body), str(uuid4())
        saved = self.must(self.save(body, etag, key))
        # An expired temporary idempotency receipt must not create a second check.
        WriteReceipt.objects.filter(organization=self.org, actor=self.editor).delete()
        replay = self.save(body, etag, key)
        self.assertIn(replay.status_code, {200, 201}, replay.content)
        self.assertEqual(replay.json()["id"], saved["id"])
        member = OrganizationMembership.objects.get(organization=self.org, user=self.editor)
        organizations.mutate_member(self.owner, self.org.id, member.id, revoke=True, request_id=uuid4())
        denied = self.save(body, etag, key)
        self.assertEqual(denied.status_code, 404, denied.content)

        self.client.force_login(self.owner)
        archive = self.patch(self.a["id"], {"state": "archived"})
        self.assertEqual(archive.status_code, 200, archive.content)
        self.client.force_login(self.viewer)
        historical = self.get_check(saved)
        self.assertEqual(historical["id"], saved["id"])
        self.assertEqual(Decimal(historical["expected_closing"]), Decimal(1000))
        self.assertIsNone(historical["variance"])
        self.assertEqual(historical["state"], "incomplete")
        self.assertFalse(Transaction.objects.filter(organization=self.org).exists())

    def test_audit_failure_leaves_neither_check_nor_observation_nor_receipt(self):
        body = self.check_body(
            "2024-03-01T00:00:00Z", "2024-04-01T00:00:00Z",
            observed_closing="1000.00",
            boundary_claim="before_exclusive_end",
            reason="Synthetic period close with separate source.",
        )
        self.client.force_login(self.editor)
        etag, key = self.preview(body), str(uuid4())
        auditer = account_services.append
        before = (
            Reconciliation.objects.count(),
            AccountBalanceSnapshot.objects.count(),
            WriteReceipt.objects.count(),
            AuditLog.objects.count(),
        )

        def reject_reconciliation_audit(**values):
            if values["subject_type"] == "reconciliation":
                raise RuntimeError("Synthetic audit sink failure")
            return auditer(**values)

        with patch.object(account_services, "append", side_effect=reject_reconciliation_audit):
            with self.assertRaisesRegex(RuntimeError, "Synthetic audit sink failure"):
                reconciliation.create(self.editor, self.org.id, body, key, uuid4(), etag=etag)

        self.assertEqual(
            (
                Reconciliation.objects.count(),
                AccountBalanceSnapshot.objects.count(),
                WriteReceipt.objects.count(),
                AuditLog.objects.count(),
            ),
            before,
        )
        # The failed transaction must not reserve the durable replay identity.
        accepted = self.must(self.save(body, etag, key))
        self.assertIsNotNone(accepted["snapshot_id"])
        self.assertEqual(Reconciliation.objects.count(), before[0] + 1)
