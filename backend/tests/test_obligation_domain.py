"""PostgreSQL domain acceptance on synthetic cash, independent of the new read models."""

from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from decimal import Decimal as D
from threading import Barrier
from uuid import uuid4
from unittest.mock import patch

from django.db import IntegrityError, close_old_connections, connection, transaction
from django.test import TestCase, TransactionTestCase
from django.utils import timezone
from rest_framework.exceptions import APIException, ValidationError

from apps.accounts import services as account
from apps.accounts.models import WriteReceipt
from apps.audit.models import AuditLog
from apps.finance import obligations as domain
from apps.finance import services as postings
from apps.finance.obligation_models import (
    Obligation,
    ObligationEvent,
    ObligationSettlement,
)
from apps.fx import services as valuations
from apps.fx.models import ExchangeRateSnapshot
from apps.ingestion.models import Transaction
from apps.organizations.models import OrganizationMembership
from tests.test_relationships import Cases


def token():
    return str(uuid4())


class Fixture(Cases):
    def commitment(self, n="120", **more):
        body = {
            "direction": "receivable",
            "counterparty": "Synthetic firm",
            "currency": "USD",
            "total_amount": n,
        }
        result = domain.create(self.owner, self.org.pk, body | more, token(), uuid4())
        return Obligation.objects.get(pk=result["id"])

    def attach_body(self, t, n, **more):
        return {
            "transaction_id": t["id"],
            "classification_revision": t["current_revision"],
            "classification_component_no": 1,
            "valuation_revision": 1,
            "amount_native": n,
            "amount_obligation_currency": n,
        } | more

    def alloc(self, o, t, n, **more):
        o.refresh_from_db()
        return domain.attach(
            self.owner,
            self.org.id,
            o.id,
            self.attach_body(t, n, **more),
            f'"{o.revision}"',
            token(),
            uuid4(),
        )

    def unlink(self, o, s, v=1):
        o.refresh_from_db()
        return domain.release(
            self.owner,
            self.org.id,
            o.id,
            s["settlement_id"],
            {
                "reason": "Reviewed correction",
                "classification_revision": 2,
                "valuation_revision": v,
            },
            f'"{o.revision}"',
            token(),
            uuid4(),
        )

    def active_total(self, o):
        return sum(
            (
                s.obligation_amount
                for s in domain.active_settlements(self.org).filter(obligation=o)
            ),
            D(0),
        )

    def force_constraints(self):
        with connection.cursor() as c:
            c.execute("SET CONSTRAINTS ALL IMMEDIATE")
            c.execute("SET CONSTRAINTS ALL DEFERRED")


