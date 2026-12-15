"""Literal 05.7 oracles over PostgreSQL records, not dashboard or bank certification."""

import base64
import json
import os
import secrets
from datetime import UTC, datetime
from decimal import Decimal, localcontext
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from apps.accounts.models import FinancialAccount
from apps.accounts.services import Conflict, Stale
from apps.finance import financial_engine as engine
from apps.finance.models import TransactionClassification
from apps.fx import services as fx
from apps.fx.models import ExchangeRateSnapshot
from apps.ingestion.models import ImportOutcome, Transaction, TransactionSource
from django.test import TestCase, TransactionTestCase, override_settings
from django.utils import timezone
from rest_framework.exceptions import NotFound, ValidationError

from tests import test_fx as prior_fx
from tests import test_statement_import as prior_import
from tests.test_obligation_oracle import Contract

ORACLE = json.loads(
    (
        Path(__file__).resolve().parents[2] / "tests/fixtures/stage-05-7-reconciliation-oracle.json"
    ).read_text()
)
START = datetime(2024, 4, 1, tzinfo=UTC)
END = datetime(2024, 5, 1, tzinfo=UTC)


class Reading(Contract):
    changefx = prior_fx.Setup.changefx

    def setUp(self):
        super().setUp()
        self.rates = self.prefix + "/exchange-rates"

    def report(self, *accounts, start=START, end=END, **options):
        return engine.read(
            self.owner,
            self.org.pk,
            account_ids=[a["id"] for a in accounts],
            start=start,
            end=end,
            **options,
        )

    def pin(self, account, amount, *, end=END, **selection):
        from apps.finance import reconciliation as rec

        scope = {
            "account_id": account["id"],
            "period_start": START.isoformat(),
            "period_end": end.isoformat(),
        }
        check = rec.preview(self.owner, self.org.pk, scope)
        return rec.create(
            self.owner,
            self.org.pk,
            scope
            | {
                "observed_closing": amount,
                **selection,
                "reason": "Independent synthetic observation",
                "boundary_claim": "before_exclusive_end",
            },
            str(uuid4()),
            uuid4(),
            etag='"' + check["fingerprint"] + '"',
        )

    def attest(self, account, *, batch=None):
        from apps.finance import rec_coverage as cov

        scope = {
            "account_id": account["id"],
            "period_start": START.isoformat(),
            "period_end": END.isoformat(),
        }
        before = cov.coverage(self.owner, self.org.pk, scope)
        data = scope | {
            "reason": "Independent full-period source reviewed",
            "source_type": "statement" if batch else "manual",
            "source_reference": "Reviewed synthetic April register",
        }
        if batch:
            data.update(
                batch_id=str(batch.pk),
                nonmovement_reason="Invalid line is a noncash notation on a separate record.",
            )
        return cov.declare(
            self.owner, self.org.pk, data, str(uuid4()), uuid4(), '"' + before["fingerprint"] + '"'
        )

    def confirm(self, saved):
        from apps.finance import reconciliation as rec

        return rec.review(
            self.owner,
            self.org.pk,
            saved["id"],
            {"reason": "Native period and independent documentation reviewed."},
            str(uuid4()),
            uuid4(),
            etag='"' + saved["fingerprint"] + '"',
        )

    def subset(self, actual, expected):
        self.assertEqual({key: actual[key] for key in expected}, expected)


