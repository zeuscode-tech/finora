"""Independent persisted numerical and lock-order checks for the finished core.

The literals live in the independent fixture. Real POSTs create/void movements
and exercise the same import worker, guards, review, ledger and lineage used in
the app. Only blob/broker transport is local here, never financial results.
"""

import base64
from datetime import datetime, timedelta
from decimal import Decimal
import json
import os
from pathlib import Path
import secrets
from unittest.mock import patch
from uuid import uuid4

from django.test import TransactionTestCase
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from apps.finance import obligations, reconciliation as rec, rec_coverage as claims, services as postings
from apps.finance.models import ObligationEvent, Reconciliation, ReconciliationEvidence
from apps.fx import services as fx
from apps.fx.models import ExchangeRateSnapshot
from apps.ingestion import retention, tasks
from apps.ingestion.models import ImportJob, ImportOutcome, ImportRaw, Transaction
from tests import test_obligation_oracle as prior, test_statement_import as statements

ORACLE = json.loads(
    (Path(__file__).resolve().parents[2] / "tests/fixtures/stage-05-7-reconciliation-oracle.json").read_text()
)


def tag(value):
    return f'"{value["fingerprint"]}"'


def scope(account, start="2024-04-01", end="2024-05-01"):
    return {"account_id": account["id"], "period_start": start, "period_end": end}


class NativeChecks:
    def prepare(self, query, observed=None):
        seen = rec.preview(self.owner, self.org.pk, query)
        data = {**query, "observed_closing": observed}
        if observed is not None:
            data.update(boundary_claim="before_exclusive_end", reason="Synthetic manual closing reference")
            if seen["snapshot_candidates"]:
                data["snapshot_id"] = seen["snapshot_candidates"][0]["id"]
        return lambda: rec.create(self.owner, self.org.pk, data, str(uuid4()), uuid4(), etag=tag(seen))

    def save_check(self, query, observed=None):
        saved = self.prepare(query, observed)()
        self.assert_saved(saved)
        return saved

    def assert_saved(self, saved):
        row = Reconciliation.objects.get(pk=saved["id"])
        self.assertEqual(row.fingerprint, saved["fingerprint"])
        self.assertTrue(rec.verify(row))
        return row

    def confirm(self, saved):
        return rec.review(self.owner, self.org.pk, saved["id"], {"reason": "Checked the scoped source"},
                          str(uuid4()), uuid4(), etag=tag(saved))

    def attest(self, query, *, batch=None):
        before = claims.coverage(self.owner, self.org.pk, query)
        data = dict(query, source_type="statement" if batch else "manual",
                    source_reference="Synthetic account journal",
                    reason="Independently reviewed all entries in this interval")
        if batch:
            data["batch_id"] = str(batch.pk)
        return claims.declare(self.owner, self.org.pk, data, str(uuid4()), uuid4(), tag(before))

    def state(self, saved):
        return rec.detail(self.owner, self.org.pk, saved["id"])


