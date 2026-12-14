"""Independent hand-calculated stage 05.6 oracle against real native records.

Uses ordinary authenticated sessions in a synthetic organization. No external
FX source or customer data. The import-only test doubles blob/queue transport,
not posting, classification, allocation, rollback, retention, or balances.
"""

import base64
import json
import os
import secrets
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from decimal import Decimal
from pathlib import Path
from threading import Barrier
from unittest.mock import patch
from uuid import uuid4

from django.db import close_old_connections, connection, transaction
from django.db.models import F, Sum
from django.test import TestCase, TransactionTestCase, override_settings
from django.utils import timezone
from rest_framework.exceptions import APIException

from apps.audit.models import AuditLog
from apps.finance import obligations as commands
from apps.finance.models import TransactionClassification
from apps.finance.obligation_models import ObligationEvent, ObligationSettlement
from apps.fx import services as fx
from apps.fx.models import ExchangeRateSnapshot
from apps.ingestion import retention
from apps.ingestion.models import ImportRaw, Transaction, TransactionSource
from tests import test_fx as prior_fx, test_statement_import as prior_import
from tests.test_relationships import Cases

O = json.loads(
    (
        Path(__file__).resolve().parents[2]
        / "tests/fixtures/stage-05-6-obligation-oracle.json"
    ).read_text()
)


class ConfirmedLockOrder:
    """Two independent transactions; observe the follower waiting on the real org row."""

    def run_in_order(self, first, second):
        import time
        from queue import Queue
        from apps.organizations.services import locked_org

        started = Barrier(2, timeout=12)
        ids = Queue()

        def attempt(op):
            try:
                return op()
            except APIException as ex:
                return ex.status_code

        def lane(leader, command):
            close_old_connections()
            try:
                with transaction.atomic():
                    with connection.cursor() as c:
                        c.execute("SELECT pg_backend_pid()")
                        pid = c.fetchone()[0]
                        if leader:
                            locked_org(self.org.pk)
                        else:
                            ids.put(pid)
                        started.wait()
                        if leader:
                            follower_pid = ids.get(timeout=4)
                            self.assertNotEqual(follower_pid, pid)
                            deadline = time.monotonic() + 8
                            while True:
                                c.execute("SELECT pg_blocking_pids(%s)", [follower_pid])
                                if pid in c.fetchone()[0]:
                                    break
                                if time.monotonic() > deadline:
                                    self.fail(
                                        "Follower did not queue on the same organization lock."
                                    )
                                time.sleep(0.005)
                        return attempt(command)
            finally:
                connection.close()

        with ThreadPoolExecutor(max_workers=2) as pool:
            one = pool.submit(lane, True, first)
            two = pool.submit(lane, False, second)
            return one.result(timeout=20), two.result(timeout=20)


class Contract(Cases):
    @property
    def register_url(self):
        return self.prefix + "/obligations"

    def commitment(self, face, direction="receivable", currency="USD", **extra):
        return self.must(
            self.post(
                self.register_url,
                {
                    "direction": direction,
                    "currency": currency,
                    "total_amount": face,
                    "issued_on": "2024-01-01",
                    "counterparty": "Synthetic Fixture",
                    **extra,
                },
            )
        )

    def details(self, ob, **params):
        return self.must(
            self.client.get(self.register_url + "/" + ob["id"], params), 200
        )

    def tx_info(self, movement):
        return self.must(self.client.get(self.tx + "/" + movement["id"]), 200)

    def alloc_body(
        self, movement, native, component=1, obligation_amount=None, **execution
    ):
        t = self.tx_info(movement)
        return {
            "transaction_id": t["id"],
            "classification_revision": t["current_revision"],
            "classification_component_no": component,
            "valuation_revision": t["valuation"]["current"]["revision"],
            "amount_native": native,
            "amount_obligation_currency": obligation_amount or native,
            **execution,
        }

    def attach_response(self, ob, body, client=None):
        return (client or self.client).post(
            self.register_url + "/" + ob["id"] + "/settlements",
            body,
            content_type="application/json",
            HTTP_IF_MATCH='"%s"' % ob["revision"],
            HTTP_IDEMPOTENCY_KEY=str(uuid4()),
        )

    def link_payment(self, ob, movement, native, **kw):
        ob = self.details(ob)
        return self.must(
            self.attach_response(ob, self.alloc_body(movement, native, **kw))
        )

    def release_payment(self, ob, movement, settlement):
        t = self.tx_info(movement)
        return self.must(
            self.post(
                self.register_url
                + "/"
                + ob["id"]
                + "/settlements/"
                + settlement["id"]
                + "/release",
                {
                    "reason": "Explicit synthetic correction",
                    "classification_revision": t["current_revision"],
                    "valuation_revision": t["valuation"]["current"]["revision"],
                },
                rev=self.details(ob)["revision"],
            ),
            200,
        )

    def revise(self, ob, **body):
        return self.client.patch(
            self.register_url + "/" + ob["id"],
            body,
            content_type="application/json",
            HTTP_IF_MATCH='"%s"' % self.details(ob)["revision"],
            HTTP_IDEMPOTENCY_KEY=str(uuid4()),
        )

    def cash_counts(self):
        return tuple(
            cls.objects.filter(organization=self.org).count()
            for cls in (Transaction, TransactionSource, ExchangeRateSnapshot)
        )

    def capacity(self, t, component=1):
        return next(
            c["available_native"]
            for c in self.tx_info(t)["settlement_components"]
            if c["component_no"] == component
        )

    def assert_balances(self, ob, expected, account, part_kind):
        actual = self.details(ob)
        amounts = TransactionClassification.objects.filter(
            organization=self.org,
            transaction__account_id=account["id"],
            transaction__status="posted",
            revision=F("transaction__current_revision"),
            kind=part_kind,
        ).aggregate(total=Sum("amount"))["total"] or Decimal(0)
        self.assertEqual(
            (
                actual["settled_amount"],
                actual["outstanding_amount"],
                actual["status"],
                self.balance(account["id"])["amount"],
                amounts,
            ),
            (
                expected["settled"],
                expected["outstanding"],
                expected["status"],
                expected["cash"],
                Decimal(expected["operating"]),
            ),
        )


