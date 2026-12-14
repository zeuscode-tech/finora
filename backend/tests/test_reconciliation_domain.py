"""Stage 05.7: literal amounts, immutable evidence and safe corrections on PostgreSQL."""

from copy import copy
from datetime import timedelta
from decimal import Decimal
from uuid import uuid4

from django.db import IntegrityError, connection, transaction
from django.test import TestCase, TransactionTestCase
from django.utils import timezone
from rest_framework.exceptions import ValidationError, NotFound

from apps.accounts import services as base
from apps.accounts.models import AccountBalanceSnapshot as Snapshot, WriteReceipt
from apps.finance import reconciliation as rec, rec_coverage as cov, services as posting
from apps.finance.models import Reconciliation as Check, ReconciliationEvidence as Pin
from apps.ingestion.models import Transaction
from tests.test_obligation_oracle import ConfirmedLockOrder
from tests.test_relationships import Cases


def key():
    return str(uuid4())


def tag(data):
    return '"' + data["fingerprint"] + '"'


class Decisions(Cases):
    def setUp(self):
        super().setUp()
        self.scope = dict(
            account_id=self.a["id"], period_start="2024-04-01", period_end="2024-05-01"
        )
        self.user_org = (self.owner, self.org.id)

    def preview(self):
        return rec.preview(*self.user_org, self.scope)

    def body(self, amount="1000", **extra):
        obs = {"observed_closing": amount} | extra
        if amount is not None or "snapshot_id" in extra:
            obs.update(
                boundary_claim="before_exclusive_end",
                reason="Manual independent test observation",
            )
        return self.scope | obs

    def save_check(self, amount="1000", **extra):
        return rec.create(
            *self.user_org,
            self.body(amount, **extra),
            key(),
            uuid4(),
            tag(self.preview()),
        )

    def attest(self):
        source = self.scope | dict(
            source_type="manual",
            source_reference="Independent cash log A",
            reason="All transactions and dates individually reviewed",
        )
        return cov.declare(
            *self.user_org,
            source,
            key(),
            uuid4(),
            tag(cov.coverage(*self.user_org, self.scope)),
        )