class Numerical(NativeChecks, prior.Contract, TransactionTestCase):
    def test_a_observation_zero_is_not_unknown_and_later_compensation_only_counts_once(self):
        a = ORACLE["A"]
        t = self.create_tx(a["inflows"])
        self.create_tx("-" + a["outflows"])
        missing = self.save_check(scope(self.a, end="2024-04-29"))
        self.assertIsNone(missing["observed_closing"])
        self.assertIs(missing["variance"], a["missing_variance"])
        zero = self.save_check(scope(self.a, end="2024-04-30"), "0.00")
        self.assertEqual((zero["observed_closing"], zero["variance"]), ("0.00", a["zero_variance"]))
        before = self.save_check(scope(self.a), a["observed"])
        self.assertEqual((before["opening"], before["inflows"], before["outflows"],
                          before["expected_closing"], before["variance"], before["status"]),
                         (a["opening"], a["inflows"], a["outflows"], a["closing"], a["variance"], "unreconciled"))
        self.assertEqual(Transaction.objects.count(), 2)
        self.must(self.post(self.tx + "/" + t["id"] + "/void", {"reason": "Reviewed reversal"}, rev=t["revision"]))
        reversal = Transaction.objects.get(reverses_id=t["id"])
        cut = reversal.effective_at
        earlier = self.save_check(scope(self.a, end=cut.isoformat()))
        later_query = scope(self.a, end=(cut + timedelta(microseconds=1)).isoformat())
        later = self.save_check(later_query)
        self.assertEqual((earlier["expected_closing"], later["expected_closing"]), (a["closing"], a["reversed_closing"]))
        # Legacy inclusive cutoff still sees the movement at the exact instant.
        self.assertEqual(self.balance(as_of=cut.isoformat())["amount"], a["reversed_closing"])
        self.create_tx(a["backdated"], effective_at="2024-04-18T12:00:00Z")
        self.assertTrue(self.state(before)["stale"])
        self.assertEqual(self.state(before)["expected_closing"], a["closing"])
        self.assertEqual(self.state(later)["expected_closing"], a["reversed_closing"])
        self.assertEqual(rec.preview(self.owner, self.org.pk, scope(self.a))["expected_closing"],
                         a["before_compensation_reconstructed"])
        self.assertEqual(rec.preview(self.owner, self.org.pk, later_query)["expected_closing"],
                         a["later_reconstructed"])
        self.assert_saved(before)
        self.assert_saved(later)
        self.assertEqual(Transaction.objects.count(), 4)

    def test_b_adjacent_midnights_across_dst_and_timezone_edit_preserve_saved_knowledge(self):
        b = ORACLE["B"]
        self.org.timezone = b["timezone"]
        self.org.save(update_fields=["timezone"])
        bank = self.create(name="Synthetic New York", opening_on="2024-03-01")
        for when, amount in (
            ("2024-03-10T04:59:59.999999Z", b["before"]), (b["start_utc"], b["at_start"]),
            ("2024-03-11T03:59:59.999999Z", b["just_before_end"]),
            (b["end_utc"], b["at_end"]), ("2024-03-11T04:00:00.000001Z", b["after_end"]),
        ):
            self.create_tx(amount, account_id=bank["id"], effective_at=when)
        first = self.save_check(scope(bank, b["from"], b["to_exclusive"]))
        second = self.save_check(scope(bank, b["to_exclusive"], "2024-03-12"))
        self.assertEqual((first["opening"], first["expected_closing"]), (b["opening"], b["closing"]))
        self.assertEqual((second["opening"], second["expected_closing"]), (b["next_opening"], b["next_closing"]))
        row = self.assert_saved(first)
        self.assertEqual((row.period_start, row.period_end),
                         (datetime.fromisoformat(b["start_utc"]), datetime.fromisoformat(b["end_utc"])))
        self.assertEqual(row.period_end - row.period_start, timedelta(hours=23))
        self.assertEqual(row.posting_count, 2)
        self.assertEqual(self.assert_saved(second).posting_count, 2)
        # Legacy inclusive at start includes +10. At end it already includes the
        # next day's +5: neither changes the period arithmetic above.
        self.assertEqual(self.balance(bank["id"], as_of=b["start_utc"])["amount"], "1017.00")
        self.assertEqual(self.balance(bank["id"], as_of=b["end_utc"])["amount"], "1019.00")
        for raw in ("2024-03-10T02:30:00", "2024-11-03T01:30:00"):
            with self.assertRaises(ValidationError):
                rec.preview(self.owner, self.org.pk, scope(bank, raw, "2024-11-05"))
        self.org.timezone = "Asia/Bishkek"
        self.org.save(update_fields=["timezone"])
        self.assertEqual(self.assert_saved(first).timezone_name, b["timezone"])
        self.assertTrue(self.state(first)["stale"])
        self.assertEqual(self.state(first)["expected_closing"], b["closing"])

    def test_b_partial_opening_period_and_locally_ambiguous_midnight_are_not_assumed(self):
        bank = self.create(name="Mid-month opening", opening_on="2024-04-16")
        with self.assertRaises(ValidationError):
            rec.preview(self.owner, self.org.pk, scope(bank))
        self.assertEqual(self.save_check(scope(bank, "2024-04-16"))["opening"], "1000.00")
        self.org.timezone = "America/Havana"
        self.org.save(update_fields=["timezone"])
        # Havana's spring transition skips midnight; its autumn transition folds it.
        for day in ("2024-03-10", "2024-11-03"):
            with self.assertRaises(ValidationError):
                rec.preview(self.owner, self.org.pk, scope(self.a, day, "2024-12-01"))

    def test_c_no_activity_still_needs_operator_coverage_and_explicit_review(self):
        c = ORACLE["C"]
        query = scope(self.a)
        unknown = self.save_check(query, c["zero_activity"])
        self.assertEqual((unknown["variance"], unknown["coverage"], unknown["status"]),
                         ("0.00", "not_assessed", c["matched_without_evidence"]))
        for left, right in (
            ("2024-04-01", "2024-04-07"), ("2024-04-04", c["gap"][0]),
            (c["gap"][1], "2024-04-15"), ("2024-04-15", "2024-05-01"),
        ):
            self.attest(scope(self.a, left, right))
        partial = claims.coverage(self.owner, self.org.pk, query)
        self.assertEqual((partial["state"], partial["gap_count"], partial["declaration_count"]), ("partial", 1, 4))
        self.assertEqual([partial["gaps"][0][k][:10] for k in ("period_start", "period_end")], c["gap"])
        self.attest(scope(self.a, *c["gap"]))
        self.assertTrue(self.state(unknown)["stale"])
        self.assert_saved(unknown)
        complete = self.save_check(query, c["zero_activity"])
        self.assertEqual((complete["coverage"], complete["status"]), ("attested", "incomplete"))
        signed = self.confirm(complete)
        self.assertEqual(signed["status"], "reconciled")
        self.assertEqual(self.assert_saved(signed).previous_id, self.assert_saved(complete).pk)
        self.assertFalse(Transaction.objects.exists())