class OracleHTTP(Contract, TestCase):
    def test_a_two_recorded_customer_receipts_never_create_double_cash_or_income(self):
        a = O["A"]
        o = self.commitment(a["face"])
        self.assert_balances(o, a["created"], self.a, "operating_revenue")
        t1, t2 = [self.movement(n, "operating_revenue") for n in a["receipts"][:2]]
        self.assert_balances(
            o, a["two_posted_before_links"], self.a, "operating_revenue"
        )
        for t, n, exp in [
            (t1, a["receipts"][0], a["first_link"]),
            (t2, a["receipts"][1], a["second_link"]),
        ]:
            counts = self.cash_counts()
            self.link_payment(o, t, n)
            self.assertEqual(self.cash_counts(), counts)
            self.assert_balances(o, exp, self.a, "operating_revenue")
        t3 = self.movement(a["receipts"][2], "operating_revenue")
        counts = self.cash_counts()
        self.link_payment(o, t3, a["receipts"][2])
        self.assertEqual(self.cash_counts(), counts)
        self.assertEqual(counts[0], a["final_cash_posting_count"])
        self.assert_balances(o, a["third_link"], self.a, "operating_revenue")

    def test_b_shared_payable_and_release_preserve_source_capacity(self):
        b = O["B"]
        account = self.create(name="Synthetic B", opening_balance=b["opening"])
        one, two = [self.commitment(face, direction="payable") for face in b["faces"]]
        t = self.movement(b["payment"], "operating_expense", account)

        def validate(state):
            self.assertEqual(
                [self.details(x)["outstanding_amount"] for x in (one, two)],
                state["remaining"],
            )
            self.assertEqual(self.balance(account["id"])["amount"], state["cash"])

        self.link_payment(one, t, b["allocations"][0])
        validate(b["first_link"])
        self.assertEqual(self.capacity(t), b["first_link"]["source_capacity"])
        second = self.link_payment(two, t, b["allocations"][1])["settlement"]
        validate(b["second_link"])
        self.assertEqual(self.capacity(t), b["second_link"]["source_capacity"])
        counts = self.cash_counts()
        response = self.attach_response(
            self.details(two), self.alloc_body(t, b["excess"])
        )
        self.assertEqual(response.status_code, 409, response.content)
        self.assertEqual(
            ObligationSettlement.objects.filter(organization=self.org).count(), 2
        )
        self.release_payment(two, t, second)
        validate(b["release_second"])
        self.assertEqual(self.capacity(t), b["release_second"]["source_capacity"])
        self.assertEqual(self.cash_counts(), counts)
        next_payment = self.movement(b["other_payment"], "operating_expense", account)
        self.link_payment(two, next_payment, b["excess"])
        validate(b["other_link"])
        self.assertEqual(
            (self.capacity(t), self.capacity(next_payment)),
            (b["other_link"]["original_capacity"], b["other_link"]["new_capacity"]),
        )
        self.assertEqual(
            next(
                s for s in self.details(two)["settlements"] if s["id"] == second["id"]
            )["state"],
            "released",
        )

    def test_c_split_revenue_is_limited_to_exact_component(self):
        c = O["C"]
        o = self.commitment(c["face"])
        t = self.create_tx(c["payment"])
        components = [
            self.component(p["component"], p["amount"], p["kind"]) for p in c["parts"]
        ]
        t = self.classify(t, components)
        denied = self.attach_response(
            o, self.alloc_body(t, c["ineligible"], component=2)
        )
        self.assertEqual(denied.status_code, 409, denied.content)
        link = self.link_payment(o, t, c["eligible"])
        s = link["settlement"]
        self.assertEqual(
            (link["obligation"]["outstanding_amount"], self.capacity(t)),
            (c["outstanding_after"], c["capacity_after"]),
        )
        current = self.tx_info(t)
        self.assertEqual(self.set_class(current, components).status_code, 409)
        self.assertEqual(
            self.post(
                self.tx + "/" + t["id"] + "/void",
                {"reason": "Synthetic correction"},
                rev=current["revision"],
            ).status_code,
            409,
        )
        self.release_payment(o, t, s)
        self.assertEqual(
            (
                self.details(o)["outstanding_amount"],
                self.capacity(t),
                self.balance()["amount"],
            ),
            (
                c["released"]["outstanding"],
                c["released"]["capacity"],
                c["released"]["cash"],
            ),
        )
        revised = self.classify(
            self.tx_info(t), [self.component(1, c["payment"], "operating_revenue")]
        )
        persisted = next(
            x for x in self.details(o)["settlements"] if x["id"] == s["id"]
        )
        self.assertGreater(
            revised["current_revision"], persisted["classification_revision"]
        )
        self.assertEqual(
            (persisted["state"], persisted["amount_native"]),
            ("released", c["released"]["original_allocation"]),
        )

    def test_d_cancellation_excludes_stock_is_never_an_expense(self):
        d = O["D"]
        o = self.commitment(d["face"], direction="payable")
        before = self.cash_counts()
        q = self.must(
            self.revise(o, status="cancelled", reason="Invoice withdrawn"), 200
        )
        x = d["cancel_unallocated"]
        self.assertEqual(
            (
                q["total_amount"],
                q["settled_amount"],
                q["outstanding_amount"],
                q["status"],
                self.balance()["amount"],
            ),
            (x["face"], x["paid"], None, x["status"], x["cash"]),
        )
        totals = self.client.get(self.register_url, {"direction": "payable"}).json()[
            "totals"
        ]
        self.assertEqual(
            sum(Decimal(i["outstanding_amount"]) for i in totals),
            Decimal(x["active_due_total"]),
        )
        self.assertEqual(self.cash_counts(), before)
        o = self.commitment(d["face"], direction="payable")
        t = self.movement(d["partial_payment"], "operating_expense")
        self.link_payment(o, t, "10.00")
        before = self.cash_counts()
        rev = self.details(o)["revision"]
        r = self.revise(o, status="cancelled", reason="No automatic write-off")
        self.assertEqual(r.status_code, 409, r.content)
        x = d["rejected_cancel_partial"]
        q = self.details(o)
        self.assertEqual(
            (
                q["revision"],
                q["settled_amount"],
                q["outstanding_amount"],
                self.balance()["amount"],
            ),
            (rev, x["paid"], x["outstanding"], x["cash"]),
        )
        self.assertEqual(self.cash_counts(), before)

    @override_settings(FX_FIXTURE_MODE=True)
    def test_e_reporting_gap_and_correction_leave_native_and_frozen_missing_unchanged(
        self,
    ):
        e = O["E"]
        ea = self.create(
            currency="EUR", opening_balance=e["opening"], name="Synthetic E"
        )
        o = self.commitment(e["face"], currency=e["currency"])
        fx.ingest(prior_fx.quote("01", rate=e["initial"]["first_dated_rate"]))
        a = self.movement(e["payments"][0], "operating_revenue", ea, day="01")
        b = self.movement(e["payments"][1], "operating_revenue", ea, day="02")
        self.link_payment(o, a, e["payments"][0])
        s = self.link_payment(o, b, e["payments"][1])["settlement"]
        i = e["initial"]
        before = self.cash_counts()
        self.assertEqual(
            (
                self.balance(ea["id"])["amount"],
                self.details(o)["outstanding_amount"],
                s["valuation"]["kind"],
                s["valuation"]["base_amount"],
            ),
            (i["native_cash"], i["outstanding"], "missing", i["second_base"]),
        )
        subt = fx.subtotal(self.org)
        self.assertEqual(
            (subt["known_subtotal"], subt["missing_count"]),
            (i["known_base_flow"], i["missing_count"]),
        )
        t = self.tx_info(b)
        late = e["after_explicit_revision"]
        changed = self.post_override(t, late["second_dated_rate"])
        self.assertEqual(changed["base_amount"], late["second_base"])
        subt = fx.subtotal(self.org)
        self.assertEqual(
            (subt["known_subtotal"], subt["missing_count"]),
            (late["known_both"], late["missing_count"]),
        )
        pinned = next(x for x in self.details(o)["settlements"] if x["id"] == s["id"])
        self.assertEqual(pinned["valuation"], s["valuation"])
        self.assertEqual(
            (self.details(o)["outstanding_amount"], self.balance(ea["id"])["amount"]),
            (late["outstanding"], late["native_cash"]),
        )
        after = self.cash_counts()
        self.assertEqual(after, (before[0], before[1], before[2] + 1))

    def post_override(self, t, rate):
        r = self.client.post(
            self.prefix + "/exchange-rates/overrides",
            {
                "transaction_id": t["id"],
                "reason": "Explicit synthetic historical correction",
                "rate": rate,
                "rate_on": t["valuation"]["business_date"],
            },
            content_type="application/json",
            HTTP_IF_MATCH=t["valuation"]["etag"],
            HTTP_IDEMPOTENCY_KEY=str(uuid4()),
        )
        return self.must(r)

    def test_e_precision_jpy_and_kwd_without_rounding(self):
        for rule in O["E"]["precision"]:
            with self.subTest(currency=rule["currency"]):
                valid = self.commitment(rule["valid"], currency=rule["currency"])
                self.assertEqual(valid["total_amount"], rule["valid"])
                bad = self.post(
                    self.register_url,
                    {
                        "direction": "receivable",
                        "counterparty": "Synthetic Fixture",
                        "currency": rule["currency"],
                        "total_amount": rule["invalid"],
                    },
                )
                self.assertEqual(bad.status_code, 400, bad.content)

    @override_settings(FX_FIXTURE_MODE=True)
    def test_e_actual_rate_is_not_the_reporting_quote(self):
        e = O["E"]["actual_exchange"]
        eur = self.create(
            name="Synthetic actual conversion",
            currency=e["native_currency"],
            opening_balance="0",
        )
        fx.ingest(prior_fx.quote("01", e["separate_reporting_quote"]))
        t = self.movement(e["native"], "operating_revenue", eur)
        o = self.commitment(e["face"], currency=e["obligation_currency"])
        r = self.link_payment(
            o,
            t,
            e["native"],
            obligation_amount=e["obligation"],
            actual_rate=e["usd_per_eur"],
            execution_reason="Actual test execution reviewed",
            execution_reference="test-only-pair",
            execution_on="2024-04-01",
        )
        self.assertEqual(
            (
                r["obligation"]["outstanding_amount"],
                self.capacity(t),
                r["settlement"]["execution_kind"],
            ),
            (e["remaining"], e["unused_native"], "user_actual"),
        )
        self.assertEqual(
            Decimal(r["settlement"]["actual_rate"]), Decimal(e["usd_per_eur"])
        )
        self.assertNotEqual(
            Decimal(self.tx_info(t)["valuation"]["current"]["rate"]),
            Decimal(e["usd_per_eur"]),
        )

    def test_h_economic_dates_known_cutoff_and_release(self):
        h = O["H"]
        o = self.commitment(
            h["face"], issued_on=h["effective_issue_date"], due_on=h["due_on"]
        )
        for x in h["unpaid_due_boundary"]:
            self.assertEqual(self.details(o, as_of=x["date"])["overdue"], x["overdue"])
        self.assertFalse(self.details(self.commitment(h["face"]))["overdue"])
        a = self.movement(h["first_payment"], "operating_revenue", day="03")
        b = self.movement(h["second_payment"], "operating_revenue", day="05")
        self.link_payment(o, a, h["first_payment"])
        s = self.link_payment(o, b, h["second_payment"])["settlement"]
        stamp = timezone.now().isoformat()
        for x in h["known_after_both_links_before_any_release"]:
            r = self.client.get(
                self.register_url + "/" + o["id"],
                {"as_of": x["as_of"], "known_at": stamp},
            )
            if x.get("exists") is False:
                self.assertEqual(r.status_code, 404, r.content)
            else:
                q = self.must(r, 200)
                self.assertEqual(
                    (q["outstanding_amount"], q["settled_amount"]),
                    (x["outstanding"], x["paid"]),
                )
        counts = self.cash_counts()
        self.release_payment(o, b, s)
        late = h["release_second_on_or_after_payment"]
        self.assertEqual(
            self.details(o, as_of=h["second_payment_date"], known_at=stamp)[
                "outstanding_amount"
            ],
            late["before_knowledge_cutoff_outstanding"],
        )
        self.assertEqual(
            self.details(o, as_of=h["second_payment_date"])["outstanding_amount"],
            late["after_release_current_outstanding"],
        )
        self.assertEqual(self.cash_counts(), counts)

    def test_h_source_business_date_survives_timezone_change(self):
        z = O["H"]["timezone_pin"]
        type(self.org).objects.filter(pk=self.org.pk).update(
            timezone=z["original_zone"]
        )
        o = self.commitment("10.00", issued_on="2024-01-01")
        t = self.create_tx("10.00", effective_at=z["source_utc"])
        t = self.classify(t, [self.component(1, "10.00", "operating_revenue")])
        s = self.link_payment(o, t, "10.00")["settlement"]
        self.assertEqual(
            (s["business_date"], s["business_timezone"]),
            (z["pinned_date"], z["original_zone"]),
        )
        type(self.org).objects.filter(pk=self.org.pk).update(timezone=z["other_zone"])
        self.assertEqual(
            self.details(o, as_of=z["would_rebucket_to"])["outstanding_amount"], "10.00"
        )
        self.assertEqual(
            self.details(o, as_of=z["pinned_date"])["outstanding_amount"], "0.00"
        )
        self.assertEqual(
            self.details(o)["settlements"][0]["business_date"], z["pinned_date"]
        )