class NativeDecisions(Decisions, TestCase):
    def test_writer_materialization_is_local_and_rolls_back_on_failed_cas(self):
        # TestCase deliberately holds a single outer transaction/connection.
        def clean():
            with connection.cursor() as cursor:
                cursor.execute("SELECT to_regclass('pg_temp.fin57_stage') IS NULL")
                self.assertTrue(cursor.fetchone()[0])

        stale = tag(self.preview())
        self.create_tx("5.00")
        with self.assertRaises(base.Stale):
            rec.create(*self.user_org, self.body("1000"), key(), uuid4(), stale)
        clean()
        self.assertFalse(Check.objects.exists())
        self.assertFalse(Snapshot.objects.exists())
        saved = self.save_check("1005")
        clean()
        self.assertEqual(saved["posting_count"], 1)
        second = self.create(name="Separate statement")
        self.scope["account_id"] = second["id"]
        other = self.save_check(None)
        clean()
        self.assertEqual(other["posting_count"], 0)
        self.assertEqual(other["account_id"], second["id"])
        self.assertFalse(
            Pin.objects.filter(reconciliation_id=other["id"], kind="posting").exists()
        )
        self.assertTrue(all(rec.verify(row) for row in Check.objects.all()))

    def test_pins_reproduce_after_late_posting_and_classification(self):
        self.create_tx("10.02", effective_at="2024-03-31T23:59:59.999999Z")
        self.movement("200", "operating_revenue")
        self.create_tx("-80.23", effective_at="2024-04-30T23:59:59.999999Z")
        self.create_tx("120.99", effective_at="2024-05-01T00:00:00Z")
        before = Transaction.objects.count()
        r = self.save_check("1129.78")
        self.assertEqual(
            [
                r[k]
                for k in (
                    "opening",
                    "inflows",
                    "outflows",
                    "net",
                    "expected_closing",
                    "variance",
                    "posting_count",
                    "arithmetic",
                    "status",
                )
            ],
            [
                "1010.02",
                "200.00",
                "80.23",
                "119.77",
                "1129.79",
                "-0.01",
                2,
                "variance",
                "unreconciled",
            ],
        )
        self.assertEqual(Transaction.objects.count(), before)
        row = Check.objects.get(pk=r["id"])
        self.assertTrue(rec.verify(row))
        self.assertEqual(row.evidence.filter(kind="posting").count(), 3)
        self.assertEqual(
            [
                p.details["phase"]
                for p in row.evidence.filter(kind="posting").order_by("position")
            ],
            ["opening", "period", "period"],
        )
        self.create_tx("99")
        self.assertTrue(rec.verify(row))
        old = rec.detail(*self.user_org, row.id)
        self.assertTrue(old["stale"])
        self.assertEqual(old["expected_closing"], "1129.79")
        self.assertEqual(self.preview()["expected_closing"], "1228.79")
        tampered = copy(row)
        tampered.report_reasons = ["different"]
        self.assertFalse(rec.verify(tampered))

    def test_zero_unknown_and_review_are_different_operator_decisions(self):
        unknown = self.save_check(None)
        self.assertEqual(
            [
                unknown[k]
                for k in ("arithmetic", "observed_closing", "variance", "status")
            ],
            ["unknown", None, None, "incomplete"],
        )
        zero = self.save_check("0")
        self.assertEqual(
            [zero[k] for k in ("observed_closing", "variance")], ["0.00", "-1000.00"]
        )
        self.assertEqual(zero["previous_id"], unknown["id"])
        corrected = self.save_check("1000", corrects_snapshot_id=zero["snapshot_id"])
        self.assertEqual(corrected["coverage"], "not_assessed")
        self.assertEqual(corrected["status"], "incomplete")
        self.assertEqual(corrected["arithmetic"], "matched")
        self.assertEqual(corrected["snapshot_candidates"][0]["version"], 2)
        self.assertEqual(
            base.detail(*self.user_org, self.a["id"])["observed_balance"]["amount"],
            "1000.00",
        )
        with self.assertRaises(base.Conflict):
            rec.review(
                *self.user_org,
                corrected["id"],
                {"reason": "read and approve"},
                key(),
                uuid4(),
                tag(corrected),
            )
        self.attest()
        with self.assertRaises(base.Stale):
            rec.review(
                *self.user_org,
                corrected["id"],
                {"reason": "read and approve"},
                key(),
                uuid4(),
                tag(corrected),
            )
        fresh = self.save_check(None, snapshot_id=corrected["snapshot_id"])
        self.assertEqual(
            (fresh["coverage"], fresh["status"]), ("attested", "incomplete")
        )
        result = rec.review(
            *self.user_org,
            fresh["id"],
            {"reason": "independent source checked"},
            key(),
            uuid4(),
            tag(fresh),
        )
        self.assertEqual(
            (result["status"], result["reviewed"], result["stale"]),
            ("reconciled", True, False),
        )
        self.assertEqual(
            (result["previous_id"], result["snapshot_id"]),
            (fresh["id"], corrected["snapshot_id"]),
        )
        self.assertTrue(all(rec.verify(row) for row in Check.objects.all()))
        self.assertEqual(
            (Snapshot.objects.count(), Transaction.objects.count()), (2, 0)
        )
        self.assertTrue(rec.detail(*self.user_org, zero["id"])["stale"])
        self.assertFalse(rec.detail(*self.user_org, result["id"])["stale"])

    def test_versioned_correction_and_original_key_remain_bound(self):
        request, key0, etag = self.body("900"), key(), tag(self.preview())
        first = rec.create(*self.user_org, request, key0, uuid4(), etag)
        self.assertEqual(
            first, rec.create(*self.user_org, request, key0, uuid4(), etag)
        )
        with self.assertRaises(base.Conflict):
            self.save_check("901")
        with self.assertRaises(ValidationError):
            self.save_check("902", snapshot_id=first["snapshot_id"])
        second = self.save_check("999", corrects_snapshot_id=first["snapshot_id"])
        self.assertEqual(second["variance"], "-1.00")
        WriteReceipt.objects.update(expires_at=timezone.now() - timedelta(days=1))
        retry = rec.create(*self.user_org, request, key0, uuid4(), etag)
        self.assertTrue(retry["stale"])
        self.assertEqual((retry["id"], retry["variance"]), (first["id"], "-100.00"))
        with self.assertRaises(base.Conflict):
            rec.create(*self.user_org, self.body("800"), key0, uuid4(), etag)
        with self.assertRaises(base.Stale):
            rec.create(
                *self.user_org,
                self.body("800", corrects_snapshot_id=first["snapshot_id"]),
                key(),
                uuid4(),
                etag,
            )
        with self.assertRaises(ValidationError):
            self.save_check(None, snapshot_id=first["snapshot_id"])
        self.assertEqual((Check.objects.count(), Snapshot.objects.count()), (2, 2))

    def test_aggregate_larger_than_one_posting_precision_negative_and_cash_policy(self):
        for _ in range(2):
            self.create_tx("9999999999999999.99")
        check = self.save_check(None)
        self.assertEqual(
            (check["expected_closing"], check["inflows"]),
            ("20000000000000999.98", "19999999999999999.98"),
        )
        self.assertTrue(rec.verify(Check.objects.get(pk=check["id"])))
        for units, amount, excessive in [
            ("JPY", "-3", "-3.0"),
            ("KWD", "-2.123", "-2.1230"),
        ]:
            bank = self.create(
                name=f"Deficit {units}", currency=units, opening_balance=amount
            )
            self.scope["account_id"] = bank["id"]
            with self.assertRaises(ValidationError):
                self.save_check(excessive)
            result = self.save_check(amount)
            self.assertEqual(
                (result["expected_closing"], result["arithmetic"]), (amount, "matched")
            )
        cash = self.create(type="cash")
        self.scope["account_id"] = cash["id"]
        with self.assertRaises(ValidationError):
            self.save_check("-1")

    def test_only_suitable_boundary_snapshot_can_be_used(self):
        end = "2024-05-01T00:00:00Z"
        wrong = self.observe(self.a["id"], as_of=end).json()
        with self.assertRaises(ValidationError):
            self.save_check(None, snapshot_id=wrong["id"])
        foreign = self.create(name="Another bank")
        candidate = self.observe(
            foreign["id"], as_of=self.preview()["observation_cutoff"]
        ).json()
        with self.assertRaises(NotFound):
            self.save_check(None, snapshot_id=candidate["id"])
        before = self.preview()
        self.assertEqual(before["snapshot_candidates"], [])
        expected = self.observe(
            self.a["id"], as_of=before["observation_cutoff"], amount="1020"
        ).json()
        with self.assertRaises(base.Stale):
            rec.create(*self.user_org, self.body(None), key(), uuid4(), tag(before))
        p = self.preview()
        self.assertEqual(p["snapshot_candidates"][0]["id"], expected["id"])
        for bad in (
            self.body(None, snapshot_id=expected["id"])
            | {"boundary_claim": "inclusive"},
            self.body(None, snapshot_id=expected["id"]) | {"reason": " "},
            self.body(None) | {"expected_closing": "1020"},
            self.body("1.000"),
            self.body(1.2),
        ):
            with self.assertRaises(ValidationError):
                rec.create(*self.user_org, bad, key(), uuid4(), tag(p))
        result = self.save_check(None, snapshot_id=expected["id"])
        self.assertEqual(
            (result["snapshot_id"], result["variance"]), (expected["id"], "20.00")
        )

    def test_database_rejects_derived_amount_scope_lineage_and_mutation(self):
        self.create_tx("50")
        result = self.save_check("999")
        saved = Check.objects.get(pk=result["id"])

        # A structurally new successor is needed to exercise the ledger checks,
        # rather than relying on primary key or request uniqueness to reject it.
        def successor(**changes):
            row = copy(saved)
            row.id = uuid4()
            row.revision += 1
            row.previous = saved
            row.data_revision += 1
            row.known_at = timezone.now()
            row.key_hash = uuid4().hex + uuid4().hex
            for name, value in changes.items():
                setattr(row, name, value)
            return row

        for values in [
            dict(
                opening=Decimal("999"),
                expected_closing=Decimal("1049"),
                variance=Decimal("-50"),
            ),
            dict(inflows=51, net=51, expected_closing=1051, variance=-52),
            dict(outflows=1, net=49, expected_closing=1049, variance=-50),
            dict(variance=0),
            dict(status="reconciled"),
            dict(arithmetic="matched"),
            dict(observed_closing=None),
            dict(variance=None),
            dict(previous=None),
            dict(account_id=uuid4()),
            dict(currency_id="EUR"),
            dict(organization=self.org2),
            dict(
                snapshot_candidates=[{"id": str(saved.snapshot_id), "amount": "999.00"}]
            ),
            dict(snapshot_id=uuid4()),
            dict(posting_count=0),
            dict(evidence_count=0),
            dict(minor_units=4),
            dict(local_end=saved.local_start),
            dict(actor=self.viewer),
            dict(period_start=saved.period_end),
        ]:
            with self.subTest(fields=list(values)), self.assertRaises(
                IntegrityError
            ), transaction.atomic():
                successor(**values).save(force_insert=True)
        with self.assertRaisesRegex(
            IntegrityError, "incomplete or inconsistent|coverage pins"
        ), transaction.atomic():
            successor().save(force_insert=True)
            with connection.cursor() as db:
                db.execute("SET CONSTRAINTS ALL IMMEDIATE")
        self.assertEqual(Check.objects.count(), 1)
        for model in (Check, Pin):
            for action in ("UPDATE", "DELETE"):
                with self.subTest(
                    table=model.__name__, verb=action
                ), self.assertRaisesRegex(
                    IntegrityError, "immutable"
                ), transaction.atomic(), connection.cursor() as db:
                    table = connection.ops.quote_name(model._meta.db_table)
                    db.execute(
                        f"UPDATE {table} SET id=id"
                        if action == "UPDATE"
                        else f"DELETE FROM {table}"
                    )
        pin = Pin.objects.filter(kind="posting").first()
        pin.id = uuid4()
        pin.position = saved.evidence_count + 1
        with self.assertRaises(IntegrityError), transaction.atomic():
            pin.save(force_insert=True)
        self.assertTrue(rec.verify(saved))

    def test_unapproved_direct_observation_revision_rejected_at_seal(self):
        r = self.save_check()
        snap = Snapshot.objects.get(pk=r["snapshot_id"])
        with self.assertRaisesRegex(
            IntegrityError, "missing reasoned"
        ), transaction.atomic():
            Snapshot.objects.create(
                organization=self.org,
                account=snap.account,
                currency_id=snap.currency_id,
                as_of=snap.as_of,
                version=2,
                amount=124,
            )
            with connection.cursor() as db:
                db.execute("SET CONSTRAINTS ALL IMMEDIATE")
        self.assertEqual(Snapshot.objects.count(), 1)

    def test_relationship_chunks_replay_before_and_after_unmatch(self):
        other = self.create(name="Other cash", type="cash", opening_balance="0")
        outflow = self.movement("-10", "transfer")
        inflow = self.movement("10", "transfer", other)
        # Keep a history longer than one immutable chunk on just one payment.
        ids = []
        for _ in range(25):
            link = self.link(outflow, inflow)
            ids.append(link["id"])
            self.must(
                self.corr("transfers", link, {"reason": "Synthetic correction"}), 200
            )
        link = self.link(outflow, inflow)
        ids.append(link["id"])
        check = self.save_check("990")
        row = Check.objects.get(pk=check["id"])
        self.assertTrue(rec.verify(row))
        chunks = list(row.evidence.filter(kind="relationship").order_by("position"))
        self.assertEqual([p.details["chunk"] for p in chunks], [1, 2])
        self.assertEqual([len(p.details["events"]) for p in chunks], [25, 1])
        events = [event for pin in chunks for event in pin.details["events"]]
        self.assertEqual([item["id"] for item in events], sorted(ids))
        self.assertEqual(sum(item["state"] == "matched" for item in events), 1)
        self.assertEqual(sum(item["revision"] == 2 for item in events), 25)
        self.assertTrue(
            all(
                p.amount is None and str(p.transaction_id) == outflow["id"]
                for p in chunks
            )
        )
        self.assertEqual(row.posting_count, 1)
        self.must(self.corr("transfers", link, {"reason": "New correction"}), 200)
        changed = rec.detail(*self.user_org, row.pk)
        self.assertTrue(changed["report_stale"])
        self.assertFalse(changed["stale"])
        self.assertTrue(rec.verify(row))
        self.assertEqual(self.balance()["amount"], "990.00")