class OrderedReview(NativeChecks, prior.ConfirmedLockOrder):
    """The first lane holds the real organization lock before the other queues."""

    def compete(self, observed, mutation, review_first, *, native_change=False):
        def review():
            return self.confirm(observed)

        def edit():
            mutation()
            return "committed"

        if review_first:
            result, edited = self.run_in_order(review, edit)
            self.assertIsInstance(result, dict)
            self.assertEqual(result["status"], "reconciled")
            self.assert_saved(result)
            latest = result
        else:
            edited, result = self.run_in_order(edit, review)
            self.assertEqual(result, 412)
            latest = observed
        self.assertEqual(edited, "committed")
        self.assert_saved(observed)
        self.assertEqual(
            Reconciliation.objects.filter(account_id=observed["account_id"], operation="review").count(),
            int(review_first),
        )
        view = self.state(latest)
        self.assertEqual((view["stale"], view["report_stale"]), (native_change, True))
        self.assertEqual(view["expected_closing"], observed["expected_closing"])


class ReportRaces(OrderedReview, prior.Contract, TransactionTestCase):
    def test_classification_vs_review_both_commit_orders(self):
        for first in (True, False):
            with self.subTest(review_first=first):
                account = self.create(name=f"Class revision {first}", opening_balance="0")
                tx = self.create_tx("10.00", account_id=account["id"])
                query = scope(account)
                self.attest(query)
                check = self.save_check(query, "10.00")

                def edit():
                    postings.classify(
                        self.editor, self.org.pk, tx["id"],
                        {"expected_revision": 1, "reason": "Reviewed classification",
                         "allocations": [self.component(1, "10.00", "operating_revenue")]},
                        '"1"', str(uuid4()), uuid4(),
                    )

                self.compete(check, edit, first)
                pin = ReconciliationEvidence.objects.get(reconciliation_id=check["id"], kind="posting")
                self.assertEqual((pin.classification_revision, pin.transaction.current_revision), (1, 2))
                self.assertEqual(self.balance(account["id"])["amount"], "10.00")

    def test_reporting_fx_vs_native_review_both_commit_orders(self):
        for first in (True, False):
            with self.subTest(review_first=first):
                account = self.create(name=f"FX revision {first}", currency="EUR", opening_balance="0")
                tx = self.create_tx("10.00", currency="EUR", account_id=account["id"])
                query = scope(account)
                self.attest(query)
                check = self.save_check(query, "10.00")

                def edit():
                    fx.correct(
                        self.owner, self.org.pk,
                        {"transaction_id": tx["id"], "rate": "1.20", "rate_on": "2024-04-01",
                         "reason": "Reviewed reporting quotation"},
                        str(uuid4()), tx["valuation"]["etag"], uuid4(), manual=True,
                    )

                self.compete(check, edit, first)
                pin = ReconciliationEvidence.objects.get(reconciliation_id=check["id"], kind="posting")
                self.assertEqual((pin.fx_snapshot.kind, pin.fx_snapshot.revision), ("missing", 1))
                self.assertEqual(ExchangeRateSnapshot.objects.get(supersedes=pin.fx_snapshot).base_amount,
                                 Decimal("12.00"))
                self.assertEqual(self.balance(account["id"])["amount"], "10.00")

    def test_settlement_release_vs_review_both_commit_orders(self):
        for first in (True, False):
            with self.subTest(review_first=first):
                account = self.create(name=f"Release {first}", opening_balance="0")
                tx = self.movement("10.00", "operating_revenue", account)
                obligation = self.commitment("10.00")
                linked = self.link_payment(obligation, tx, "10.00")["settlement"]
                query = scope(account)
                self.attest(query)
                check = self.save_check(query, "10.00")

                def edit():
                    obligations.release(
                        self.owner, self.org.pk, obligation["id"], linked["id"],
                        {"reason": "Reviewed release", "classification_revision": 2, "valuation_revision": 1},
                        '"2"', str(uuid4()), uuid4(),
                    )

                self.compete(check, edit, first)
                pin = ReconciliationEvidence.objects.get(reconciliation_id=check["id"], kind="posting")
                self.assertEqual(pin.details["relationship_event_count"], 1)
                self.assertEqual(self.details(obligation)["settled_amount"], "0.00")
                self.assertEqual(Transaction.objects.filter(account_id=account["id"]).count(), 1)
                self.assertEqual(self.balance(account["id"])["amount"], "10.00")