class FinancialSemantics(Fixture, TestCase):
    def test_a_cash_and_history_not_doubled(self):
        o = self.commitment("120", issued_on="2024-03-01", due_on="2024-04-28")
        for paid, remain in (("40", 80), ("50", 30), ("30", 0)):
            t = self.movement(paid, "operating_revenue")
            before = (
                Transaction.objects.count(),
                ExchangeRateSnapshot.objects.count(),
                self.balance()["amount"],
            )
            self.alloc(o, t, paid)
            self.assertEqual(o.total_amount - self.active_total(o), D(remain))
            self.assertEqual(
                before,
                (
                    Transaction.objects.count(),
                    ExchangeRateSnapshot.objects.count(),
                    self.balance()["amount"],
                ),
            )
        self.assertEqual(self.balance()["amount"], "1120.00")
        self.assertEqual(
            list(o.history_events.order_by("revision").values_list("kind", flat=True)),
            ["created", "attached", "attached", "attached"],
        )
        self.force_constraints()

    def test_shared_payable_independent_caps_and_release(self):
        a, b = self.commitment("60", direction="payable"), self.commitment(
            "50", direction="payable"
        )
        p = self.movement("-100", "operating_expense")
        self.alloc(a, p, "60")
        s = self.alloc(b, p, "40")
        self.assertEqual((self.active_total(a), self.active_total(b)), (D(60), D(40)))
        c = self.commitment("20", direction="payable")
        with self.assertRaises(account.Conflict):
            self.alloc(c, p, "10")
        self.unlink(b, s)
        self.assertEqual(self.active_total(b), 0)
        self.alloc(c, p, "20")
        self.assertEqual(self.balance()["amount"], "900.00")
        self.assertEqual(ObligationSettlement.objects.filter(obligation=b).count(), 1)
        self.force_constraints()

    def test_split_component_independent_obligation_face_and_cancellation(self):
        t = self.create_tx("100")
        t = self.must(
            self.set_class(
                t,
                [
                    self.component(1, "70", "operating_revenue"),
                    self.component(2, "30", "owner_equity"),
                ],
            )
        )["transaction"]
        o = self.commitment("120")
        with self.assertRaises(account.Conflict):
            self.alloc(o, t, "71")
        with self.assertRaises(account.Conflict):
            self.alloc(o, t, "1", classification_component_no=2)
        small = self.commitment("65")
        with self.assertRaises(account.Conflict):
            self.alloc(small, t, "66")
        s = self.alloc(small, t, "60")
        with self.assertRaises(account.Conflict):
            self.alloc(small, t, "1")
        with self.assertRaises(account.Conflict):
            domain.change(
                self.owner,
                self.org.id,
                small.pk,
                {"status": "cancelled", "reason": "Reviewed duplicate."},
                '"2"',
                token(),
                uuid4(),
            )
        self.unlink(small, s)
        record = domain.change(
            self.owner,
            self.org.id,
            small.pk,
            {"status": "cancelled", "reason": "Reviewed duplicate."},
            '"3"',
            token(),
            uuid4(),
        )
        self.assertEqual(record["revision"], 4)
        with self.assertRaises(account.Conflict):
            self.alloc(small, t, "1")
        self.assertEqual(self.balance()["amount"], "1100.00")
        self.force_constraints()

    def test_issue_due_archival_and_cash_source_policies(self):
        today = timezone.localdate()
        for data in (
            {"issued_on": (today + timedelta(days=4)).isoformat()},
            {"issued_on": "2024-03-01", "due_on": "2024-02-01"},
        ):
            with self.assertRaises(ValidationError):
                self.commitment(**data)
        o = self.commitment("30", issued_on="2024-04-02")
        p = self.movement("20", "operating_revenue", day="01")
        with self.assertRaises(account.Conflict):
            self.alloc(o, p, "10")
        o2 = self.commitment("30")
        p2 = self.movement("20", "owner_equity")
        with self.assertRaises(account.Conflict):
            self.alloc(o2, p2, "10")
        # Old source without issue date can be applied to explicitly recognized existing debt.
        self.assertEqual(self.alloc(o2, p, "10")["revision"], 2)
        o3 = self.commitment("30")
        from apps.accounts.models import FinancialAccount

        FinancialAccount.objects.filter(pk=self.a["id"]).update(state="archived")
        with self.assertRaises(account.Conflict):
            self.alloc(o3, p, "1")
        self.force_constraints()

    def test_expiry_digest_replay_and_reauthorization(self):
        o = self.commitment("25")
        t = self.movement("25", "operating_revenue")
        key, event = token(), token()
        body = self.attach_body(t, "20", event_id=event)
        res = domain.attach(self.editor, self.org.id, o.pk, body, '"1"', key, uuid4())
        self.unlink(o, res)
        WriteReceipt.objects.update(expires_at=timezone.now() - timedelta(days=2))
        o.refresh_from_db()
        before = (o.revision, AuditLog.objects.count(), ObligationEvent.objects.count())
        replay = domain.attach(
            self.editor,
            self.org.id,
            o.pk,
            body | {"amount_native": "20.00"},
            '"1"',
            key,
            uuid4(),
        )
        self.assertEqual(res, replay)
        with self.assertRaises(account.Conflict):
            domain.attach(
                self.editor,
                self.org.id,
                o.pk,
                body | {"amount_native": "19", "amount_obligation_currency": "19"},
                '"1"',
                token(),
                uuid4(),
            )
        OrganizationMembership.objects.filter(
            organization=self.org, user=self.editor
        ).update(state="revoked")
        with self.assertRaises(APIException) as denied:
            domain.attach(self.editor, self.org.id, o.pk, body, '"1"', key, uuid4())
        self.assertEqual(denied.exception.status_code, 404)
        o.refresh_from_db()
        self.assertEqual(
            before,
            (o.revision, AuditLog.objects.count(), ObligationEvent.objects.count()),
        )
        self.force_constraints()

    def test_frozen_missing_then_approved_new_valuation(self):
        eur = self.create(currency="EUR", opening_balance="0", name="Euro cash")
        t = self.movement("20", "operating_revenue", eur)
        o = self.commitment("20", currency="EUR", issued_on="2024-04-01")
        linked = self.alloc(o, t, "20")
        s = ObligationSettlement.objects.get(pk=linked["settlement_id"])
        self.assertEqual(
            (s.valuation.kind, s.valuation.base_amount, s.valuation_revision),
            ("missing", None, 1),
        )
        row = postings.scoped(self.org.id, t["id"])
        valuations.correct(
            self.owner,
            self.org.id,
            {
                "transaction_id": t["id"],
                "reason": "Approved synthetic evidence",
                "rate": "1.20",
                "rate_on": "2024-04-01",
            },
            token(),
            f'"{row.public_revision}:1"',
            uuid4(),
            manual=True,
        )
        s.refresh_from_db()
        self.assertEqual(
            (s.valuation.kind, s.valuation_revision, s.obligation_amount),
            ("missing", 1, D(20)),
        )
        with self.assertRaises(account.Stale):
            self.unlink(o, linked, 1)
        self.unlink(o, linked, 2)
        self.assertEqual(
            o.history_events.get(kind="released").reviewed_valuation_revision, 2
        )
        self.force_constraints()

    def test_exact_cross_currency_execution_and_independent_caps(self):
        eur = self.create(currency="EUR", opening_balance="0", name="Euro cash")
        t = self.movement("100", "operating_revenue", eur)
        o = self.commitment("110")
        data = {
            "actual_rate": "1.10",
            "amount_obligation_currency": "110.00",
            "execution_on": "2024-04-01",
            "execution_reason": "Confirmed execution",
            "execution_reference": "Synthetic advice 47",
        }
        with self.assertRaises(ValidationError):
            self.alloc(o, t, "100")
        with self.assertRaises(ValidationError):
            self.alloc(o, t, "100", **(data | {"amount_obligation_currency": "109.99"}))
        with self.assertRaises(account.Conflict):
            self.alloc(o, t, "100", **(data | {"execution_on": "2024-04-02"}))
        with self.assertRaises(account.Conflict):
            self.alloc(self.commitment("100"), t, "100", **data)
        link = self.alloc(o, t, "100", **data)
        s = ObligationSettlement.objects.get(pk=link["settlement_id"])
        self.assertEqual(
            (
                s.native_amount,
                s.obligation_amount,
                s.actual_rate,
                s.valuation.kind,
                s.execution_kind,
            ),
            (D(100), D(110), D("1.10"), "missing", "user_actual"),
        )
        with self.assertRaises(account.Conflict):
            self.alloc(
                self.commitment("200"),
                t,
                "10",
                **(data | {"amount_obligation_currency": "11"}),
            )
        self.assertEqual(self.balance(eur["id"])["amount"], "100.00")
        self.force_constraints()

    def test_currency_units_ties_overflow_and_bad_input(self):
        for currency, good, bad in (("JPY", "3", "3.0"), ("KWD", "3.005", "3.0005")):
            self.assertEqual(
                self.commitment(good, currency=currency).total_amount, D(good)
            )
            with self.assertRaises(ValidationError):
                self.commitment(bad, currency=currency)
        eur = self.create(currency="EUR", opening_balance="0", name="Euro cash")
        for val, rate, expected in (("0.05", "0.5", "0.02"), ("0.05", "0.7", "0.04")):
            t = self.movement(val, "operating_revenue", eur)
            o = self.commitment("2")
            terms = {
                "actual_rate": rate,
                "amount_obligation_currency": expected,
                "execution_on": "2024-04-01",
                "execution_reason": "Reviewed tie",
                "execution_reference": "Synthetic small amount",
            }
            self.alloc(o, t, val, **terms)
            self.assertEqual(self.active_total(o), D(expected))
        t = self.movement("10", "operating_revenue", eur)
        for rate in (
            "0.000000000000001",
            "NaN",
            "0",
            "9999999999999999.99999999999999",
            "0.0000001",
        ):
            with self.subTest(rate=rate), self.assertRaises(ValidationError):
                self.alloc(
                    o,
                    t,
                    "10",
                    **(
                        terms
                        | {"actual_rate": rate, "amount_obligation_currency": "0.01"}
                    ),
                )
        self.force_constraints()

    def test_frozen_controlled_clock_and_due_history(self):
        o = self.commitment(due_on="2024-04-01")
        self.assertIsNone(o.issued_on)
        self.org.timezone = "Pacific/Kiritimati"
        self.org.save(update_fields=["timezone"])
        result = domain.change(
            self.owner,
            self.org.id,
            o.pk,
            {"due_on": None, "reason": "Extension not yet dated"},
            '"1"',
            token(),
            uuid4(),
        )
        ev = o.history_events.get(kind="due_changed")
        self.assertEqual(
            (result["revision"], ev.due_on, ev.effective_on),
            (2, None, ev.recorded_at.date()),
        )
        self.assertEqual(
            o.history_events.get(kind="created").due_on.isoformat(), "2024-04-01"
        )
        self.assertEqual(o.creation_timezone, "UTC")
        self.force_constraints()

    def test_missing_initial_snapshot_is_not_synthesized_by_attach(self):
        o = self.commitment("20")
        # This fixture models a valid pre-05.4 posting without running its new initialization hook.
        with patch("apps.fx.services.initial", return_value=None):
            t = self.movement("20", "operating_revenue")
        with self.assertRaises(domain.MissingValuation):
            self.alloc(o, t, "20", valuation_revision=None)
        self.assertFalse(
            ExchangeRateSnapshot.objects.filter(transaction=t["id"]).exists()
        )
        self.assertFalse(o.settlements.exists())

    def test_database_preserves_join_lineage_and_rejects_header_without_history(self):
        o = self.commitment("50")
        t = self.movement("35", "operating_revenue")
        link = self.alloc(o, t, "25")
        s = ObligationSettlement.objects.get(pk=link["settlement_id"])
        for model in [ObligationSettlement, ObligationEvent]:
            with self.assertRaises(IntegrityError), transaction.atomic():
                model.objects.filter(organization=self.org).update(
                    payload_digest="f" * 64
                )
        with self.assertRaises(IntegrityError), transaction.atomic():
            Obligation.objects.filter(pk=o.pk).update(total_amount=D(500))
        with self.assertRaises(IntegrityError), transaction.atomic():
            Obligation.objects.filter(pk=o.pk).update(revision=3)
            self.force_constraints()
        other = self.commitment("50")
        moment = timezone.now()
        duplicate = ObligationSettlement.objects.get(pk=s.pk)
        duplicate.pk = uuid4()
        duplicate.created_at = moment
        duplicate.event_id = uuid4()
        duplicate.obligation = other
        for name, value in (
            ("native_amount", D(20)),
            ("classification_revision", 1),
            ("valuation_revision", 2),
            ("organization_id", self.org2.pk),
        ):
            clone = ObligationSettlement(
                **{
                    f.attname: getattr(duplicate, f.attname)
                    for f in duplicate._meta.fields
                }
            )
            setattr(clone, name, value)
            with self.subTest(field=name), self.assertRaises(
                IntegrityError
            ), transaction.atomic():
                clone.save(force_insert=True)
        self.assertEqual(o.settlements.count(), 1)
        self.force_constraints()

    def test_atomic_audit_rollback(self):
        o = self.commitment()
        t = self.movement("20", "operating_revenue")
        before = AuditLog.objects.count()
        with patch(
            "apps.accounts.services.log",
            side_effect=RuntimeError("simulated audit write failure"),
        ):
            with self.assertRaises(RuntimeError):
                self.alloc(o, t, "20")
        o.refresh_from_db()
        self.assertEqual(
            (
                o.revision,
                o.settlements.count(),
                o.history_events.count(),
                AuditLog.objects.count(),
            ),
            (1, 0, 1, before),
        )
        self.force_constraints()