class SerializedDecisions(ConfirmedLockOrder, Decisions, TransactionTestCase):
    """Wait for the other connection to queue on the actual organization row."""

    def test_competing_checks_and_same_key_replay_leave_one_decision(self):
        for same in (False, True):
            with self.subTest(same_request=same):
                account = self.create(name=f"Race check {same}")
                self.scope["account_id"] = account["id"]
                expected = tag(self.preview())
                original = key()

                def save(request):
                    return rec.create(
                        *self.user_org, self.body(), request, uuid4(), expected
                    )

                first, second = self.run_in_order(
                    lambda: save(original), lambda: save(original if same else key())
                )
                self.assertEqual(second, first if same else 412)
                decision = Check.objects.get(account_id=account["id"])
                self.assertEqual(str(decision.id), first["id"])
                self.assertTrue(rec.verify(decision))
                self.assertEqual(
                    Snapshot.objects.filter(account_id=account["id"]).count(), 1
                )
                self.assertEqual(
                    Transaction.objects.filter(account_id=account["id"]).count(), 0
                )

    def test_posting_and_prepared_check_both_commit_orders(self):
        for check_first in (False, True):
            with self.subTest(check_first=check_first):
                account = self.create(name=f"Race movement {check_first}")
                self.scope["account_id"] = account["id"]
                expected = tag(self.preview())

                def save():
                    return rec.create(
                        *self.user_org, self.body(), key(), uuid4(), expected
                    )

                def move():
                    return posting.create(
                        *self.user_org,
                        self.payload_for("55.25", account_id=account["id"]),
                        key(),
                        uuid4(),
                    )

                if check_first:
                    decision, movement = self.run_in_order(save, move)
                    saved = Check.objects.get(pk=decision["id"])
                    self.assertTrue(rec.verify(saved))
                    self.assertEqual(
                        (saved.expected_closing, saved.posting_count), (1000, 0)
                    )
                    self.assertTrue(rec.detail(*self.user_org, saved.id)["stale"])
                else:
                    movement, decision = self.run_in_order(move, save)
                    self.assertEqual(decision, 412)
                    self.assertFalse(
                        Check.objects.filter(account_id=account["id"]).exists()
                    )
                    self.assertFalse(
                        Snapshot.objects.filter(account_id=account["id"]).exists()
                    )
                self.assertEqual(self.preview()["expected_closing"], "1055.25")
                only = Transaction.objects.get(account_id=account["id"])
                self.assertEqual(str(only.id), movement["id"])
                self.assertEqual(only.amount, Decimal("55.25"))

    def test_existing_inclusive_observation_and_period_capture_both_orders(self):
        for check_first in (False, True):
            with self.subTest(check_first=check_first):
                account = self.create(name=f"Race observation {check_first}")
                self.scope["account_id"] = account["id"]
                before = self.preview()

                def save():
                    return rec.create(
                        *self.user_org, self.body(), key(), uuid4(), tag(before)
                    )

                def observe():
                    return base.record(
                        *self.user_org,
                        account["id"],
                        {
                            "source_kind": "manual",
                            "as_of": before["observation_cutoff"],
                            "amount": "990",
                        },
                        key(),
                        uuid4(),
                    )

                if check_first:
                    decision, observation = self.run_in_order(save, observe)
                    self.assertEqual(observation, 409)
                    saved = Check.objects.get(pk=decision["id"])
                    self.assertTrue(rec.verify(saved))
                    amount = "1000"
                else:
                    observation, decision = self.run_in_order(observe, save)
                    self.assertEqual(decision, 412)
                    self.assertEqual(observation["status"], "recorded")
                    self.assertFalse(
                        Check.objects.filter(account_id=account["id"]).exists()
                    )
                    amount = "990"
                only = Snapshot.objects.get(account_id=account["id"])
                self.assertEqual((only.amount, only.version), (Decimal(amount), 1))
                self.assertTrue(
                    self.preview()["snapshot_candidates"][0]["id"] == str(only.pk)
                )