class ImportReviews(OrderedReview, prior.Contract, TransactionTestCase):
    # Reuse helpers, never inherit or rediscover the old suites' test cases.
    upload = statements.StatementFlows.upload
    worker = statements.StatementFlows.worker
    call = statements.StatementFlows.call
    preview = statements.StatementFlows.preview
    approval = statements.StatementFlows.approval
    post_rows = statements.StatementFlows.post_rows

    def setUp(self):
        super().setUp()
        self.root, self.account = self.prefix + "/imports", self.a
        objects = {}
        for local in (
            patch.dict(os.environ, FINORA_STATEMENT_KEY=base64.b64encode(secrets.token_bytes(32)).decode()),
            patch("apps.ingestion.services.storage.put", side_effect=objects.__setitem__),
            patch("apps.ingestion.services.storage.get", side_effect=objects.__getitem__),
            patch("apps.ingestion.services.storage.delete", side_effect=lambda k: objects.pop(k, None)),
            patch("apps.ingestion.tasks.dispatch"),
        ):
            local.start()
            self.addCleanup(local.stop)
        secret = secrets.token_urlsafe(32)
        self.owner.set_password(secret)
        self.owner.save(update_fields=["password"])
        self.client.force_login(self.owner)
        self.rollback = {"confirm": True, "password": secret, "reason": "Synthetic release and reversal"}

    def test_g_immutable_import_check_across_release_rollback_and_ciphertext_expiry(self):
        g = ORACLE["G"]
        older = b"2024-04-03,Synthetic outside,30,SYN-3\n"
        header = b"Date,Description,Amount,ID\n"
        original = self.post_rows(self.preview(header + older))
        b = self.post_rows(self.preview(
            header + b"2024-04-01,First,40,SYN-1\n2024-04-02,Second,50,SYN-2\n" + older
        ))
        skipped = ImportOutcome.objects.get(result="skipped")
        self.assertEqual(skipped.record.batch_id, b.pk)
        self.assertEqual(skipped.movement.source.import_record.batch_id, original.pk)
        self.assertEqual(skipped.movement.amount, Decimal(g["independent_cash"]))
        o = self.commitment(g["face"])
        links = []
        for amount in ("40.00", "50.00", g["independent_cash"]):
            row = Transaction.objects.get(account_id=self.a["id"], amount=Decimal(amount))
            t = self.classify(self.tx_info({"id": str(row.pk)}), [self.component(1, amount, "operating_revenue")])
            links.append((t, self.link_payment(o, t, amount)["settlement"]))
        self.assertEqual(self.details(o)["outstanding_amount"], g["full_outstanding"])
        self.assertEqual(self.balance()["amount"], g["full_cash"])
        query = scope(self.a)
        self.attest(query, batch=original)
        self.attest(query, batch=b)
        check = self.save_check(query, g["full_cash"])
        confirmed = self.confirm(check)
        self.assertEqual(confirmed["status"], "reconciled")
        pins = ReconciliationEvidence.objects.filter(reconciliation_id=confirmed["id"], kind="posting")
        self.assertEqual(pins.count(), 3)
        self.assertEqual({pin.details["precision"] for pin in pins}, {"date_only"})
        self.assertEqual({pin.details["import_batch_id"] for pin in pins}, {str(b.pk), str(original.pk)})
        self.assertEqual({pin.details["relationship_event_count"] for pin in pins}, {1})
        self.assertEqual(sorted(s["skipped"] for s in confirmed["coverage_summary"]["sources"]), [0, 1])

        def stored_events(decision):
            events = []
            for chunk in ReconciliationEvidence.objects.filter(reconciliation_id=decision["id"], kind="relationship"):
                for event in chunk.details["events"]:
                    self.assertEqual(event["kind"], "settlement")
                    events.append((str(chunk.transaction_id), event["id"], event["revision"], event["state"]))
            return sorted(events)

        def original_events():
            return sorted(
                (str(t), str(event), rev, kind)
                for t, event, rev, kind in ObligationEvent.objects.filter(
                    obligation_id=o["id"], settlement_id__isnull=False
                ).values_list("settlement__transaction_id", "id", "revision", "kind")
            )

        attached = original_events()
        self.assertEqual([e[3] for e in attached], ["attached"] * 3)
        self.assertEqual(stored_events(confirmed), attached)

        def version():
            return self.must(self.client.get(self.root + "/" + str(b.pk)), 200)["revision"]

        self.call(b, "rollback", self.rollback, 409, rev=version())
        self.assertFalse(Transaction.objects.filter(reverses__isnull=False).exists())
        for tx, link in links[:2]:
            self.release_payment(o, tx, link)
        self.assertEqual(self.balance()["amount"], g["full_cash"])
        self.assertTrue(self.state(confirmed)["report_stale"])
        self.call(b, "rollback", self.rollback, rev=version())
        self.assertEqual(self.worker(b).phase, "done")
        self.assertEqual(self.balance()["amount"], g["rollback_after_release"])
        self.assertEqual(self.details(o)["settled_amount"], g["independent_cash"])
        self.assertFalse(Transaction.objects.filter(reverses=skipped.movement).exists())
        self.assertEqual(sorted(Transaction.objects.filter(reverses__isnull=False).values_list("amount", flat=True)),
                         [Decimal("-50.00"), Decimal("-40.00")])
        latest = self.save_check(scope(self.a, end=timezone.now().isoformat()))
        self.assertEqual(latest["expected_closing"], g["rollback_after_release"])
        self.assertEqual(stored_events(confirmed), attached)
        self.assertEqual(stored_events(latest), original_events())
        self.assertEqual(sorted(e[3] for e in stored_events(latest)), ["attached"] * 3 + ["released"] * 2)
        # Dated compensations belong to the later period, not the frozen April cash.
        self.assertTrue(self.state(confirmed)["stale"])
        self.assertEqual(self.state(confirmed)["expected_closing"], g["full_cash"])
        self.assertEqual(rec.preview(self.owner, self.org.pk, query)["expected_closing"], g["full_cash"])
        with patch("django.utils.timezone.now", return_value=timezone.now() + timedelta(days=91)):
            self.assertEqual(retention.sweep(dry=False)["raw_rows"], 4)
        self.assertFalse(ImportRaw.objects.filter(ciphertext__isnull=False).exists())
        self.assert_saved(confirmed)
        current = claims.coverage(self.owner, self.org.pk, query)
        self.assertTrue(all(not s["raw_available"] and not s["original_available"] for s in current["sources"]))
        self.assertFalse(next(s for s in current["sources"] if s["batch_id"] == str(b.pk))["eligible"])
        self.assertEqual(len(list(pins)), 3)

    def test_backdated_import_vs_save_both_commit_orders(self):
        for save_first in (True, False):
            with self.subTest(save_first=save_first):
                a = self.create(name=f"Backdated {save_first}", opening_balance="0")
                b = self.preview(b"Date,Description,Amount,ID\n2024-04-04,Receipt,15,Imp\n", account=a["id"])
                self.call(b, "confirm", self.approval(b))
                job = ImportJob.objects.get(batch=b, verb="post")
                save = self.prepare(scope(a))

                def run():
                    tasks.execute(str(self.org.pk), str(job.pk))
                    job.refresh_from_db()
                    return job.phase

                if save_first:
                    snapshot, phase = self.run_in_order(save, run)
                    self.assertEqual((phase, job.error), ("failed", "stale_preview"))
                    self.assertEqual(snapshot["expected_closing"], "0.00")
                    self.assert_saved(snapshot)
                    self.assertTrue(self.state(snapshot)["stale"])
                    self.assertFalse(Transaction.objects.filter(account_id=a["id"]).exists())
                else:
                    self.assertEqual(self.run_in_order(run, save), ("done", 412))
                    self.assertFalse(Reconciliation.objects.filter(account_id=a["id"]).exists())
                    self.assertEqual(Transaction.objects.get(account_id=a["id"]).amount, Decimal("15.00"))
                self.assertEqual(self.balance(a["id"])["amount"], "0.00" if save_first else "15.00")

    def test_import_rollback_vs_review_both_commit_orders(self):
        for first in (True, False):
            with self.subTest(review_first=first):
                a = self.create(name=f"Rollback {first}", opening_balance="0")
                b = self.post_rows(self.preview(
                    b"Date,Description,Amount,ID\n2024-04-04,Receipt,15,Roll\n", account=a["id"]
                ))
                query = scope(a)
                self.attest(query, batch=b)
                self.call(b, "rollback", self.rollback)
                job = ImportJob.objects.get(batch=b, verb="rollback")
                check = self.save_check(query, "15.00")

                def run():
                    tasks.execute(str(self.org.pk), str(job.pk))
                    job.refresh_from_db()
                    self.assertEqual(job.phase, "done")

                self.compete(check, run, first, native_change=True)
                self.assertEqual(self.balance(a["id"])["amount"], "0.00")
                self.assertEqual(Transaction.objects.get(account_id=a["id"], reverses__isnull=False).amount,
                                 Decimal("-15.00"))
                self.assertEqual(claims.coverage(self.owner, self.org.pk, query)["state"], "partial")