class OracleContention(Contract, TransactionTestCase):
    def compete(self, pairs):
        gate = Barrier(len(pairs), timeout=12)

        def contend(item):
            close_old_connections()
            try:
                with transaction.atomic():
                    with connection.cursor() as cursor:
                        cursor.execute("SELECT pg_backend_pid()")
                        pid = cursor.fetchone()[0]
                    gate.wait()
                    ob, body = item
                    commands.attach(
                        self.owner,
                        self.org.pk,
                        ob["id"],
                        body,
                        '"%s"' % ob["revision"],
                        str(uuid4()),
                        str(uuid4()),
                    )
                return pid, 201
            except APIException as exc:
                return pid, exc.status_code
            finally:
                connection.close()

        with ThreadPoolExecutor(max_workers=len(pairs)) as pool:
            results = list(pool.map(contend, pairs))
        self.assertEqual(len({pid for pid, _ in results}), len(pairs))
        return sorted(status for _, status in results)

    def final_counts(self, expect):
        self.assertEqual(
            ObligationSettlement.objects.filter(organization=self.org).count(),
            expect["links"],
        )
        self.assertEqual(
            ObligationEvent.objects.filter(
                organization=self.org, kind="attached"
            ).count(),
            expect["links"],
        )
        self.assertEqual(
            AuditLog.objects.filter(
                organization=self.org, action="settlement.linked"
            ).count(),
            expect["link_success_audits"],
        )

    def test_g_two_commitments_one_source(self):
        x = O["G"]["source_contention"]
        t = self.movement(x["payment"], "operating_revenue")
        obs = [self.commitment(k) for k in x["faces"]]
        statuses = self.compete(
            [(o, self.alloc_body(t, n)) for o, n in zip(obs, x["requests"])]
        )
        self.assertEqual(statuses, [201, 409])
        self.final_counts(x)
        actual = sorted(Decimal(self.details(o)["outstanding_amount"]) for o in obs)
        self.assertEqual(actual, [Decimal(n) for n in x["outstanding_sorted"]])
        self.assertEqual(self.capacity(t), x["capacity"])

    def test_g_two_sources_one_commitment(self):
        x = O["G"]["face_contention"]
        o = self.commitment(x["face"])
        ts = [self.movement(n, "operating_revenue") for n in x["payments"]]
        statuses = self.compete(
            [(o, self.alloc_body(t, n)) for t, n in zip(ts, x["requests"])]
        )
        self.assertIn(statuses, ([201, 409], [201, 412]))
        self.final_counts(x)
        self.assertEqual(self.details(o)["outstanding_amount"], x["outstanding"])
        self.assertEqual(
            sorted(Decimal(self.capacity(t)) for t in ts),
            [Decimal(n) for n in x["source_capacity_sorted"]],
        )


