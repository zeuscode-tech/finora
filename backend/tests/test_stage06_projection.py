"""Reporting contract on real synthetic PostgreSQL facts. No live sources."""

from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from threading import Event
from uuid import uuid4

from django.db import close_old_connections, connection
from django.test import SimpleTestCase, TestCase, TransactionTestCase, override_settings
from rest_framework.exceptions import NotFound, ValidationError

from apps.organizations import services as org_services
from apps.organizations.models import OrganizationMembership
from apps.finance import reporting
from apps.finance.report_commitments import band
from apps.finance.report_period import Window, normalize

from tests.test_financial_engine import ImportedReading, Reading

APRIL = {"from": "2024-04-01", "to_exclusive": "2024-05-01"}


class CalendarWindow(SimpleTestCase):
    def test_exact_midnights_in_both_dst_changes(self):
        for start, end, hours in (
            ("2024-03-10", "2024-03-11", 23),
            ("2024-11-03", "2024-11-04", 25),
        ):
            view = Window.current(
                {"from": start, "to_exclusive": end},
                datetime(2025, 1, 1, tzinfo=UTC),
                "America/New_York",
            )
            self.assertEqual((view.end - view.start).total_seconds(), hours * 3600)
            self.assertFalse(view.partial)
            self.assertEqual(list(view.partition("day", "America/New_York")), [view])

    def test_partial_current_day_and_review_anchor(self):
        now = datetime(2025, 3, 5, 18, 3, 22, 1298, tzinfo=UTC)
        w = Window.current({}, now, "America/New_York")
        self.assertEqual(
            w.wire(),
            {
                "from": "2025-03-01",
                "to_exclusive": "2025-03-06",
                "start": "2025-03-01T05:00:00+00:00",
                "end_exclusive": "2025-03-05T18:03:22.001298+00:00",
            },
        )
        self.assertTrue(w.partial)
        previous = w.previous("America/New_York")
        self.assertEqual(previous.end.isoformat(), "2025-02-28T18:03:22.001298+00:00")
        self.assertEqual(previous.start.isoformat(), "2025-02-24T05:00:00+00:00")

    def test_no_future_no_silent_truncation_or_historical_fallback(self):
        now = datetime(2025, 2, 12, tzinfo=UTC)
        with self.assertRaises(ValidationError):
            Window.current({"from": "2023-01-01", "to_exclusive": "2025-01-01"}, now, "UTC")
        with self.assertRaises(ValidationError):
            Window.current({"from": "2025-02-12", "to_exclusive": "2025-02-14"}, now, "UTC")
        with self.assertRaises(ValidationError):
            normalize("cash-flow", {"known_at": "2024-01-01T00:00:00Z"})
        with self.assertRaises(ValidationError):
            normalize("obligations", {"account_id": ["8fa8c11c-f22d-4c03-9d95-ea4f64895c75"]})

    def test_aging_day_edges(self):
        day = date(2024, 4, 30)
        self.assertEqual(
            [band(day, day - timedelta(days=n)) for n in (-1, 0, 1, 30, 31, 60, 61, 90, 91)],
            [
                "not_yet_due",
                "due_today",
                "days_1_30",
                "days_1_30",
                "days_31_60",
                "days_31_60",
                "days_61_90",
                "days_61_90",
                "days_91_plus",
            ],
        )
        self.assertEqual(band(day, None), "unscheduled")


