"""Stage 06 literal acceptance oracles against authenticated HTTP and real PostgreSQL.

Only synthetic data. Fixtures create postings, fixes, relationships and review
through the ordinary financial APIs/services. Never replace the system under
test, infer expected answers from its sums, or count a skipped assertion as pass.
"""
import base64
import json
import os
import secrets
from unittest.mock import patch
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from uuid import uuid4

from django.db import connection, transaction
from django.test import TransactionTestCase, override_settings
from django.utils import timezone

from apps.accounts.models import FinancialAccount
from apps.finance.models import TransactionClassification
from apps.fx import services as fx
from apps.ingestion.models import Transaction, TransactionSource
from tests import test_fx
from tests.test_financial_engine import Reading

ORACLE = json.loads(
    (Path(__file__).resolve().parents[2] / "tests/fixtures/stage-06-report-oracle.json").read_text()
)
PERIOD = ORACLE["A"]["period"]


class ReportInputs(Reading):
    def setUp(self):
        # Same real envelope encryption as the product, with a new private
        # fixture key for each test. Never read or rely on an operator's key.
        self.enterContext(patch.dict(os.environ, {
            "FINORA_STATEMENT_KEY": base64.b64encode(secrets.token_bytes(32)).decode("ascii")
        }))
        super().setUp()
        self.assertEqual(connection.vendor, "postgresql")

    def must(self, response, code=201):
        # Raw views, expired review tokens and financial data do not belong in CI errors.
        self.assertEqual(response.status_code, code)
        return response.json()

    def read(self, kind="cash-flow", ids=None, *, period=PERIOD, **extra):
        q = dict(period, **extra)
        if ids is not None:
            q["account_id"] = ids
        url = self.prefix + ("/dashboard" if kind == "dashboard" else "/reports/" + kind)
        response = self.client.get(url, q)
        result = self.must(response, 200)
        self.assertIn("no-store", response["Cache-Control"])
        self.assertEqual(result["report_type"], kind)
        self.assertEqual(result["scope"]["organization_id"], str(self.org.pk))
        self.assertRegex(result["fingerprint"], r"^[0-9a-f]{64}$")
        self.assertTrue(result["report_token"])
        self.assertIsInstance(result["evidence_count"], int)
        self.assertNotIn("lineage", result)
        return result

    def review_body(self, data):
        return {
            "type": data["report_type"],
            "query": data["query"],
            "report_token": data["report_token"],
            "expected_fingerprint": data["fingerprint"],
            "expected_data_revision": data["scope"]["data_revision"],
        }

    def capture(self, result):
        snap = self.must(self.post(self.prefix + "/reports/snapshots", self.review_body(result)), 201)
        self.assertEqual(snap["fingerprint"], result["fingerprint"])
        self.assertEqual(snap["evidence_count"], result["evidence_count"])
        return snap

    def frozen(self, snap):
        return self.must(self.client.get(self.prefix + "/reports/snapshots/" + snap["id"]), 200)

    def evidence(self, snap, **filters):
        uri = self.prefix + "/reports/snapshots/" + snap["id"] + "/evidence"
        ids = set()
        rows = []
        cursor = None
        while True:
            opts = {"limit": 7, **filters}
            if cursor:
                opts["cursor"] = cursor
            page = self.must(self.client.get(uri, opts), 200)
            self.assertEqual(page["fingerprint"], snap["fingerprint"])
            self.assertEqual(page["evidence_count"], snap["evidence_count"])
            self.assertLessEqual(len(page["items"]), opts["limit"])
            rows.extend(page["items"])
            cursor = page["next_cursor"]
            if not cursor:
                self.assertEqual(len(rows), page["total"])
                return rows
            self.assertNotIn(cursor, ids)
            ids.add(cursor)
            self.assertLess(len(rows), page["total"])

    def canonical(self, classified=True):
        cash = self.create(name="Oracle till", type="cash", opening_balance="0")
        loan = self.loan()
        sale = self.movement("200", "operating_revenue")
        cost = self.movement("-80", "operating_expense")
        self.movement("300", "loan_principal", loan_id=loan["id"])
        self.link(self.movement("-100", "transfer"), self.movement("100", "transfer", cash))
        repay = self.create_tx("-55", effective_at="2024-04-02T12:00:00Z")
        if classified:
            self.classify(repay, [
                self.component(1, "-50", "loan_principal", loan_id=loan["id"]),
                self.component(2, "-5", "operating_expense"),
            ])
        self.register("refunds", self.refund_body(sale, self.movement("-20", "refund_revenue", day="02")))
        self.register("refunds", self.refund_body(cost, self.movement("10", "refund_expense", day="02"), "supplier"))
        return cash, loan, repay