class OracleImport(ConfirmedLockOrder, Contract, TransactionTestCase):
    # Reuse only helper methods, not 05.5's TestCase, to avoid counting its tests twice.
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
        self.data = {}
        self.psw = "Sample QA passphrase for local test only"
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
        self.owner.set_password(self.psw)
        self.owner.save(update_fields=["password"])
        self.client.force_login(self.owner)

    def test_f_only_owned_compensate_and_h_raw_expiry_preserves_source(self):
        f = O["F"]
        independent = b"Date,Description,Amount,ID\n2024-04-03,Synthetic outside,30,C\n"
        self.post_rows(self.preview(independent))
        b = self.post_rows(
            self.preview(
                b"Date,Description,Amount,ID\n2024-04-01,Synthetic first,200,A\n"
                b"2024-04-02,Synthetic second,-80,B\n2024-04-03,Synthetic outside,30,C\n"
            )
        )
        t = Transaction.objects.get(
            organization=self.org, amount=Decimal(f["owned"][0])
        )
        tx = self.classify(
            self.tx_info({"id": str(t.pk)}),
            [self.component(1, f["owned"][0], "operating_revenue")],
        )
        self.assertEqual(
            TransactionSource.objects.filter(organization=self.org).count(),
            f["rollback"]["original_sources"],
        )
        self.assertEqual(self.balance()["amount"], f["before"])
        o = self.commitment(f["linked"])
        linked = self.link_payment(o, tx, f["linked"])["settlement"]
        self.assertIsNotNone(linked["source"]["import_lineage"])
        body = {
            "confirm": True,
            "reason": "Synthetic batch entered in error",
            "password": self.psw,
        }
        # A link changes the published batch revision. Check both the stale form
        # and a refreshed, otherwise eligible owner request: different failures.
        self.call(b, "rollback", body, 412)
        read_revision = lambda: self.must(
            self.client.get(self.root + "/" + str(b.pk)), 200
        )["revision"]
        self.call(b, "rollback", body, 409, rev=read_revision())
        self.assertEqual(
            (
                self.balance()["amount"],
                Transaction.objects.filter(reverses__isnull=False).count(),
            ),
            (f["blocked"]["cash"], f["blocked"]["compensations"]),
        )
        self.assertEqual(
            ObligationEvent.objects.filter(
                organization=self.org, kind="released"
            ).count(),
            f["blocked"]["release_count"],
        )
        self.release_payment(o, tx, linked)
        self.assertEqual(self.balance()["amount"], f["released"]["cash"])
        self.call(b, "rollback", body, rev=read_revision())
        self.assertEqual(self.worker(b).phase, "done")
        self.assertEqual(self.balance()["amount"], f["rollback"]["cash"])
        comps = Transaction.objects.filter(
            organization=self.org, reverses__isnull=False
        )
        self.assertEqual(
            sorted(comps.values_list("amount", flat=True)),
            sorted(Decimal(n) for n in f["rollback"]["compensating_movements"]),
        )
        self.assertEqual(
            comps.filter(reverses__amount=f["independent"]).count(),
            f["rollback"]["independent_reversals"],
        )
        with patch(
            "django.utils.timezone.now",
            return_value=timezone.now() + timedelta(days=91),
        ):
            expired = retention.sweep(dry=False)
        self.assertGreater(expired["raw_rows"], 0)
        self.assertFalse(ImportRaw.objects.filter(ciphertext__isnull=False).exists())
        saved = next(
            s for s in self.details(o)["settlements"] if s["id"] == linked["id"]
        )
        self.assertEqual(saved["state"], "released")
        immutable = (
            "source_id",
            "source",
            "transaction_id",
            "classification_revision",
            "classification_component_no",
            "valuation",
        )
        self.assertEqual(
            {k: saved[k] for k in immutable}, {k: linked[k] for k in immutable}
        )

    def test_worker_rollback_and_settlement_both_commit_orders(self):
        from apps.ingestion import tasks
        from apps.ingestion.models import ImportJob

        for attach_first in (True, False):
            label = "first" if attach_first else "second"
            with self.subTest(attach_first=attach_first):
                # Two separate accounts prevent deduplication or balances in the first trial
                # from affecting the reverse order in the other trial.
                account = self.create(
                    name="Synthetic order " + label, opening_balance="1000.00"
                )
                raw = (
                    f"Date,Description,Amount,ID\n2024-04-01,Paid {label},200,R-{label}\n"
                    f"2024-04-02,Cost {label},-80,C-{label}\n"
                ).encode()
                owned = self.post_rows(self.preview(raw, account=account["id"]))
                t = Transaction.objects.get(
                    organization=self.org, account_id=account["id"], amount=Decimal(200)
                )
                t = self.classify(
                    self.tx_info({"id": str(t.pk)}),
                    [self.component(1, "200.00", "operating_revenue")],
                )
                ob = self.commitment("200.00")
                terms = self.alloc_body(t, "200.00")
                b_url = self.root + "/" + str(owned.pk)
                self.call(
                    owned,
                    "rollback",
                    {
                        "confirm": True,
                        "reason": "Synthetic reviewed batch",
                        "password": self.psw,
                    },
                    rev=self.must(self.client.get(b_url), 200)["revision"],
                )
                job = ImportJob.objects.get(batch=owned, verb="rollback")

                def attach():
                    commands.attach(
                        self.owner,
                        self.org.pk,
                        ob["id"],
                        terms,
                        '"1"',
                        str(uuid4()),
                        str(uuid4()),
                    )
                    return 201

                def rollback():
                    tasks.execute(str(self.org.pk), str(job.pk))
                    job.refresh_from_db()
                    return job.phase

                if attach_first:
                    self.assertEqual(
                        self.run_in_order(attach, rollback), (201, "failed")
                    )
                    self.assertEqual(job.error, "settlement_dependency")
                    settled, cash, compensations = "200.00", "1120.00", 0
                else:
                    statuses = self.run_in_order(rollback, attach)
                    self.assertEqual(statuses[0], "done")
                    self.assertIn(statuses[1], (409, 412))
                    settled, cash, compensations = "0.00", "1000.00", 2
                self.assertEqual(self.details(ob)["settled_amount"], settled)
                self.assertEqual(self.balance(account["id"])["amount"], cash)
                self.assertEqual(
                    Transaction.objects.filter(
                        organization=self.org,
                        account_id=account["id"],
                        reverses__isnull=False,
                    ).count(),
                    compensations,
                )