@override_settings(FX_FIXTURE_MODE=True)
class CaptureEconomics(Reading, TestCase):
    def r(self, kind="cash-flow", query=None, **opts):
        return reporting.project(
            self.owner, self.org.pk, kind, APRIL if query is None else query, **opts
        )

    def test_complete_canonical_refunds_and_transfers(self):
        bank, cash = self.a, self.create(name="Drawer", type="cash", opening_balance="0")
        sale = self.movement("200", "operating_revenue")
        supplier = self.movement("-80", "operating_expense")
        loan = self.loan()
        self.movement("300", "loan_principal", loan_id=loan["id"])
        send = self.movement("-100", "transfer")
        receive = self.movement("100", "transfer", cash)
        self.link(send, receive)
        repay = self.create_tx("-55")
        self.classify(
            repay,
            [
                self.component(1, "-50", "loan_principal", loan_id=loan["id"]),
                self.component(2, "-5", "operating_expense"),
            ],
        )
        cr = self.movement("-20", "refund_revenue")
        sr = self.movement("10", "refund_expense")
        self.register("refunds", self.refund_body(sale, cr))
        self.register("refunds", self.refund_body(supplier, sr, "supplier"))
        self.attest(bank)
        self.attest(cash)
        self.confirm(self.pin(bank, "1255"))
        self.confirm(self.pin(cash, "100"))
        events = []
        snap = self.r("dashboard", emit=events.append)
        self.assertEqual(snap["status"], "complete")
        self.assertEqual(snap["evidence_count"], len(events))
        self.assertEqual(len([x for x in events if x["type"] == "posting"]), 8)
        for metric, expected in (("external_inflows", "510.00"), ("external_outflows", "-155.00")):
            self.assertEqual(
                sum(
                    Decimal(part["native_amount"])
                    for row in events
                    for part in row.get("components", [])
                    if metric in part["metric_ids"]
                ),
                Decimal(expected),
            )
        self.assertEqual(len([x for x in events if x["type"] == "reconciliation_check"]), 2)
        n = snap["native"]["USD"]
        self.assertEqual(
            [n[x] for x in ("opening", "inflows", "outflows", "net", "closing")],
            ["1000.00", "610.00", "255.00", "355.00", "1355.00"],
        )
        self.assertEqual(
            n["operating_known"],
            {
                "revenue": "180.00",
                "expense": "75.00",
                "surplus": "105.00",
                "margin_percent": "58.33",
                "complete": True,
            },
        )
        self.assertEqual(
            n["external_known"], {"inflows": "510.00", "outflows": "155.00", "net": "355.00"}
        )
        self.assertEqual(
            sum(Decimal(c["signed_amount"]) for c in snap["categories"] if c["group"] == "native"),
            Decimal("105"),
        )
        self.assertEqual(
            sum(Decimal(b["native"]["USD"]["net"]) for b in snap["buckets"]), Decimal("355")
        )
        after = self.r("cash-flow", APRIL | {"account_id": [bank["id"]]})
        self.assertEqual(after["native"]["USD"]["internal_net"], "0.00")
        self.assertEqual(after["native"]["USD"]["external_known"]["net"], "255.00")

    def test_incomplete_coverage_and_missing_fx_are_not_zero(self):
        eur = self.create(currency="EUR", opening_balance="0")
        self.movement("20", "operating_revenue", eur)
        report = self.r(query=APRIL | {"account_id": [eur["id"]], "comparison": "previous"})
        self.assertEqual(report["native"]["EUR"]["closing"], "20.00")
        self.assertIsNone(report["base_flow"]["net"])
        self.assertEqual(report["base_flow"]["missing_count"], 1)
        self.assertIn("FX_MISSING", report["issues"])
        self.assertTrue(
            all(not x["base_flow"]["operating_known"]["complete"] for x in report["buckets"])
        )
        self.assertEqual(report["categories"][0]["missing_count"], 1)
        self.assertIsNone(report["categories"][0]["signed_amount"])
        self.assertIsNone(report["comparison"]["delta"]["net"]["percent"])
        self.assertEqual(
            report["comparison"]["delta"]["surplus"]["reason"], "INCOMPLETE_COMPARISON"
        )

    def test_category_snapshot_uses_reviewed_name_and_component_identity(self):
        category = self.register(
            "categories", {"kind": "operating_revenue", "name": "Reviewed category"}
        )
        self.movement("37.60", "operating_revenue", category_id=category["id"])
        old_rows = []
        before = self.r("operating-result", emit=old_rows.append)
        native = [c for c in before["categories"] if c["group"] == "native"]
        self.assertEqual(len(native), 1)
        self.assertEqual(
            [native[0][x] for x in ("category_id", "name", "revision", "signed_amount")],
            [category["id"], "Reviewed category", 1, "37.60"],
        )
        part = next(x for x in old_rows if x["type"] == "posting")["components"][0]
        self.assertEqual(
            (part["category_revision"], part["category_name"], part["category_id"]),
            (1, "Reviewed category", category["id"]),
        )
        self.assertIn("revenue", part["metric_ids"])
        # Economic scope and evidence identifiers are stable across equivalent current reads.
        another = self.r("operating-result")
        self.assertEqual(another["fingerprint"], before["fingerprint"])
        self.assertNotEqual(another["scope"]["known_at"], before["scope"]["known_at"])

        changed = self.client.patch(
            self.prefix + "/categories/" + category["id"],
            {"name": "Revised label", "archived": False},
            content_type="application/json",
            HTTP_IF_MATCH='"1"',
        )
        self.assertEqual(changed.status_code, 200, changed.content)
        fresh = self.r("operating-result")
        self.assertNotEqual(fresh["fingerprint"], before["fingerprint"])
        self.assertEqual(
            [c["name"] for c in fresh["categories"] if c["group"] == "native"], ["Revised label"]
        )
        self.assertEqual(part["category_name"], "Reviewed category")

    def test_empty_or_preopening_and_reviewed_zero_are_distinct(self):
        later = self.create(opening_on="2024-05-01", opening_balance="99")
        not_yet = self.r(query=APRIL | {"account_id": [later["id"]]})
        self.assertEqual(not_yet["issues"], ["NO_APPLICABLE_ACCOUNT"])
        self.assertEqual(not_yet["native"], {})
        self.assertIsNone(not_yet["base_flow"])
        self.assertTrue(all(row["base_flow"] is None for row in not_yet["buckets"]))
        zero = self.r(query=APRIL | {"account_id": [self.a["id"]]})
        self.assertNotEqual(zero["status"], "complete")
        self.assertEqual(zero["base_flow"]["known_count"], 0)
        self.assertIsNone(zero["base_flow"]["operating_known"]["margin_percent"])
        self.attest(self.a)
        self.confirm(self.pin(self.a, "1000"))
        reviewed = self.r(query=APRIL | {"account_id": [self.a["id"]]})
        self.assertEqual(reviewed["status"], "complete")
        self.assertEqual(
            (reviewed["base_flow"]["net"], reviewed["native"]["USD"]["closing"]),
            ("0.00", "1000.00"),
        )
        self.assertTrue(
            all(
                b["coverage_basis"] == "parent_period_only" and b["status"] == "complete"
                for b in reviewed["buckets"]
            )
        )

    def test_over_fifty_accounts_does_not_silently_select_fifty(self):
        for i in range(50):
            self.create(name=f"Option {i:02d}", opening_balance="0")
        ambiguous = self.r()
        self.assertEqual(ambiguous["issues"], ["ACCOUNT_SELECTION_REQUIRED"])
        self.assertEqual(
            (ambiguous["scope"]["account_scope"], ambiguous["scope"]["account_ids"]),
            ("selection_required", []),
        )
        self.assertIsNone(ambiguous["base_flow"])
        self.assertEqual(len(ambiguous["scope"]["account_options"]), 50)
        self.assertTrue(ambiguous["scope"]["account_options_truncated"])
        exact = self.r(query=APRIL | {"account_id": [self.a["id"]]})
        self.assertEqual(exact["scope"]["account_ids"], [self.a["id"]])
        self.assertEqual(exact["scope"]["account_options"][0]["id"], self.a["id"])
        self.assertEqual(exact["native"]["USD"]["closing"], "1000.00")

    def test_prior_cash_and_midperiod_stock_and_preopening(self):
        self.create_tx("7", effective_at="2024-03-31T23:59:59.999999Z")
        self.create_tx("10", effective_at="2024-04-01T00:00:00Z")
        self.create_tx("5", effective_at="2024-05-01T00:00:00Z")
        entered = self.create(name="New", opening_balance="17", opening_on="2024-04-18")
        later = self.create(name="Later", opening_balance="99", opening_on="2024-05-02")
        events = []
        report = self.r(emit=events.append)
        self.assertEqual(
            [report["native"]["USD"][x] for x in ("opening", "stock_entered", "net", "closing")],
            ["1007.00", "17.00", "10.00", "1034.00"],
        )
        rows = {r["account_id"]: r for r in report["accounts"]}
        self.assertEqual(
            (rows[entered["id"]]["opening"], rows[entered["id"]]["stock_entered"]),
            ("0.00", "17.00"),
        )
        self.assertIsNone(rows[later["id"]]["closing"])
        self.assertEqual(
            [r["native_amount"] for r in events if r["type"] == "prior_posting"], ["7.00"]
        )

    def test_commitments_separate_scope_as_of_and_release(self):
        obligation = self.commitment("120.00", due_on="2024-03-31")
        a = self.movement("40", "operating_revenue")
        b = self.movement("50", "operating_revenue")
        s = self.link_payment(obligation, a, "40")
        self.link_payment(obligation, b, "50")
        before = self.cash_counts()
        events = []
        d = self.r("dashboard", APRIL | {"account_id": [self.a["id"]]}, emit=events.append)
        g = d["obligations"]["groups"][0]
        self.assertEqual(d["obligations"]["scope"], "organization")
        self.assertEqual(
            (g["face_amount"], g["settled_amount"], g["outstanding_amount"], g["overdue_amount"]),
            ("120.00", "90.00", "30.00", "30.00"),
        )
        self.assertEqual({x["band"]: x["amount"] for x in g["aging"]}["days_1_30"], "30.00")
        self.assertEqual(d["native"]["USD"]["closing"], "1090.00")
        self.assertEqual(len([x for x in events if x["type"] == "obligation_settlement"]), 2)
        linked = [r for r in events if "settlements" in r["metric_ids"]]
        self.assertEqual(len(linked), 2)
        self.assertTrue(all(r["currency"] == r["native_currency"] for r in linked))
        self.assertTrue(
            all(
                (r["direction"], r["currency"], r["aging_band"])
                == ("receivable", "USD", "days_1_30")
                for r in events
                if r["type"] in ("obligation_settlement", "obligation_event")
            )
        )
        self.assertTrue(
            all(r["bucket"] == "2024-04-01" and "net" not in r["metric_ids"] for r in linked)
        )
        self.assertEqual(len([r for r in events if "settled_amount" in r["metric_ids"]]), 1)
        self.assertEqual(self.cash_counts(), before)
        self.release_payment(obligation, a, s["settlement"])
        v = self.r("obligations", {"as_of": "2024-04-30"})
        self.assertEqual(v["obligations"]["groups"][0]["outstanding_amount"], "70.00")
        self.assertEqual(d["obligations"]["groups"][0]["outstanding_amount"], "30.00")
        self.assertIsNone(v["base_flow"])
        self.assertEqual(v["scope"]["account_ids"], [])

    def test_compare_only_compatible_base_flows_and_valid_denominators(self):
        from apps.finance import rec_coverage, reconciliation

        self.movement("-10", "operating_expense", day="01")
        self.movement("100", "operating_revenue", day="02")
        self.movement("200", "operating_revenue", day="03")
        for day, closing in enumerate(("990", "1090", "1290", "1290", "1290"), start=1):
            scope = {
                "account_id": self.a["id"],
                "period_start": f"2024-04-{day:02}T00:00:00Z",
                "period_end": f"2024-04-{day + 1:02}T00:00:00Z",
            }
            cov = rec_coverage.coverage(self.owner, self.org.pk, scope)
            rec_coverage.declare(
                self.owner,
                self.org.pk,
                scope
                | {
                    "reason": "Reviewed synthetic day",
                    "source_type": "manual",
                    "source_reference": f"Day {day}",
                },
                str(uuid4()),
                uuid4(),
                '"' + cov["fingerprint"] + '"',
            )
            preview = reconciliation.preview(self.owner, self.org.pk, scope)
            saved = reconciliation.create(
                self.owner,
                self.org.pk,
                scope
                | {
                    "observed_closing": closing,
                    "reason": "Independent synthetic observation",
                    "boundary_claim": "before_exclusive_end",
                },
                str(uuid4()),
                uuid4(),
                etag='"' + preview["fingerprint"] + '"',
            )
            self.confirm(saved)

        def comparison(day):
            return self.r(
                query={
                    "from": f"2024-04-{day:02}",
                    "to_exclusive": f"2024-04-{day + 1:02}",
                    "comparison": "previous",
                }
            )["comparison"]

        negative = comparison(2)
        self.assertEqual(negative["status"], "complete")
        self.assertEqual((negative["from"], negative["to_exclusive"]), ("2024-04-01", "2024-04-02"))
        self.assertEqual(
            negative["delta"]["net"],
            {"amount": "110.00", "percent": None, "reason": "NONPOSITIVE_DENOMINATOR"},
        )
        self.assertEqual(
            comparison(3)["delta"]["net"], {"amount": "100.00", "percent": "100.00", "reason": None}
        )
        self.assertEqual(
            comparison(5)["delta"]["net"],
            {"amount": "0.00", "percent": None, "reason": "NONPOSITIVE_DENOMINATOR"},
        )

    def test_full_population_not_preview_and_late_revision_evidence(self):
        start = datetime(2024, 4, 1, tzinfo=UTC)
        facts = [
            self.create_tx("1", effective_at=(start + timedelta(seconds=i)).isoformat())
            for i in range(257)
        ]
        # Engine order is immutable posting UUID; place one settlement reference
        # inside the first complete block, independently of random UUID values.
        first = min(facts[:-1], key=lambda row: row["id"])
        self.classify(self.tx_info(first), [self.component(1, "1", "operating_revenue")])
        self.link_payment(self.commitment("1"), first, "1")
        before_rows = []
        before = self.r(emit=before_rows.append)
        by_id = {r["transaction_id"]: r for r in before_rows if r["type"] == "posting"}
        self.assertEqual(len(before["activity"]), 10)
        self.assertEqual(set(by_id), {tx["id"] for tx in facts})
        self.assertEqual(before["native"]["USD"]["net"], "257.00")
        settlement_pos = next(i for i, r in enumerate(before_rows) if r["type"] == "settlement")
        self.assertEqual(sum(r["type"] == "posting" for r in before_rows[:settlement_pos]), 256)
        tail = facts[-1]
        self.classify(self.tx_info(tail), [self.component(1, "1", "operating_revenue")])
        now = []
        after = self.r(emit=now.append)
        self.assertNotEqual(before["fingerprint"], after["fingerprint"])
        self.assertEqual(by_id[tail["id"]]["components"][0]["kind"], "unclassified")
        self.assertIn(
            "margin_percent",
            next(
                row
                for row in now
                if row["type"] == "posting" and row["transaction_id"] == tail["id"]
            )["components"][0]["metric_ids"],
        )
        self.assertEqual(after["base_flow"]["net"], "257.00")
        self.assertEqual(after["base_flow"]["operating_known"]["revenue"], "2.00")

    def test_upcoming_preview_bounded_sorted_not_register_sample(self):
        for day in range(13, 0, -1):
            self.commitment("2", due_on=f"2024-05-{day:02}")
        overdue = self.commitment("9", due_on="2024-04-29")
        self.commitment("4", due_on="2024-06-01")
        events = []
        v = self.r("obligations", {"as_of": "2024-04-30"}, emit=events.append)["obligations"]
        self.assertEqual(v["count"], 15)
        self.assertEqual(v["groups"][0]["upcoming_amount"], "26.00")
        self.assertEqual(
            [r["due_on"] for r in v["upcoming"]], [f"2024-05-{i:02}" for i in range(1, 11)]
        )
        nearest = [r for r in events if "upcoming_amount" in r["metric_ids"]]
        self.assertEqual(len(nearest), 13)
        self.assertTrue(
            all(
                r["type"] == "obligation" and "aging.not_yet_due" in r["metric_ids"]
                for r in nearest
            )
        )
        self.assertEqual(
            [r["obligation_id"] for r in events if "overdue_amount" in r["metric_ids"]],
            [overdue["id"]],
        )

    def test_archived_account_preserves_its_historical_cash(self):
        self.movement("7", "operating_revenue", day="03")
        row = self.client.get(self.base + "/" + self.a["id"]).json()
        archive = self.patch(row["id"], {"state": "archived"}, row["revision"])
        self.assertEqual(archive.status_code, 200, archive.content)
        out = self.r(query=APRIL | {"account_id": [self.a["id"]]})
        self.assertEqual(out["accounts"][0]["state"], "archived")
        self.assertEqual(
            (out["native"]["USD"]["net"], out["native"]["USD"]["closing"]), ("7.00", "1007.00")
        )

    def test_checked_scope_and_unknown_history(self):
        with self.assertRaises(NotFound):
            reporting.project(self.other, self.org.pk, "dashboard", {})
        with self.assertRaises(ValidationError):
            self.r(query=APRIL | {"known_at": "2000-01-01T00:00:00Z"})
        with self.assertRaises(ValidationError):
            self.r("obligations", {"as_of": "2024-04-30", "display": "base_flow"})
        self.assertEqual(
            reporting.project(self.other, self.org2.pk, "dashboard", {})["issues"], ["NO_ACCOUNTS"]
        )