class CapacityRaces(Fixture, TransactionTestCase):
    def duel(self, inputs):
        gate = Barrier(2)

        def run(item):
            close_old_connections()
            try:
                gate.wait(6)
                o, t, key = item
                try:
                    domain.attach(
                        self.owner,
                        self.org.pk,
                        o.pk,
                        self.attach_body(t, "80"),
                        '"1"',
                        key,
                        uuid4(),
                    )
                    return "accepted"
                except APIException as exc:
                    return exc.status_code
            finally:
                close_old_connections()

        with ThreadPoolExecutor(2) as pool:
            out = list(pool.map(run, inputs))
        self.assertEqual(out.count("accepted"), 1, out)
        self.assertIn(next(x for x in out if x != "accepted"), [409, 412])
        self.assertEqual(ObligationSettlement.objects.count(), 1)
        self.assertEqual(AuditLog.objects.filter(action="settlement.linked").count(), 1)

    def test_two_obligations_one_payment(self):
        a, b = self.commitment("100"), self.commitment("100")
        t = self.movement("100", "operating_revenue")
        self.duel([(a, t, token()), (b, t, token())])
        self.assertEqual(self.active_total(a) + self.active_total(b), D(80))

    def test_two_payments_one_obligation(self):
        a = self.commitment("100")
        x = self.movement("80", "operating_revenue", day="01")
        y = self.movement("80", "operating_revenue", day="02")
        self.duel([(a, x, token()), (a, y, token())])
        self.assertEqual(self.active_total(a), D(80))