class RegisterScale(Contract, TransactionTestCase):
    def test_120_commitments_36_settlements_fixed_queries_and_stable_pages(self):
        """Synthetic measurement, not a production SLA. Source cap is unchanged by reads."""
        from time import perf_counter
        from django.test.utils import CaptureQueriesContext

        t = self.movement("360.00", "operating_revenue")
        terms = self.alloc_body(t, "10.00")
        for i in range(120):
            ob = commands.create(
                self.owner,
                self.org.pk,
                dict(
                    direction="receivable",
                    counterparty=f"Synthetic scale {i:03}",
                    currency="USD",
                    total_amount="10.00",
                    issued_on="2024-01-01",
                ),
                str(uuid4()),
                str(uuid4()),
            )
            if i < 36:
                commands.attach(
                    self.owner,
                    self.org.pk,
                    ob["id"],
                    terms,
                    '"1"',
                    str(uuid4()),
                    str(uuid4()),
                )
        counts = self.cash_counts()

        def batch(size, **q):
            start = perf_counter()
            with CaptureQueriesContext(connection) as captured:
                r = self.must(
                    self.client.get(self.register_url, {"limit": str(size), **q}), 200
                )
            return r, len(captured), (perf_counter() - start) * 1000

        first, n_small, ms_small = batch(7)
        large, n_large, ms_large = batch(100)
        self.assertLessEqual(
            n_large, n_small + 2, "Rows should not add per-item SQL reads."
        )
        self.assertEqual((len(large["items"]), len(first["items"])), (100, 7))
        for page in (first, large):
            self.assertEqual(
                [
                    (
                        x["currency"],
                        x["face_amount"],
                        x["settled_amount"],
                        x["outstanding_amount"],
                    )
                    for x in page["totals"]
                ],
                [("USD", "1200.00", "360.00", "840.00")],
            )
        ids = [x["id"] for x in first["items"]]
        cursor = first["meta"]["next_cursor"]
        self.commitment("21.00", counterparty="Created after first page was pinned")
        while cursor:
            r, _, _ = batch(7, cursor=cursor)
            ids.extend(x["id"] for x in r["items"])
            cursor = r["meta"].get("next_cursor")
        self.assertEqual(len(ids), 120)
        self.assertEqual(len(set(ids)), 120)
        self.assertEqual(self.capacity(t), "0.00")
        self.assertEqual(self.cash_counts(), counts)
        print(
            f"Finora synthetic register: 120 obligations/36 links; 7 rows {ms_small:.1f} ms/{n_small} queries; 100 rows {ms_large:.1f} ms/{n_large} queries."
        )