class CurrentStatementOrigins(ImportedReading, TransactionTestCase):
    def test_imported_facts_have_same_safe_source_pins_as_engine(self):
        self.post_rows(self.preview())
        legacy = self.report(self.a)
        expected = {r["source_id"]: r["import"] for r in legacy["trace"] if "import" in r}
        self.assertEqual(len(expected), 7)
        self.assertEqual({r["precision"] for r in expected.values()}, {"date_only"})
        actual = []
        reporting.project(self.owner, self.org.pk, "cash-flow", APRIL, emit=actual.append)
        self.assertEqual({r["source_id"]: r["import"] for r in actual if "import" in r}, expected)


class SnapshotConcurrency(Reading, TransactionTestCase):
    def test_authorization_rechecked_after_long_read(self):
        self.movement("20", "operating_revenue")
        began, release = Event(), Event()

        def pause(row):
            if row["type"] == "posting" and not began.is_set():
                began.set()
                if not release.wait(15):
                    raise AssertionError("Writer blocked on the read")

        def reader():
            close_old_connections()
            try:
                return reporting.project(self.viewer, self.org.pk, "cash-flow", APRIL, emit=pause)
            finally:
                connection.close()

        with ThreadPoolExecutor(max_workers=1) as pool:
            pending = pool.submit(reader)
            try:
                self.assertTrue(began.wait(10))
                member = OrganizationMembership.objects.get(organization=self.org, user=self.viewer)
                org_services.mutate_member(
                    self.owner, self.org.pk, member.pk, revoke=True, request_id=uuid4()
                )
            finally:
                release.set()
            with self.assertRaises(NotFound):
                pending.result(timeout=15)

    def test_cash_and_obligations_observed_in_one_nonblocking_view(self):
        self.movement("20", "operating_revenue")
        began, release = Event(), Event()

        def hold_after_cash(row):
            if row["type"] == "posting" and not began.is_set():
                began.set()
                if not release.wait(12):
                    raise AssertionError("Concurrent writer could not complete.")

        def reader():
            close_old_connections()
            try:
                return reporting.project(
                    self.owner, self.org.pk, "dashboard", APRIL, emit=hold_after_cash
                )
            finally:
                connection.close()

        with ThreadPoolExecutor(max_workers=1) as pool:
            f = pool.submit(reader)
            try:
                self.assertTrue(began.wait(10))
                self.commitment("100")
                self.movement("10", "operating_revenue")
            finally:
                release.set()
            past = f.result(timeout=15)
        fresh = reporting.project(self.owner, self.org.pk, "dashboard", APRIL)
        self.assertEqual((past["native"]["USD"]["net"], past["obligations"]["count"]), ("20.00", 0))
        self.assertEqual(
            (fresh["native"]["USD"]["net"], fresh["obligations"]["count"]), ("30.00", 1)
        )
        self.assertNotEqual(fresh["fingerprint"], past["fingerprint"])