@override_settings(FX_FIXTURE_MODE=True)
class PublicReportNumericalOracles(ReportInputs, TransactionTestCase):
    # TransactionTestCase is deliberate: no outer test transaction hiding the
    # application's MVCC boundaries or deferring actual commits until teardown.
    def test_a_one_witness_dashboard_cash_and_operating_conserve_cash(self):
        a = ORACLE["A"]
        cash, loan, unused = self.canonical()
        self.attest(self.a)
        self.attest(cash)
        self.confirm(self.pin(self.a, "1255.00"))
        self.confirm(self.pin(cash, "100.00"))
        self.org.refresh_from_db()
        prior_revision, prior_counts = self.org.data_revision, self.cash_counts()
        for kind in ("dashboard", "cash-flow", "operating-result"):
            with self.subTest(kind=kind):
                report = self.read(kind, bucket="day")
                self.assertEqual(report["status"], "complete")
                self.assertEqual(report["scope"]["data_revision"], prior_revision)
                self.assertCountEqual(report["scope"]["account_ids"], [self.a["id"], cash["id"]])
                self.subset(report["native"]["USD"], a["group"])
                accounts = {row["account_id"]: row for row in report["accounts"]}
                self.subset(accounts[self.a["id"]], a["bank"])
                self.subset(accounts[cash["id"]], a["cash"])
                self.subset(report["base_flow"]["external_known"], a["external"])
                self.subset(report["base_flow"]["nature"], a["nature"])
                self.subset(report["base_flow"]["operating_known"], a["operating"])
                self.assertEqual(report["base_flow"]["internal_net"], a["native_internal_net"])
                self.assertNotIn("closing", report["base_flow"])
                bucket_sum = sum(Decimal(b["base_flow"]["net"]) for b in report["buckets"] if b["base_flow"] is not None)
                self.assertEqual(bucket_sum, Decimal(a["group"]["net"]))
        self.assertEqual(self.loan_info(loan)["principal_outstanding"], a["principal_outstanding"])
        self.org.refresh_from_db()
        self.assertEqual((self.org.data_revision, self.cash_counts()), (prior_revision, prior_counts))

    def test_a_known_only_incomplete_loan_not_promoted_then_variance(self):
        a = ORACLE["A"]
        cash, _, _ = self.canonical(classified=False)
        unknown = self.pin(self.a, a["bank"]["closing"])
        incomplete = self.read()
        self.assertEqual(unknown["status"], a["matched_without_review"])
        self.assertIn("UNCLASSIFIED", incomplete["issues"])
        self.subset(incomplete["base_flow"]["operating_known"], a["unclassified_repayment"])
        self.attest(self.a)
        self.attest(cash)
        alternate = self.pin(self.a, a["bank_observation"], corrects_snapshot_id=unknown["snapshot_id"])
        self.assertEqual(alternate["variance"], a["bank_variance"])
        self.confirm(self.pin(cash, a["cash"]["closing"]))
        report = self.read("operating-result")
        self.assertEqual(report["status"], "unreconciled")
        self.assertIn("VARIANCE", report["issues"])
        bank = next(row for row in report["accounts"] if row["account_id"] == self.a["id"])
        self.assertEqual(bank["check"]["variance"], a["bank_variance"])
        self.assertIsNone(report["base_flow"]["operating_known"]["margin_percent"])
        self.assertEqual(report["native"]["USD"]["net"], a["group"]["net"])

    def test_b_resolving_missing_fx_and_override_do_not_replace_a_snapshot(self):
        b = ORACLE["B"]
        eur = self.create(name="EUR register", currency="EUR", opening_balance="0")
        fx.ingest(test_fx.quote())
        first = self.movement("100", "operating_revenue", eur)
        second = self.movement("20", "operating_revenue", eur, day="02")
        result = self.read(ids=[eur["id"]])
        self.assertEqual(result["native"]["EUR"]["closing"], b["native_close"])
        self.assertEqual(result["base_flow"]["net"], b["old_known"])
        self.assertEqual(result["base_flow"]["missing_count"], b["old_missing"])
        self.assertNotIn("closing", result["base_flow"])
        snap = self.capture(result)
        old_rows = self.evidence(snap)
        old_fx = next(row for row in old_rows if row["type"] == "posting" and row["transaction_id"] == second["id"])
        self.assertIsNone(old_fx["base_amount"])
        self.assertEqual(old_fx["valuation"]["kind"], "missing")
        self.must(self.changefx(second, "1.20"))
        self.assertEqual(self.read(ids=[eur["id"]])["base_flow"]["net"], b["after_resolution"])
        self.must(self.changefx(first, "1.12"))
        current = self.read(ids=[eur["id"]])
        self.assertEqual(current["base_flow"]["net"], b["after_override"])
        self.assertNotEqual(current["fingerprint"], result["fingerprint"])
        self.assertEqual(self.post(self.prefix + "/reports/snapshots", self.review_body(result)).status_code, 412)
        historical = self.frozen(snap)
        self.assertTrue(historical["current_revision_changed"])
        self.assertEqual(historical["projection"]["base_flow"]["net"], b["old_known"])
        self.assertEqual(historical["projection"]["base_flow"]["missing_count"], b["old_missing"])
        self.assertEqual(self.evidence(snap), old_rows)

    def test_b_missing_zero_residual_and_sum_larger_than_one_fact(self):
        b = ORACLE["B"]
        eur = self.create(name="EUR clearing", currency="EUR", opening_balance="0")
        m = self.movement("0.01", "operating_revenue", eur)
        unknown = self.read(ids=[eur["id"]])
        self.assertIsNone(unknown["base_flow"]["inflows"])
        self.assertEqual(unknown["base_flow"]["net"], b["all_missing"])
        self.must(self.changefx(m, "0.20"))
        known = self.read(ids=[eur["id"]])
        self.assertEqual(known["base_flow"]["net"], b["rounds_to_zero"])
        self.assertEqual(known["base_flow"]["missing_count"], 0)
        converted = self.create(name="EUR residual", currency="EUR", opening_balance="0")
        fx.ingest(test_fx.quote())
        m = self.create_tx("-0.10", account_id=converted["id"], currency="EUR")
        self.classify(m, [self.component(1, "-0.05", "operating_expense"), self.component(2, "-0.05", "asset_purchase")])
        split = self.read(ids=[converted["id"]])
        self.assertEqual(split["base_flow"]["net"], b["signed_residual_total"])
        posting, = [e for e in self.evidence(self.capture(split)) if e["type"] == "posting"]
        self.assertEqual([p["base_amount"] for p in posting["components"]], b["signed_residual_parts"])
        for _ in range(2):
            self.movement("9999999999999999.99", "operating_revenue")
        self.assertEqual(self.read(ids=[self.a["id"]])["base_flow"]["net"], b["aggregate_beyond_one_posting"])

    def test_c_processor_pair_fees_and_partial_scope(self):
        c = ORACLE["C"]
        processor = self.create(name="Processor", type="processor", opening_balance="0")
        self.movement("100", "operating_revenue", processor)
        self.movement("-3", "operating_expense", processor)
        sender = self.movement("-97", "transfer", processor)
        receiver = self.movement("97", "transfer")
        self.link(sender, receiver)
        result = self.read()
        rows = {r["account_id"]: r for r in result["accounts"]}
        self.assertEqual(rows[processor["id"]]["closing"], c["processor_close"])
        self.assertEqual(rows[self.a["id"]]["net"], c["processor_bank_net"])
        self.subset(result["base_flow"]["operating_known"], {
            field: c["processor_" + field] for field in ("revenue", "expense", "surplus")
        })
        one = self.read(ids=[self.a["id"]], bucket="week")
        self.assertEqual(one["base_flow"]["external_known"]["net"], c["single_leg_external_net"])
        only_bank, = [e for e in self.evidence(self.capture(one)) if e["type"] == "posting"]
        self.assertFalse(only_bank["transfer"]["both_legs_in_scope"])
        self.assertEqual(only_bank["transaction_id"], receiver["id"])

    def test_c_execution_rate_does_not_price_cash_stocks_or_operating_expense(self):
        c = ORACLE["C"]
        eur = self.create(currency="EUR", opening_balance="0")
        fx.ingest(test_fx.quote(rate="1.14"))
        out = self.movement("-110", "transfer")
        incoming = self.movement("100", "transfer", eur)
        self.movement("-2", "operating_expense")
        self.link(out, incoming, actual_rate="1.10")
        self.must(self.changefx(self.tx_info(incoming), None))
        result = self.read()
        self.assertEqual(set(result["native"]), {"EUR", "USD"})
        self.assertEqual(result["native"]["USD"]["net"], c["cross_usd_native_net"])
        self.assertEqual(result["native"]["EUR"]["net"], c["cross_eur_native_net"])
        self.assertEqual(result["base_flow"]["translation_effect"], c["cross_base_translation"])
        self.assertEqual(result["base_flow"]["operating_known"]["expense"], c["cross_fee"])
        self.assertNotIn("closing", result["base_flow"])
        self.assertEqual(Transaction.objects.count(), 3)

    def test_d_commitments_release_only_changes_outstanding(self):
        d = ORACLE["D"]
        ob = self.commitment(d["face"])
        for value in ("40", "50"):
            self.link_payment(ob, self.movement(value, "operating_revenue"), value)
        scope = {"as_of": timezone.now().date().isoformat()}
        partial = self.read("obligations", **scope)
        oldest = self.capture(partial)
        self.assertEqual(partial["obligations"]["scope"], "organization")
        group, = partial["obligations"]["groups"]
        self.assertEqual(group["settled_amount"], d["partial_settled"])
        self.assertEqual(group["outstanding_amount"], d["partial_outstanding"])
        cash = self.read()
        self.assertEqual(cash["native"]["USD"]["closing"], d["partial_cash"])
        self.assertEqual(cash["base_flow"]["operating_known"]["revenue"], d["partial_revenue"])
        last = self.movement("30", "operating_revenue")
        settlement = self.link_payment(ob, last, "30")["settlement"]
        full = self.read("obligations", **scope)["obligations"]["groups"][0]
        self.assertEqual(full["settled_amount"], d["full_settled"])
        self.assertEqual(full["outstanding_amount"], d["full_outstanding"])
        self.assertEqual(self.read()["native"]["USD"]["closing"], d["full_cash"])
        self.release_payment(ob, last, settlement)
        self.assertEqual(self.read("obligations", **scope)["obligations"]["groups"][0]["outstanding_amount"], d["after_last_release_outstanding"])
        self.assertEqual(self.read()["native"]["USD"]["closing"], d["full_cash"])
        self.assertEqual(self.frozen(oldest)["projection"]["obligations"], partial["obligations"])
        self.assertEqual(Transaction.objects.count(), 3)

    def test_d_aging_edges_and_native_groups_are_not_interchangeable(self):
        d = ORACLE["D"]
        day = timezone.now().date()
        counts = {}
        for identifier, band in d["aging"].items():
            days = None if identifier == "missing" else (-1 if identifier == "future" else int(identifier))
            due = {} if days is None else {"due_on": (day - timedelta(days=days)).isoformat()}
            self.commitment("10.00", **due)
            counts[band] = counts.get(band, 0) + 1
        for currency, amount in (("EUR", "1.00"), ("JPY", "1"), ("KWD", "0.001")):
            self.commitment(amount, currency=currency)
        result = self.read("obligations", as_of=day.isoformat())
        groups = {g["currency"]: g for g in result["obligations"]["groups"]}
        self.assertEqual(set(groups), {"USD", "EUR", "JPY", "KWD"})
        self.assertEqual(groups["USD"]["outstanding_amount"], "100.00")
        self.assertEqual(groups["USD"]["overdue_amount"], "70.00")
        self.assertEqual(groups["USD"]["upcoming_amount"], "20.00")
        actual = {r["band"]: r for r in groups["USD"]["aging"]}
        for key, n in counts.items():
            self.assertEqual((actual[key]["count"], Decimal(actual[key]["amount"])), (n, n * 10))
        self.assertEqual(groups["KWD"]["outstanding_amount"], "0.001")

    def test_e_true_stock_and_not_yet_open_are_distinct(self):
        e = ORACLE["E"]
        mid = self.create(name="Mid", opening_on="2024-04-15", opening_balance="30")
        late = self.create(name="Future", opening_on="2024-05-01", opening_balance="999")
        self.movement("8", "operating_revenue", mid, day="15")
        fixed = self.read(ids=[mid["id"], late["id"]])
        self.subset(fixed["native"]["USD"], e["mid_period_stock"])
        future = next(r for r in fixed["accounts"] if r["account_id"] == late["id"])
        self.assertIsNone(future.get("closing"))
        self.assertIsNone(future["applicable_from"])
        no_native = self.read(ids=[late["id"]])
        self.assertEqual(no_native["native"], {})
        self.assertIsNone(no_native["base_flow"])
        self.assertIn("NO_APPLICABLE_ACCOUNT", no_native["issues"])

    def test_e_dst_exact_boundaries_and_comparison_without_prior_coverage(self):
        e = ORACLE["E"]
        self.org.timezone = e["zone"]
        self.org.save(update_fields=["timezone"])
        acct = self.create(name="NY history", opening_on="2024-01-01")
        for when, value in (("2024-03-10T04:59:59.999999Z", "7"), (e["spring"]["start"], "10"),
                            ("2024-03-11T03:59:59.999999Z", "-3"), (e["spring"]["end_exclusive"], "5")):
            self.create_tx(value, account_id=acct["id"], effective_at=when)
        for which in ("spring", "autumn"):
            literal = e[which]
            interval = {k: literal[k] for k in ("from","to_exclusive")}
            result = self.read(ids=[acct["id"]], period=interval, comparison="previous")
            scope = result["scope"]
            self.assertEqual(scope["timezone"], e["zone"])
            start, end = (datetime.fromisoformat(scope[k]) for k in ("start","end_exclusive"))
            self.assertEqual(start, datetime.fromisoformat(literal["start"]))
            self.assertEqual(end, datetime.fromisoformat(literal["end_exclusive"]))
            self.assertEqual((end-start).total_seconds(), literal["hours"] * 3600)
            if which == "spring":
                self.subset(result["native"]["USD"], e["spring_window"])
            self.assertTrue(all(x["percent"] is None for x in result["comparison"]["delta"].values()))

    def test_e_all_evidence_pages_conserve_all_postings_and_stay_stable_after_change(self):
        for n in range(52):
            self.create_tx("0.03", effective_at=f"2024-04-01T12:00:{n:02d}Z")
        before = self.cash_counts()
        report = self.read()
        self.assertEqual(report["native"]["USD"]["inflows"], "1.56")
        snap = self.capture(report)
        items = self.evidence(snap)
        self.assertEqual(self.cash_counts(), before)
        movements = [row for row in items if row["type"] == "posting"]
        self.assertEqual(len(movements), 52)
        self.assertEqual(len({row["transaction_id"] for row in movements}), 52)
        self.assertEqual(sum(Decimal(row["native_amount"]) for row in movements), Decimal("1.56"))
        self.movement("1", "operating_revenue", day="02")
        self.assertEqual(self.evidence(snap), items)
        changed = self.read()
        self.assertNotEqual(report["fingerprint"], changed["fingerprint"])
        self.assertEqual(changed["native"]["USD"]["inflows"], "2.56")
        self.assertEqual(self.frozen(snap)["projection"]["native"]["USD"]["inflows"], "1.56")

    def test_e_pending_does_not_hide_zero_or_generate_evidence(self):
        bank = FinancialAccount.objects.get(pk=self.a["id"])
        # Keep the pending posting and its mandatory complete allocation in one commit.
        with transaction.atomic():
            source = TransactionSource.objects.create(
                organization=self.org, account=bank, currency=bank.currency, original_amount=Decimal("7"),
                event_id=uuid4(), fingerprint="c"*64, payload_digest="e"*64, author=self.owner,
            )
            pending = Transaction.objects.create(
                organization=self.org, account=bank, currency=bank.currency, amount=7, source=source,
                status="pending", effective_at=datetime(2024, 4, 1, tzinfo=UTC), description="Synthetic pending",
            )
            TransactionClassification.objects.create(organization=self.org, transaction=pending, amount=7,
                revision=1, component_no=1, kind="unclassified", author=self.owner)
        result = self.read()
        self.assertEqual(result["status"], "incomplete")
        self.assertEqual(result["native"]["USD"]["net"], "0.00")
        self.assertTrue(all(x.get("transaction_id") != str(pending.id) for x in self.evidence(self.capture(result))))

    def test_b_native_currency_exponents_and_actual_half_even_valuations(self):
        from datetime import date
        from apps.organizations.models import Organization, OrganizationMembership

        # The reporting workspace, not the posting's currency, determines the
        # exponent of the base-flow columns. Never quantize through Python floats.
        for target, examples, expected in (
            ("JPY", (("01","150.5","1"),("02","151.5","1")), ORACLE["B"]["jpy_half_even"]),
            ("KWD", (("01","0.3055","1"),("02","0.3055","-1")), ORACLE["B"]["kwd_half_even"]),
        ):
            with self.subTest(target=target):
                self.org=Organization.objects.create(name="Synthetic exponent workspace",base_currency_id=target,
                    timezone="UTC",reporting_start=date(2020,1,1))
                OrganizationMembership.objects.create(organization=self.org,user=self.owner,role="owner")
                self.prefix=f"/api/v1/organizations/{self.org.pk}"
                self.base,self.tx=self.prefix+"/accounts",self.prefix+"/transactions"
                self.a=self.create(name="US receipts",opening_balance="0")
                receipts=[]
                for day,rate,value in examples:
                    fx.ingest(test_fx.quote(day=day,rate=rate,src="USD",dst=target,rev="s06-"+day))
                    receipts.append(self.movement(value,"operating_revenue" if value=="1" else "operating_expense",day=day))
                r=self.read()
                self.assertEqual(r["scope"]["base_minor_units"],0 if target=="JPY" else 3)
                self.assertEqual(r["base_flow"]["net"],"302" if target=="JPY" else "0.000")
                self.assertEqual(set(r["native"]),{"USD"})
                rows={e["transaction_id"]:e for e in self.evidence(self.capture(r)) if e["type"]=="posting"}
                self.assertEqual([rows[t["id"]]["base_amount"] for t in receipts],expected)

    def test_c_separate_translation_difference_is_not_buried_in_expense(self):
        eur=self.create(name="Euro agent",currency="EUR",opening_balance="0")
        jpy=self.create(name="JPY agent",currency="JPY",opening_balance="0")
        fx.ingest(test_fx.quote(rate="1.20"))
        fx.ingest(test_fx.quote(src="JPY",rate="1.18"))
        self.link(self.movement("-100","transfer",eur),self.movement("100","transfer",jpy),actual_rate="1")
        r=self.read(ids=[eur["id"],jpy["id"]])
        self.assertEqual(r["base_flow"]["translation_effect"],ORACLE["C"]["other_base_translation"])
        self.assertEqual(r["base_flow"]["operating_known"]["surplus"],ORACLE["C"]["other_base_operating"])
        self.assertEqual(r["base_flow"]["operating_known"]["expense"],"0.00")
        self.assertEqual(set(r["native"]),{"JPY","EUR"})

    def test_d_one_payable_payment_allocated_twice_conserves_one_cash_flow(self):
        d=ORACLE["D"]["shared_payable"]
        first,second=(self.commitment(amount,direction="payable") for amount in (d["first"],d["second"]))
        payment=self.movement("-100","operating_expense")
        for ob,amount in ((first,d["first"]),(second,d["second"])):
            self.link_payment(ob,payment,amount)
        cancelled=self.commitment("9",direction="payable")
        self.must(self.revise(cancelled,status="cancelled",reason="Duplicate example, not a payment."),200)
        group,=self.read("obligations",as_of=timezone.now().date().isoformat())["obligations"]["groups"]
        self.assertEqual((group["face_amount"],group["cancelled_face_amount"],group["settled_amount"],group["outstanding_amount"]),
                         ("100.00","9.00","100.00","0.00"))
        r=self.read()
        self.assertEqual(r["native"]["USD"]["outflows"],d["cash_out"])
        self.assertEqual(r["native"]["USD"]["closing"],"900.00")
        self.assertEqual(sum(e["type"]=="posting" for e in self.evidence(self.capture(r))),1)

    def test_e_captured_category_names_and_archived_cash_history_do_not_move(self):
        category=self.must(self.post(self.cats,{"name":"Consulting","kind":"operating_revenue"}))
        tx=self.create_tx("200",effective_at="2024-04-01T12:00:00Z")
        self.classify(tx,[self.component(1,"200","operating_revenue",category_id=category["id"])])
        report=self.read("operating-result")
        snap=self.capture(report)
        self.must(self.client.patch(self.cats+"/"+category["id"],{"name":"Advisory","archived":False},
            content_type="application/json",HTTP_IF_MATCH='"1"'),200)
        current=self.read("operating-result")
        self.assertNotEqual(report["fingerprint"],current["fingerprint"])
        new_names={row["name"] for row in current["categories"] if row["category_id"]==category["id"]}
        self.assertEqual(new_names,{"Advisory"})
        old=self.frozen(snap)["projection"]
        self.assertEqual({row["name"] for row in old["categories"] if row["category_id"]==category["id"]},{"Consulting"})
        account=self.must(self.client.get(self.base+"/"+self.a["id"]),200)
        self.must(self.patch(self.a["id"],{"state":"archived"},rev=account["revision"]),200)
        history=self.read(ids=[self.a["id"]])
        self.assertEqual(history["native"]["USD"]["closing"],"1200.00")
        self.assertEqual(history["accounts"][0]["state"],"archived")

    def test_e_compensation_has_its_own_day_and_never_rewrites_sealed_april(self):
        eur=self.create(name="Euro adjustments",currency="EUR",opening_balance="0")
        fx.ingest(test_fx.quote())
        posted=self.movement("100","operating_revenue",eur)
        april=self.read(ids=[eur["id"]])
        snap=self.capture(april)
        day=timezone.now().date()
        fx.ingest(test_fx.Quote("EUR","USD",day,day,"1.20","DEMO","s06-reversal","a"*64))
        self.must(self.post(self.tx+"/"+posted["id"]+"/void",{"reason":"Reversed duplicate synthetic receipt."},rev=posted["revision"]))
        later=self.read(ids=[eur["id"]],period={"from":day.isoformat(),"to_exclusive":(day+timedelta(days=1)).isoformat()})
        self.assertEqual(later["native"]["EUR"]["net"],"-100.00")
        self.assertEqual(later["base_flow"]["net"],"-120.00")
        self.assertIn("COMPENSATION_UNRESOLVED",later["issues"])
        self.assertIsNone(later["base_flow"]["operating_known"]["margin_percent"])
        self.assertEqual(self.frozen(snap)["projection"]["base_flow"]["net"],"110.00")
        self.assertEqual(self.read(ids=[eur["id"]])["native"]["EUR"]["net"],"100.00")

    def test_b_actual_csv_and_pdf_retain_original_review_after_fx_resolution(self):
        import csv
        from hashlib import sha256
        from io import StringIO
        import subprocess
        from apps.reporting.models import ReportSnapshot
        from apps.reporting.render import render

        eur=self.create(name="Euro export series",currency="EUR",opening_balance="0")
        fx.ingest(test_fx.quote())
        self.movement("100","operating_revenue",eur)
        lagged=self.movement("20","operating_revenue",eur,day="02")
        old=self.capture(self.read(ids=[eur["id"]]))
        generated=timezone.now()
        def outputs(snapshot):
            obj=ReportSnapshot.objects.get(pk=snapshot["id"])
            return render(obj,"csv",generated),render(obj,"pdf",generated)
        old_csv,old_pdf=outputs(old)
        self.must(self.changefx(lagged,"1.20"))
        new=self.capture(self.read(ids=[eur["id"]]))
        new_csv,new_pdf=outputs(new)
        replay_csv,replay_pdf=outputs(old)
        self.assertTrue(sha256(replay_csv).digest()==sha256(old_csv).digest() and
                        sha256(replay_pdf).digest()==sha256(old_pdf).digest(), "Historical artifact bytes changed.")
        for snap,data,pdf,net,missing in ((old,old_csv,old_pdf,"110.00","1"),(new,new_csv,new_pdf,"134.00","0")):
            rows=list(csv.DictReader(StringIO(data.decode("utf-8-sig"))))
            fields={r["path"]:r["value"] for r in rows if r["section"]=="projection"}
            self.assertEqual((fields["native.EUR.closing"],fields["base_flow.net"],fields["base_flow.missing_count"]),
                             ("120.00",net,missing))
            by_meta={r["field"]:r["value"] for r in rows if r["section"]=="metadata"}
            events=[json.loads(r["details_json"]) for r in rows if r["section"]=="evidence"]
            checksum=sha256(b"".join(json.dumps(e,sort_keys=True,separators=(",",":"),ensure_ascii=False).encode()+b"\n" for e in events))
            self.assertEqual(by_meta["fingerprint"],snap["fingerprint"])
            self.assertEqual(by_meta["evidence_digest"],checksum.hexdigest())
            self.assertEqual([p["base_amount"] for p in events if p.get("transaction_id")==lagged["id"]],
                             [None if missing=="1" else "24.00"])
            self.assertTrue(pdf.startswith(b"%PDF-"))
            text=subprocess.run(["pdftotext","-layout","-","-"],input=pdf,stdout=subprocess.PIPE,
                                stderr=subprocess.DEVNULL,check=True,timeout=20).stdout.decode("utf-8")
            self.assertTrue("Native EUR" in text,"Native EUR section is missing.")
            import re
            self.assertTrue(bool(re.search(r"Base flow USD\s*•\s*net\s+"+re.escape(net),text)),"Incorrect frozen net in PDF.")
            self.assertTrue(bool(re.search(r"Base flow USD\s*•\s*missing count\s+"+missing,text)),"Incorrect missing count in PDF.")