@override_settings(FX_FIXTURE_MODE=True)
class EngineFlows(Reading, TestCase):
    def test_processor_and_scope_boundary(self):
        expected = ORACLE["D"]
        p = self.create(type="processor", opening_balance="0")
        self.movement("100", "operating_revenue", p)
        self.movement("-3", "operating_expense", p)
        out = self.movement("-97", "transfer", p)
        incoming = self.movement("97", "transfer")
        unresolved = self.report(self.a, p)
        self.assertIn("PAYOUT_UNRESOLVED", unresolved["issues"])
        self.assertIn("TRANSFER_UNMATCHED", unresolved["issues"])
        self.link(out, incoming)
        result = self.report(self.a, p)
        accounts = {r["account_id"]: r for r in result["accounts"]}
        self.assertEqual(accounts[p["id"]]["closing"], expected["processor_closing"])
        self.assertEqual(accounts[self.a["id"]]["net"], expected["bank_delta"])
        self.assertNotIn("PAYOUT_UNRESOLVED", result["issues"])
        self.assertEqual(result["base_flow"]["external_known"], expected["external"])
        self.subset(
            result["base_flow"]["operating_known"],
            {k: expected[k] for k in ("revenue", "expense", "surplus")},
        )
        one = self.report(self.a)
        self.assertEqual(one["base_flow"]["external_known"]["net"], expected["bank_delta"])
        self.assertFalse(one["trace"][0]["transfer"]["both_legs_in_scope"])

    def test_net_only_bank_receipt_is_not_proof_of_processor_or_revenue(self):
        self.create_tx("97")
        result = self.report(self.a)
        self.assertIn("UNCLASSIFIED", result["issues"])
        self.assertNotIn("transfer", result["trace"][0])
        self.assertEqual(
            result["base_flow"]["operating_known"]["revenue"], ORACLE["D"]["net_only_revenue"]
        )

    def test_cross_currency_execution_does_not_value_stock_or_double_count_fees(self):
        expected = ORACLE["F"]
        eur = self.create(currency="EUR", opening_balance="0")
        fx.ingest(prior_fx.quote(rate="1.14"))
        out = self.movement("-110", "transfer")
        incoming = self.movement("100", "transfer", eur)
        self.movement("-2", "operating_expense")
        link = self.link(out, incoming, actual_rate="1.10")
        before = self.report(self.a, eur)
        self.assertIsNone(before["base_flow"]["translation_effect"])
        self.assertIn("FX_EVIDENCE_CHANGED", before["issues"])
        self.must(self.changefx(self.tx_info(incoming), None))
        result = self.report(self.a, eur)
        for code in ("USD", "EUR"):
            self.assertEqual(result["native"][code]["net"], expected[code])
        self.assertNotIn("closing", result["base_flow"])
        self.assertEqual(result["base_flow"]["translation_effect"], expected["translation"])
        self.assertEqual(result["base_flow"]["operating_known"]["expense"], expected["fee"])
        self.assertEqual(result["base_flow"]["operating_known"]["surplus"], expected["surplus"])
        self.must(self.corr("transfers", link, {"reason": "Execution reference unconfirmed."}), 200)
        unlinked = self.report(self.a, eur)
        self.assertIn("TRANSFER_UNMATCHED", unlinked["issues"])
        self.assertIn("FX_EVIDENCE_CHANGED", unlinked["issues"])
        self.assertIsNone(unlinked["base_flow"]["translation_effect"])
        self.assertEqual(unlinked["base_flow"]["known_count"], 3)

    def test_third_currency_residual_is_not_an_expense(self):
        eur = self.create(currency="EUR", opening_balance="0")
        jpy = self.create(currency="JPY", opening_balance="0")
        fx.ingest(prior_fx.quote(rate="1.20"))
        fx.ingest(prior_fx.quote(rate="1.18", src="JPY"))
        self.link(
            self.movement("-100", "transfer", eur),
            self.movement("100", "transfer", jpy),
            actual_rate="1",
        )
        result = self.report(eur, jpy)
        self.assertEqual(result["base_flow"]["translation_effect"], ORACLE["F"]["other_translation"])
        self.assertEqual(result["base_flow"]["operating_known"]["surplus"], "0.00")
        self.assertIsNone(result["base_flow"]["operating_known"]["margin_percent"])

    def test_fx_signed_allocations_preserve_rounding_residual(self):
        eur = self.create(currency="EUR", opening_balance="0")
        fx.ingest(prior_fx.quote())
        self.classify(
            self.create_tx("-0.10", account_id=eur["id"], currency="EUR"),
            [
                self.component(1, "-0.05", "operating_expense"),
                self.component(2, "-0.05", "asset_purchase"),
            ],
        )
        result = self.report(eur)
        self.assertEqual(result["base_flow"]["net"], ORACLE["E"]["signed_total"])
        self.assertEqual(
            [p["base_amount"] for p in result["trace"][0]["components"]], ORACLE["E"]["signed_parts"]
        )

    def test_loan_direction_owner_asset_and_partial_economic_visibility(self):
        expected = ORACLE["H"]
        self.movement("100", "owner_equity")
        self.movement("-50", "asset_purchase")
        self.movement("300", "loan_principal", loan_id=self.loan()["id"])
        self.movement("-80", "loan_principal", loan_id=self.loan(direction="lent")["id"])
        self.movement("7", "nonoperating_cash")
        self.classify(
            self.create_tx("40"),
            [self.component(1, "30", "operating_revenue"), self.component(2, "10", "unclassified")],
        )
        result = self.report(self.a)
        flows = result["base_flow"]
        self.assertEqual(flows["net"], expected["net"])
        self.assertEqual(flows["nature"]["financing"], expected["financing"])
        self.assertEqual(flows["nature"]["investing"], expected["asset"])
        self.assertEqual(flows["nature"]["nonoperating"], expected["manual_nonoperating"])
        self.assertEqual(flows["nature"]["unresolved"], expected["unclassified"])
        self.assertIn("UNCLASSIFIED", result["issues"])
        self.assertEqual(flows["operating_known"]["revenue"], expected["known_revenue"])
        self.assertEqual(flows["operating_known"]["margin_percent"], expected["margin"])

    def test_unlinked_labels_and_impossible_direction_are_not_economic_facts(self):
        self.movement("-3", "loan_principal")
        self.movement("-2", "refund_revenue")
        self.movement("3", "refund_expense")
        self.movement("-10", "operating_revenue")
        result = self.report(self.a)
        self.assertTrue(
            {"LOAN_UNRESOLVED", "REFUND_UNRESOLVED", "UNSUPPORTED_CLASSIFICATION"}
            <= set(result["issues"])
        )
        self.assertEqual(result["base_flow"]["nature"]["unresolved"], "-12.00")
        self.assertIsNone(result["base_flow"]["operating_known"]["revenue"])

    def test_linked_refund_uses_its_own_period(self):
        first = self.movement("20", "operating_revenue")
        refund = self.movement("-20", "refund_revenue", day="02")
        self.register("refunds", self.refund_body(first, refund))
        day = datetime(2024, 4, 2, tzinfo=UTC)
        earlier = self.report(self.a, end=day)["base_flow"]["operating_known"]
        later = self.report(self.a, start=day)["base_flow"]["operating_known"]
        both = self.report(self.a)["base_flow"]["operating_known"]
        self.assertEqual(earlier["revenue"], "20.00")
        self.assertEqual(later["revenue"], ORACLE["H"]["later_refund"])
        self.assertEqual(both["revenue"], ORACLE["H"]["zero_revenue"])
        self.assertIsNone(later["margin_percent"])
        self.assertIsNone(both["margin_percent"])

    def test_all_fx_missing_is_null_and_negative_cash_is_not_clamped(self):
        eur = self.create(currency="EUR", opening_balance="0")
        self.movement("-10", "operating_expense", eur)
        result = self.report(eur)
        self.assertEqual(result["native"]["EUR"]["closing"], ORACLE["H"]["negative_closing"])
        self.assertEqual(result["base_flow"]["net"], ORACLE["H"]["none_valued"])
        self.assertEqual(result["base_flow"]["missing_count"], 1)
        self.assertIsNone(result["base_flow"]["operating_known"]["surplus"])
        self.assertIn("FX_MISSING", result["trace"][0]["issues"])

    def test_aggregates_larger_than_single_fact_and_no_pending_cash(self):
        for _ in range(2):
            self.movement("9999999999999999.99", "operating_revenue")
        account = FinancialAccount.objects.get(pk=self.a["id"])
        source = TransactionSource.objects.create(
            organization=self.org,
            account=account,
            currency=account.currency,
            original_amount=Decimal(7),
            event_id=uuid4(),
            fingerprint="c" * 64,
            payload_digest="a" * 64,
            author=self.owner,
        )
        pending = Transaction.objects.create(
            organization=self.org,
            account=account,
            currency=account.currency,
            amount=7,
            source=source,
            status="pending",
            effective_at=START,
            description="Pending synthetic receipt",
        )
        TransactionClassification.objects.create(
            organization=self.org,
            transaction=pending,
            amount=7,
            revision=1,
            component_no=1,
            kind="unclassified",
            author=self.owner,
        )
        with localcontext() as ctx:
            ctx.prec = 10
            result = self.report(self.a)
        self.assertEqual(result["base_flow"]["net"], ORACLE["H"]["large"])
        self.assertEqual(result["base_flow"]["known_count"], 2)
        self.assertEqual(result["trace_count"], 2)

    def test_compensation_dated_separately_not_inferred_revenue(self):
        expected = ORACLE["H"]
        eur = self.create(currency="EUR", opening_balance="0")
        fx.ingest(prior_fx.quote())
        row = self.movement("100", "operating_revenue", eur)
        today = timezone.now().date()
        fx.ingest(prior_fx.Quote("EUR", "USD", today, today, "1.20", "DEMO", "reversal-date", "e" * 64))
        before = timezone.now()
        self.must(
            self.post(
                self.tx + "/" + row["id"] + "/void",
                {"reason": "Reversed duplicate synthetic receipt."},
                rev=row["revision"],
            )
        )
        after = timezone.now()
        early = self.report(eur, end=before)
        late = self.report(eur, start=before, end=after)
        both = self.report(eur, end=after)
        self.assertEqual(early["base_flow"]["net"], expected["earlier_flow"])
        self.assertEqual(late["base_flow"]["net"], expected["reversal_day_flow"])
        self.assertEqual(both["base_flow"]["net"], expected["both_days"])
        self.assertEqual(both["native"]["EUR"]["closing"], "0.00")
        self.assertIn("COMPENSATION_UNRESOLVED", both["issues"])
        self.assertFalse(both["base_flow"]["operating_known"]["complete"])
        self.assertIsNone(late["base_flow"]["operating_known"]["revenue"])

    def test_midperiod_stock_is_separate_from_opening_and_income(self):
        mid = self.create(opening_on="2024-04-15", opening_balance="30")
        late = self.create(opening_on="2024-05-01", opening_balance="900")
        self.movement("8", "operating_revenue", mid, day="15")
        result = self.report(self.a, mid, late)
        self.subset(
            result["native"]["USD"],
            {"opening": "1000.00", "stock_entered": "30.00", "closing": "1038.00", "net": "8.00"},
        )
        rows = {r["account_id"]: r for r in result["accounts"]}
        self.assertIsNone(rows[late["id"]]["applicable_from"])
        self.assertNotIn("issues", rows[late["id"]])
        self.assertTrue(rows[mid["id"]]["opened_during_period"])
        self.assertEqual(rows[mid["id"]]["applicable_from"], "2024-04-15T00:00:00+00:00")

    def test_scope_bound_evidence_paging_and_no_arbitrary_known_at(self):
        for amount in ("1", "2", "3"):
            self.movement(amount, "operating_revenue")
        first = self.report(self.a, limit=1)
        second = self.report(self.a, limit=2, cursor=first["next_cursor"])
        self.assertEqual(first["fingerprint"], second["fingerprint"])
        self.assertEqual(len({t["transaction_id"] for t in first["trace"] + second["trace"]}), 3)
        self.assertIsNone(second["next_cursor"])
        self.assertEqual(second["base_flow"]["net"], "6.00")
        with self.assertRaises(ValidationError):
            self.report(self.a, known_at=timezone.now())
        with self.assertRaises(ValidationError):
            self.report(self.a, self.a)
        with self.assertRaises(NotFound):
            engine.read(self.other, self.org.pk, account_ids=[self.a["id"]], start=START, end=END)
        self.movement("5", "owner_equity")
        with self.assertRaises(Stale):
            self.report(self.a, cursor=first["next_cursor"])

    def test_cross_commitment_actual_and_reporting_quotes_remain_separate(self):
        expected = ORACLE["G"]
        eur = self.create(currency="EUR", opening_balance="0")
        fx.ingest(prior_fx.quote(rate="1.13"))
        row = self.movement("100", "operating_revenue", eur)
        ob = self.commitment("110")
        self.link_payment(
            ob,
            row,
            "100",
            obligation_amount="110",
            actual_rate="1.10",
            execution_reason="Actual synthetic conversion checked",
            execution_reference="independent-pair",
            execution_on="2024-04-01",
        )
        result = self.report(eur)
        self.assertEqual(result["base_flow"]["net"], expected["cross_base_flow"])
        settlement = next(e for e in result["trace"] if e["type"] == "settlement")
        self.assertEqual(settlement["native_amount"], expected["cross_native"])
        self.assertEqual(settlement["obligation_amount"], expected["cross_settled"])
        self.assertEqual(Decimal(settlement["obligation_per_native"]), Decimal("1.10"))
        self.assertEqual(
            (settlement["native_currency"], settlement["obligation_currency"]), ("EUR", "USD")
        )