class OrderedRaces(ConfirmedLockOrder, Contract, TransactionTestCase):
    def test_release_and_new_allocation_both_commit_orders(self):
        x = O["G"]["release_vs_attach"]
        for release_first, permitted in zip([True, False], x["permitted"]):
            with self.subTest(order=permitted["order"]):
                source = self.movement(x["payment"], "operating_revenue")
                old, fresh = self.commitment("100.00"), self.commitment("100.00")
                initial = self.link_payment(old, source, x["existing"])
                pin = initial["settlement"]
                release_terms = {
                    "classification_revision": pin["classification_revision"],
                    "valuation_revision": pin["valuation_revision"],
                    "reason": "Synthetic release after allocation review",
                }
                terms = self.alloc_body(source, x["incoming"])

                def release():
                    commands.release(
                        self.owner,
                        self.org.pk,
                        old["id"],
                        pin["id"],
                        release_terms,
                        '"%s"' % initial["obligation"]["revision"],
                        str(uuid4()),
                        str(uuid4()),
                    )
                    return 200

                def attach():
                    commands.attach(
                        self.owner,
                        self.org.pk,
                        fresh["id"],
                        terms,
                        '"1"',
                        str(uuid4()),
                        str(uuid4()),
                    )
                    return 201

                cash_before = self.cash_counts()
                if release_first:
                    self.assertEqual(self.run_in_order(release, attach), (200, 201))
                else:
                    self.assertEqual(self.run_in_order(attach, release), (409, 200))
                self.assertEqual(self.cash_counts(), cash_before)
                self.assertEqual(self.capacity(source), permitted["capacity"])
                self.assertEqual(self.details(old)["settled_amount"], "0.00")
                self.assertEqual(
                    self.details(fresh)["settled_amount"], permitted["active"]
                )
                self.assertEqual(
                    self.details(old)["settlements"][0]["state"], "released"
                )
                self.assertEqual(
                    ObligationEvent.objects.filter(
                        organization=self.org, obligation_id=old["id"], kind="released"
                    ).count(),
                    1,
                )
                self.assertEqual(
                    ObligationEvent.objects.filter(
                        organization=self.org,
                        obligation_id=fresh["id"],
                        kind="attached",
                    ).count(),
                    int(release_first),
                )

    def test_owner_revocation_and_pending_editor_allocation_both_commit_orders(self):
        from apps.organizations.models import OrganizationMembership
        from apps.organizations.services import mutate_member
        from tests.test_accounts import user

        for revoke_first in [False, True]:
            with self.subTest(revoke_first=revoke_first):
                # A verified, currently active operator prepares a legitimate same-org request;
                # the owner concurrently ends that membership through the ordinary domain command.
                actor = user("synthetic-queued-editor-" + str(int(revoke_first)))
                membership = OrganizationMembership.objects.create(
                    organization=self.org, user=actor, role="editor"
                )
                ob = self.commitment("10.00")
                source = self.movement("10.00", "operating_revenue")
                terms = self.alloc_body(source, "10.00")

                def attach():
                    commands.attach(
                        actor,
                        self.org.pk,
                        ob["id"],
                        terms,
                        '"1"',
                        str(uuid4()),
                        str(uuid4()),
                    )
                    return 201

                def revoke():
                    mutate_member(
                        self.owner,
                        self.org.pk,
                        membership.pk,
                        revoke=True,
                        request_id=str(uuid4()),
                    )
                    return 200

                counts = self.cash_counts()
                if revoke_first:
                    status = self.run_in_order(revoke, attach)
                    self.assertEqual(status[0], 200)
                    self.assertIn(status[1], (403, 404))
                    expected_paid, capacity, links = "0.00", "10.00", 0
                else:
                    self.assertEqual(self.run_in_order(attach, revoke), (201, 200))
                    expected_paid, capacity, links = "10.00", "0.00", 1
                self.assertEqual(self.cash_counts(), counts)
                membership.refresh_from_db()
                self.assertEqual(membership.state, "revoked")
                self.assertEqual(self.capacity(source), capacity)
                self.assertEqual(self.details(ob)["settled_amount"], expected_paid)
                self.assertEqual(
                    ObligationSettlement.objects.filter(
                        organization=self.org, obligation_id=ob["id"]
                    ).count(),
                    links,
                )
                self.assertEqual(
                    AuditLog.objects.filter(
                        organization=self.org, actor=actor, action="settlement.linked"
                    ).count(),
                    links,
                )

    def test_attach_and_reclassification_both_commit_orders(self):
        from apps.finance import services as posting

        for attach_first in (True, False):
            with self.subTest(attach_first=attach_first):
                ob = self.commitment("100.00")
                src = self.movement("100.00", "operating_revenue")
                t = self.tx_info(src)
                terms = self.alloc_body(t, "80.00")
                change = {
                    "expected_revision": t["current_revision"],
                    "allocations": [self.component(1, "100.00", "owner_equity")],
                    "reason": "Change operating classification after review",
                }

                def attach():
                    commands.attach(
                        self.owner,
                        self.org.pk,
                        ob["id"],
                        terms,
                        '"1"',
                        str(uuid4()),
                        str(uuid4()),
                    )
                    return 201

                def reclassify():
                    posting.classify(
                        self.owner,
                        self.org.pk,
                        t["id"],
                        change,
                        '"%s"' % t["revision"],
                        str(uuid4()),
                        str(uuid4()),
                    )
                    return 201

                before = self.cash_counts()
                if attach_first:
                    one, two = self.run_in_order(attach, reclassify)
                    self.assertEqual(one, 201)
                    self.assertIn(two, (409, 412))
                    expected_kind, expected_paid = "operating_revenue", "80.00"
                else:
                    self.assertEqual(self.run_in_order(reclassify, attach), (201, 412))
                    expected_kind, expected_paid = "owner_equity", "0.00"
                self.assertEqual(self.cash_counts(), before)
                self.assertEqual(self.details(ob)["settled_amount"], expected_paid)
                self.assertEqual(
                    self.tx_info(src)["settlement_components"][0]["kind"], expected_kind
                )

    def test_attach_and_refund_both_commit_orders(self):
        from apps.finance import relationships
        from apps.finance.models import Refund

        for attach_first in (True, False):
            with self.subTest(attach_first=attach_first):
                ob = self.commitment("100.00")
                src = self.movement("100.00", "operating_revenue")
                refund = self.movement("-20.00", "refund_revenue", day="02")
                terms = self.alloc_body(src, "60.00")
                refund_terms = self.refund_body(src, refund)

                def attach():
                    commands.attach(
                        self.owner,
                        self.org.pk,
                        ob["id"],
                        terms,
                        '"1"',
                        str(uuid4()),
                        str(uuid4()),
                    )
                    return 201

                def match():
                    relationships.create(
                        self.owner,
                        self.org.pk,
                        "refunds",
                        refund_terms,
                        str(uuid4()),
                        str(uuid4()),
                    )
                    return 201

                before = self.cash_counts()
                if attach_first:
                    self.assertEqual(self.run_in_order(attach, match), (201, 409))
                else:
                    self.assertEqual(self.run_in_order(match, attach), (201, 409))
                self.assertEqual(self.cash_counts(), before)
                self.assertEqual(
                    self.details(ob)["settled_amount"],
                    "60.00" if attach_first else "0.00",
                )
                self.assertEqual(
                    Refund.objects.filter(
                        organization=self.org,
                        original_transaction_id=src["id"],
                        state="matched",
                    ).count(),
                    int(not attach_first),
                )
                self.assertEqual(
                    ObligationSettlement.objects.filter(
                        organization=self.org, obligation_id=ob["id"]
                    ).count(),
                    int(attach_first),
                )
