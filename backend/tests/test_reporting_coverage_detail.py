"""Dashboard coverage is a bounded view of the particular saved decision."""

from datetime import UTC, datetime, timedelta
from uuid import uuid4

from django.test import TestCase
from apps.accounts.models import FinancialAccount
from apps.accounts.services import Conflict
from apps.finance import reconciliation as rec
from apps.finance.report_coverage import describe
from tests.test_accounts import FinancialFixture
from tests.test_rec_coverage import save, scope


class ReportingCoverageDetailTests(FinancialFixture, TestCase):
    start = datetime(2024, 4, 1, tzinfo=UTC)
    end = datetime(2024, 5, 1, tzinfo=UTC)

    def setUp(self):
        super().setUp()
        self.info = self.create()
        self.account = FinancialAccount.objects.get(id=self.info["id"])
        self.query = scope(self.info)

    def check(self):
        basis = rec.preview(self.owner, self.org.pk, self.query)
        return rec.create(
            self.owner, self.org.pk, self.query | {"observed_closing": None},
            str(uuid4()), uuid4(), etag='"' + basis["fingerprint"] + '"',
        )

    def test_no_check_does_not_invent_a_gap_count(self):
        with self.assertNumQueries(0):
            body = describe(self.account, self.start, self.end, None)
        self.assertEqual(body["state"], "not_assessed")
        self.assertIsNone(body["gap_count"])
        self.assertIsNone(body["known_at"])
        self.assertEqual(body["gaps"], [])

    def test_complete_counts_bounded_examples_and_recorded_semantics(self):
        for day in (2, 4, 6, 8):
            save(self, scope(self.info, f"2024-04-{day:02d}", f"2024-04-{day + 1:02d}"))
        saved = self.check()
        with self.assertNumQueries(1):
            body = describe(self.account, self.start, self.end, saved)
        self.assertEqual((body["gap_count"], body["declaration_count"], body["state"]), (5, 4, "partial"))
        self.assertEqual(len(body["gaps"]), 3)
        self.assertEqual([set(x) for x in body["gaps"]], [{"period_start", "period_end"}] * 3)
        self.assertEqual(body["gaps"][0]["period_end"], "2024-04-02T00:00:00+00:00")
        self.assertNotIn("source_reference", str(body))
        self.assertIsNone(body["reviewed_at"])
        save(self, self.query)
        self.assertEqual(body, describe(self.account, self.start, self.end, saved))

    def test_saved_decision_is_bound_to_fingerprint_account_and_exact_period(self):
        saved = self.check()
        other = FinancialAccount.objects.get(id=self.create(name="Second account")["id"])
        for account, start, check in (
            (other, self.start, saved),
            (self.account, self.start + timedelta(microseconds=1), saved),
            (self.account, self.start, saved | {"fingerprint": "0" * 64}),
        ):
            with self.subTest(account=account.pk, start=start), self.assertRaises(Conflict):
                describe(account, start, self.end, check)