class ImportedReading(Reading):
    """Real worker/ledger fixtures shared by current and historical report tests."""

    upload = prior_import.StatementFlows.upload
    worker = prior_import.StatementFlows.worker
    call = prior_import.StatementFlows.call
    preview = prior_import.StatementFlows.preview
    approval = prior_import.StatementFlows.approval
    post_rows = prior_import.StatementFlows.post_rows

    def setUp(self):
        super().setUp()
        self.account = self.a
        self.root = self.prefix + "/imports"
        store = {}
        for patcher in (
            patch.dict(
                os.environ, {"FINORA_STATEMENT_KEY": base64.b64encode(secrets.token_bytes(32)).decode()}
            ),
            patch("apps.ingestion.services.storage.put", side_effect=lambda k, v: store.update({k: v})),
            patch("apps.ingestion.services.storage.get", side_effect=store.__getitem__),
            patch("apps.ingestion.tasks.dispatch"),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)


class CanonicalStatement(ImportedReading, TransactionTestCase):
    def test_full_bank_to_engine_known_incomplete_full_and_negative_variance(self):
        expected = ORACLE["canonical"]
        cash = self.create(type="cash", name="Cash", opening_balance="0")
        batch = self.post_rows(self.preview())
        for state in ("posted", "skipped", "invalid"):
            self.assertEqual(
                ImportOutcome.objects.filter(record__batch=batch, result=state).count(), expected[state]
            )
        rows = list(
            Transaction.objects.filter(source__import_record__batch=batch).order_by(
                "source__import_record__coordinate"
            )
        )
        self.assertEqual(len(rows), 7)
        loan = self.loan()

        def item(i, *components):
            detail = self.tx_info({"id": str(rows[i].pk)})
            return self.classify(
                detail,
                [
                    self.component(n, value, kind, **options)
                    for n, (value, kind, options) in enumerate(components, start=1)
                ],
            )

        sale = item(0, ("200", "operating_revenue", {}))
        supply = item(1, ("-80", "operating_expense", {}))
        item(2, ("300", "loan_principal", {"loan_id": loan["id"]}))
        out = item(3, ("-100", "transfer", {}))
        item(4, ("-50", "loan_principal", {"loan_id": loan["id"]}), ("-5", "operating_expense", {}))
        buyer = item(5, ("-20", "refund_revenue", {}))
        vendor = item(6, ("10", "refund_expense", {}))
        refund = self.register("refunds", self.refund_body(sale, buyer))
        self.register("refunds", self.refund_body(supply, vendor, "supplier"))
        incoming = self.movement("100", "transfer", cash, day="02")
        transfer = self.link(out, incoming)
        self.assertEqual(self.loan_info(loan)["principal_outstanding"], expected["loan_principal"])
        self.assertEqual(Transaction.objects.count(), 8)

        unknown = self.pin(self.a, expected["observed"])
        self.assertEqual(unknown["variance"], expected["matched_variance"])
        self.assertEqual(unknown["status"], expected["unknown_coverage"])
        self.assertIn("INVALID_ROWS", unknown["reason_codes"])
        unknown_view = self.report(self.a, cash)
        self.assertEqual(unknown_view["status"], "incomplete")
        self.assertIn("SOURCE_GAP", unknown_view["issues"])
        self.assertIsNone(unknown_view["base_flow"]["operating_known"]["margin_percent"])
        self.subset(unknown_view["native"]["USD"], expected["group"])
        with self.assertRaises(Conflict):
            self.confirm(unknown)

        self.attest(self.a, batch=batch)
        self.attest(cash)
        saved_bank = self.pin(self.a, expected["observed"], snapshot_id=unknown["snapshot_id"])
        reviewed_bank = self.confirm(saved_bank)
        reviewed_cash = self.confirm(self.pin(cash, expected["cash"]["closing"]))
        self.assertEqual(reviewed_bank["status"], expected["reviewed"])
        self.assertEqual(reviewed_cash["status"], expected["reviewed"])
        full = self.report(self.a, cash)
        self.assertEqual(full["issues"], [])
        self.assertEqual(full["status"], "complete")
        self.assertEqual(full["trace_count"], 8)
        self.assertEqual(sum("import" in e for e in full["trace"]), 7)
        self.assertEqual(
            {t["import"]["precision"] for t in full["trace"] if "import" in t}, {"date_only"}
        )
        accounts = {r["account_id"]: r for r in full["accounts"]}
        self.subset(accounts[self.a["id"]], expected["bank"])
        self.subset(accounts[cash["id"]], expected["cash"])
        self.subset(full["native"]["USD"], expected["group"])
        self.assertEqual(full["base_flow"]["external_known"], expected["external"])
        self.subset(
            full["base_flow"]["nature"],
            {k: expected[k] for k in ("operating", "financing", "transfer")},
        )
        self.subset(
            full["base_flow"]["operating_known"],
            {k: expected[k] for k in ("revenue", "expense", "surplus", "margin_percent")},
        )
        self.assertTrue(full["base_flow"]["operating_known"]["complete"])
        self.assertEqual(Transaction.objects.count(), 8)
        pin = [reviewed_bank["id"]]
        frozen = self.report(self.a, check_ids=pin)
        self.assertEqual(frozen["status"], "complete")
        self.assertEqual(
            frozen["base_flow"]["operating_known"]["margin_percent"], expected["margin_percent"]
        )
        with self.assertRaises(Conflict):
            self.report(self.a, cash, check_ids=pin + [reviewed_cash["id"]])

        # Versioned alternative observation, same economic cutoff; does not
        # overwrite the independently matched/approved branch or invent cash.
        lower = self.pin(
            self.a, expected["lower_observed"], corrects_snapshot_id=reviewed_bank["snapshot_id"]
        )
        self.assertEqual(lower["variance"], expected["lower_variance"])
        self.assertEqual(lower["status"], "unreconciled")
        lower_view = self.report(self.a, cash)
        self.assertEqual(lower_view["status"], "unreconciled")
        self.assertIsNone(lower_view["base_flow"]["operating_known"]["margin_percent"])
        self.assertEqual(Transaction.objects.count(), 8)
        self.must(self.corr("transfers", transfer, {"reason": "Re-examine source leg."}), 200)
        self.must(self.corr("refunds", refund, {"reason": "Re-examine refund origin."}), 200)
        current = self.report(self.a)
        self.assertTrue({"REFUND_UNRESOLVED", "TRANSFER_UNMATCHED"} <= set(current["issues"]))
        self.assertEqual(self.report(self.a, check_ids=pin), frozen)
        self.assertEqual(self.report(self.a, check_ids=[unknown["id"]])["status"], "incomplete")


@override_settings(FX_FIXTURE_MODE=True)
class EvidenceBackedFlows(Reading, TestCase):
    def test_native_match_stays_exact_through_successive_fx_and_classification_corrections(self):
        expected = ORACLE["E"]
        eur = self.create(currency="EUR", opening_balance="0")
        fx.ingest(prior_fx.quote())
        first = self.movement("100", "operating_revenue", eur)
        second = self.movement("20", "operating_revenue", eur, day="02")
        self.attest(eur)
        reviewed = self.confirm(self.pin(eur, "120"))
        pin = [reviewed["id"]]
        original = self.report(eur, check_ids=pin)
        self.assertEqual(original["status"], "incomplete")
        self.assertEqual(original["issues"], ["FX_MISSING"])
        self.assertTrue(original["native"]["EUR"]["reconciliation_complete"])
        self.assertEqual(original["native"]["EUR"]["closing"], expected["native"])
        self.assertEqual(original["base_flow"]["net"], expected["known_flow"])
        self.assertEqual(original["base_flow"]["missing_count"], expected["missing_count"])
        self.assertIsNone(original["native"]["EUR"]["operating_known"]["margin_percent"])
        self.assertIsNone(original["base_flow"]["operating_known"]["margin_percent"])
        missing = next(f for f in original["trace"] if f["transaction_id"] == second["id"])
        self.assertEqual(missing["base_amount"], expected["second_old"])
        self.assertEqual(missing["valuation"]["kind"], "missing")
        self.assertEqual(original["scope"]["known_at"], reviewed["known_at"])
        self.assertEqual(
            original,
            self.report(eur, check_ids=pin, known_at=datetime.fromisoformat(reviewed["known_at"])),
        )
        with self.assertRaises(Conflict):
            self.report(eur, check_ids=pin, known_at=timezone.now())
        self.must(self.changefx(second, "1.20"))
        updated = self.report(eur)
        self.assertEqual(updated["base_flow"]["net"], expected["new_flow"])
        self.assertEqual(updated["base_flow"]["missing_count"], 0)
        self.assertTrue(updated["native"]["EUR"]["reconciliation_complete"])
        self.assertIn("REPORT_EVIDENCE_CHANGED", updated["issues"])
        self.assertEqual(
            ExchangeRateSnapshot.objects.get(pk=missing["valuation"]["id"]).base_amount, None
        )
        self.classify(self.tx_info(first), [self.component(1, "100", "owner_equity")])
        current = self.report(eur)
        self.assertEqual(current["base_flow"]["operating_known"]["revenue"], expected["second_new"])
        self.assertEqual(current["base_flow"]["nature"]["financing"], expected["known_flow"])
        self.movement("1", "owner_equity", eur)
        self.assertIn("STALE_EVIDENCE", self.report(eur)["issues"])
        self.assertEqual(self.report(eur, check_ids=pin), original)

    def test_settlements_and_releases_are_pinned_context_not_new_cash(self):
        expected = ORACLE["G"]
        ob = self.commitment("120")
        first = self.movement("40", "operating_revenue")
        second = self.movement("50", "operating_revenue")
        before = self.report(self.a)
        self.link_payment(ob, first, "40")
        s = self.link_payment(ob, second, "50")["settlement"]
        self.assertEqual(self.details(ob)["outstanding_amount"], expected["first_outstanding"])
        self.attest(self.a)
        reviewed = self.confirm(self.pin(self.a, "1090"))
        pin = [reviewed["id"]]
        frozen = self.report(self.a, check_ids=pin)
        self.assertEqual(frozen["status"], "complete")
        self.assertEqual(frozen["base_flow"]["net"], before["base_flow"]["net"])
        self.assertEqual(frozen["base_flow"]["operating_known"]["revenue"], expected["first_settled"])
        self.assertEqual(frozen["native"]["USD"]["closing"], expected["first_cash"])
        self.assertEqual(sum(r["type"] == "settlement" for r in frozen["trace"]), 2)
        self.release_payment(ob, second, s)
        released = self.report(self.a)
        self.assertEqual(released["native"]["USD"]["closing"], expected["first_cash"])
        self.assertEqual(sum(bool(r.get("release_id")) for r in released["trace"]), 1)
        self.assertTrue(released["native"]["USD"]["reconciliation_complete"])
        self.assertIn("REPORT_EVIDENCE_CHANGED", released["issues"])
        self.link_payment(ob, second, "50")
        last = self.movement("30", "operating_revenue", day="02")
        self.link_payment(ob, last, "30")
        self.assertEqual(self.details(ob)["outstanding_amount"], expected["full_outstanding"])
        current = self.report(self.a)
        self.assertIn("STALE_EVIDENCE", current["issues"])
        self.assertEqual(current["native"]["USD"]["closing"], expected["full_cash"])
        self.assertEqual(current["base_flow"]["known_count"], 3)
        self.assertEqual(self.report(self.a, check_ids=pin), frozen)

    def test_verified_processor_observations_and_positive_zero(self):
        processor = self.create(type="processor", opening_balance="0")
        self.movement("100", "operating_revenue", processor)
        self.movement("-3", "operating_expense", processor)
        self.link(self.movement("-97", "transfer", processor), self.movement("97", "transfer"))
        for account, observed in ((self.a, "1097"), (processor, "0")):
            self.attest(account)
            saved = self.confirm(self.pin(account, observed))
            self.assertEqual(saved["variance"], "0.00")
        result = self.report(self.a, processor)
        self.assertEqual(result["status"], "complete")
        self.assertEqual(result["base_flow"]["operating_known"]["surplus"], ORACLE["D"]["surplus"])
        self.assertEqual(result["base_flow"]["operating_known"]["margin_percent"], "97.00")

    def test_approved_zero_and_negative_revenue_never_produce_a_percentage(self):
        for original_day, expected_revenue in (
            ("2024-04-01T00:00:00Z", "0.00"),
            ("2024-03-31T00:00:00Z", "-20.00"),
        ):
            account = self.create(opening_balance="0")
            original = self.classify(
                self.create_tx("20", account_id=account["id"], effective_at=original_day),
                [self.component(1, "20", "operating_revenue")],
            )
            refund = self.movement("-20", "refund_revenue", account, day="02")
            self.register("refunds", self.refund_body(original, refund))
            self.attest(account)
            self.confirm(self.pin(account, "0"))
            report = self.report(account)
            self.assertEqual(report["status"], "complete")
            self.assertEqual(report["base_flow"]["operating_known"]["revenue"], expected_revenue)
            self.assertIsNone(report["base_flow"]["operating_known"]["margin_percent"])

    def test_paired_transfer_across_opening_date_and_unrelated_missing_fx_are_independent(self):
        mid = self.create(opening_on="2024-04-15", opening_balance="0")
        eur = self.create(currency="EUR", opening_balance="0")
        self.link(
            self.movement("-10", "transfer", day="14"), self.movement("10", "transfer", mid, day="15")
        )
        self.movement("20", "operating_revenue", eur, day="11")
        result = self.report(self.a, mid, eur)
        self.assertIn("FX_MISSING", result["issues"])
        self.assertEqual(result["base_flow"]["translation_effect"], "0.00")
        self.assertEqual(
            result["base_flow"]["external_known"],
            {"inflows": "0.00", "outflows": "0.00", "net": "0.00"},
        )
        both = [r["transfer"]["both_legs_in_scope"] for r in result["trace"] if "transfer" in r]
        self.assertEqual(both, [True, True])

    def test_no_applicable_stock_and_authorized_actor_bound_cursors(self):
        late = self.create(opening_on="2024-05-01", opening_balance="100")
        empty = self.report(late)
        self.assertEqual(empty["issues"], ["NO_APPLICABLE_ACCOUNT"])
        self.assertEqual(empty["native"], {})
        self.assertIsNone(empty["base_flow"])
        self.movement("3", "operating_revenue")
        self.movement("4", "operating_revenue")
        result = self.report(self.a, limit=1)
        with self.assertRaises(ValidationError):
            engine.read(
                self.viewer,
                self.org.pk,
                account_ids=[self.a["id"]],
                start=START,
                end=END,
                cursor=result["next_cursor"],
            )
        viewer = engine.read(self.viewer, self.org.pk, account_ids=[self.a["id"]], start=START, end=END)
        self.assertEqual(viewer["fingerprint"], result["fingerprint"])
