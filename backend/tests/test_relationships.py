"""PostgreSQL-backed operating relationships; all amounts and accounts are synthetic."""

from uuid import uuid4
from decimal import Decimal as D, ROUND_HALF_EVEN
from datetime import timedelta
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from pathlib import Path
import json
from unittest.mock import patch
from django.db import transaction, connection, IntegrityError, close_old_connections
from django.test import TestCase, TransactionTestCase
from django.utils import timezone
from rest_framework.exceptions import APIException
from jsonschema import Draft202012Validator, RefResolver, FormatChecker
from tests.test_transactions import Base
from tests.test_contract import SPEC
from apps.accounts.models import WriteReceipt
from apps.audit.models import AuditLog
from apps.ingestion.models import Transaction as Tx
from apps.finance.models import (
    Transfer,
    Refund,
    Loan,
    TransactionClassification as Part,
)
from apps.finance import relationships as r, services as s
from apps.organizations.models import OrganizationMembership as Member

O = json.loads(
    (
        Path(__file__).resolve().parents[2] / "tests/fixtures/stage-05-3-oracle.json"
    ).read_text()
)


class Cases(Base):
    def movement(self, n, kind, account=None, day="01", **p):
        a = account or self.a
        t = self.create_tx(
            n,
            account_id=a["id"],
            currency=a["currency"],
            effective_at="2024-04-" + day + "T00:00:00Z",
        )
        return self.must(self.set_class(t, [self.component(1, n, kind, **p)]))[
            "transaction"
        ]

    def loan_body(self, **kw):
        return (
            dict(
                name="Synthetic bridge loan",
                direction="borrowed",
                currency="USD",
                opening_principal="0",
                opening_date="2024-01-01",
            )
            | kw
        )

    def register(self, which, body, key=None):
        return self.must(self.post(self.prefix + "/" + which, body, key=key))

    def loan(self, **kw):
        return self.register("loans", self.loan_body(**kw))

    def link(self, a, b, **more):
        return self.register(
            "transfers",
            dict(from_transaction_id=a["id"], to_transaction_id=b["id"]) | more,
        )

    def refund_body(self, a, b, k="customer", c=1):
        return dict(
            original_transaction_id=a["id"],
            refund_transaction_id=b["id"],
            original_revision=a["current_revision"],
            original_component_no=c,
            amount_original_currency=b["amount"].lstrip("-"),
            kind=k,
        )

    def corr(self, resource, row, body, rev=None):
        method = self.client.patch if resource == "loans" else self.client.delete
        return method(
            self.prefix + "/" + resource + "/" + row["id"],
            body,
            content_type="application/json",
            HTTP_IDEMPOTENCY_KEY=str(uuid4()),
            HTTP_IF_MATCH=f'"{rev or row["revision"]}"',
        )

    def loan_info(self, l):
        return self.client.get(self.prefix + "/loans/" + l["id"]).json()

    def pair(self):
        a = self.movement("-500", "transfer")
        bank = self.create(name="Clearing", opening_balance="0")
        b = self.movement("500", "transfer", bank)
        return a, b

    def classify(self, t, pieces):
        return self.must(self.set_class(t, pieces))["transaction"]


class RelationshipTests(Cases, TestCase):
    def test_canonical_fixture_a_from_authoritative_records(self):
        cash = self.create(name="Register", type="cash", opening_balance="0")
        revenue = self.movement("200", "operating_revenue")
        expense = self.movement("-80", "operating_expense")
        l = self.loan()
        self.movement("300", "loan_principal", loan_id=l["id"])
        a = self.movement("-100", "transfer")
        b = self.movement("100", "transfer", cash)
        self.link(a, b)
        pay = self.create_tx("-55", effective_at="2024-04-02T00:00:00Z")
        self.classify(
            pay,
            [
                self.component(1, "-50", "loan_principal", loan_id=l["id"]),
                self.component(2, "-5", "operating_expense"),
            ],
        )
        cr = self.register(
            "refunds",
            self.refund_body(revenue, self.movement("-20", "refund_revenue", day="02")),
        )
        sr = self.register(
            "refunds",
            self.refund_body(
                expense, self.movement("10", "refund_expense", day="02"), "supplier"
            ),
        )
        self.assertEqual(Tx.objects.count(), 8)
        bank, c = self.balance(), self.balance(cash["id"])
        actual = {
            "USD_bank_closing": D(bank["amount"]),
            "USD_cash_closing": D(c["amount"]),
            "owned_USD": D(bank["amount"]) + D(c["amount"]),
            "gross_inflows": D(bank["inflows"]) + D(c["inflows"]),
            "gross_outflows": abs(D(bank["outflows"]) + D(c["outflows"])),
            "net_cash": D(bank["net"]) + D(c["net"]),
            "borrowed_principal": D(self.loan_info(l)["principal_outstanding"]),
            "remaining_customer": D(cr["remaining_refundable"]),
            "remaining_supplier": D(sr["remaining_refundable"]),
        }
        parts = Part.objects.filter(
            revision=__import__("django.db.models", fromlist=["F"]).F(
                "transaction__current_revision"
            )
        )
        operating_revenue = sum(
            p.amount for p in parts if p.kind == "operating_revenue"
        ) - sum(
            x.amount_original_currency
            for x in Refund.objects.filter(kind="customer", state="matched")
        )
        operating_expense = -sum(
            p.amount for p in parts if p.kind == "operating_expense"
        ) - sum(
            x.amount_original_currency
            for x in Refund.objects.filter(kind="supplier", state="matched")
        )
        surplus = operating_revenue - operating_expense
        actual.update(
            adjusted_revenue=operating_revenue,
            adjusted_expense=operating_expense,
            surplus=surplus,
            margin_percent=(surplus / operating_revenue * 100).quantize(
                D(".01"), rounding=ROUND_HALF_EVEN
            ),
        )
        for k, val in actual.items():
            self.assertEqual(val, D(O[k]), k)

    def test_same_currency_fee_unmatch_reason_history_and_durable_replay(self):
        a, b = self.pair()
        self.movement("-5", "operating_expense")
        key = str(uuid4())
        body = dict(from_transaction_id=a["id"], to_transaction_id=b["id"])
        link = self.register("transfers", body, key)
        self.assertEqual(self.balance()["net"], "-505.00")
        self.assertEqual(self.balance(b["account_id"])["net"], "500.00")
        self.assertEqual(self.corr("transfers", link, {"reason": " "}).status_code, 400)
        self.assertEqual(
            self.corr("transfers", link, {"reason": "Wrong pair"}, 9).status_code, 412
        )
        v = self.must(
            self.corr("transfers", link, {"reason": "Documented unmatch"}), 200
        )
        self.assertEqual([x["action"] for x in v["history"]], ["matched", "unmatched"])
        WriteReceipt.objects.update(expires_at=timezone.now() - timedelta(days=1))
        self.assertEqual(self.register("transfers", body, key)["state"], "unmatched")
        self.assertEqual(self.link(a, b)["state"], "matched")
        self.assertEqual(Tx.objects.count(), 3)

    def test_cross_currency_execution_rate_precision_and_no_group_fx(self):
        eur = self.create(name="Euro", currency="EUR", opening_balance="0")
        a = self.movement("-110", "transfer")
        b = self.movement("100", "transfer", eur)
        body = dict(from_transaction_id=a["id"], to_transaction_id=b["id"])
        for rate in (None, "0", "-1", "1e0", "1.100000000000001", "9"):
            self.assertIn(
                self.post(
                    self.prefix + "/transfers", body | {"actual_rate": rate}
                ).status_code,
                (400, 409),
            )
        t = self.link(a, b, actual_rate="1.10")
        self.movement("-2", "operating_expense")
        self.assertEqual(t["rate_direction"], "source_per_destination")
        self.assertEqual(self.balance()["net"], O["cross"]["USD"])
        self.assertEqual(self.balance(eur["id"])["net"], O["cross"]["EUR"])

    def test_cross_half_even_at_minor_unit_boundary(self):
        eur = self.create(name="Euro", currency="EUR", opening_balance="0")
        a = self.movement("-1.00", "transfer")
        b = self.movement("1", "transfer", eur)
        self.assertEqual(self.link(a, b, actual_rate="1.005")["state"], "matched")

    def test_transfer_invalid_and_pending_or_compensation(self):
        a = self.movement("-4", "transfer")
        b = self.movement("4", "transfer")
        c = self.create(name="Other", opening_balance="0")
        d = self.movement("3", "transfer", c)
        un = self.create_tx("4", account_id=c["id"])
        for x, y in ((a, b), (a, d), (a, un), (d, a), (a, a)):
            self.assertEqual(
                self.post(
                    self.prefix + "/transfers",
                    dict(from_transaction_id=x["id"], to_transaction_id=y["id"]),
                ).status_code,
                409,
            )

    def test_processor_gross_fee_and_payout_no_double_revenue(self):
        proc = self.create(name="Processor", type="processor", opening_balance="0")
        self.movement("100", "operating_revenue", proc)
        self.movement("-3", "operating_expense", proc)
        a = self.movement("-97", "transfer", proc)
        b = self.movement("97", "transfer")
        link = self.link(a, b)
        self.assertTrue(link["processor_payout"])
        self.assertEqual(self.balance(proc["id"])["amount"], O["processor_closing"])
        self.assertEqual(self.balance()["net"], O["payout_bank_delta"])
        self.assertEqual(Tx.objects.count(), 4)

    def test_partial_multiple_refund_limits_and_clear_historical_link(self):
        a = self.movement("200", "operating_revenue")
        x = self.movement("-20", "refund_revenue")
        y = self.movement("-30", "refund_revenue")
        first = self.register("refunds", self.refund_body(a, x))
        second = self.register("refunds", self.refund_body(a, y))
        self.assertEqual(second["remaining_refundable"], "150.00")
        z = self.movement("-151", "refund_revenue")
        self.assertEqual(
            self.post(self.prefix + "/refunds", self.refund_body(a, z)).status_code, 409
        )
        self.must(
            self.corr("refunds", first, {"reason": "Duplicate statement reference"}),
            200,
        )
        self.assertEqual(
            self.client.get(self.tx + "/" + a["id"]).json()["refundable_components"][0][
                "remaining"
            ],
            "170.00",
        )
        self.assertEqual(
            self.client.get(self.tx + "/" + x["id"]).json()["unresolved_kinds"],
            ["refund_revenue"],
        )

    def test_refunds_scope_dates_original_component_and_sign(self):
        a = self.movement("200", "operating_revenue", day="03")
        b = self.movement("-20", "refund_revenue", day="01")
        self.assertEqual(
            self.post(self.prefix + "/refunds", self.refund_body(a, b)).status_code, 409
        )
        b = self.movement("-20", "refund_revenue", day="04")
        for ov in (
            {"amount_original_currency": "19"},
            {"kind": "supplier"},
            {"original_component_no": 6},
            {"original_revision": 1},
        ):
            self.assertIn(
                self.post(
                    self.prefix + "/refunds", self.refund_body(a, b) | ov
                ).status_code,
                (409, 412),
            )
        eur = self.create(name="Euro", currency="EUR", opening_balance="0")
        e = self.movement("-20", "refund_revenue", eur, day="04")
        self.assertEqual(
            self.post(self.prefix + "/refunds", self.refund_body(a, e)).status_code, 409
        )

    def test_links_freeze_classification_and_void_not_cash(self):
        a, b = self.pair()
        t = self.link(a, b)
        for original in (a, b):
            x = self.client.get(self.tx + "/" + original["id"]).json()
            self.assertGreater(x["revision"], original["revision"])
            self.assertEqual(
                self.set_class(
                    x, [self.component(1, x["amount"], "nonoperating_cash")]
                ).status_code,
                409,
            )
            self.assertEqual(
                self.post(
                    self.tx + "/" + x["id"] + "/void",
                    {"reason": "Duplicate receipt"},
                    rev=x["revision"],
                ).status_code,
                409,
            )
        self.must(self.corr("transfers", t, {"reason": "Incorrect transfer"}), 200)
        a = self.client.get(self.tx + "/" + a["id"]).json()
        self.assertEqual(
            self.set_class(
                a, [self.component(1, a["amount"], "nonoperating_cash")]
            ).status_code,
            201,
        )

    def test_lent_split_and_history_comes_from_current_allocations(self):
        l = self.loan(direction="lent")
        self.movement("-400", "loan_principal", loan_id=l["id"])
        p = self.create_tx("110", effective_at="2024-04-02T00:00:00Z")
        p = self.classify(
            p,
            [
                self.component(1, "100", "loan_principal", loan_id=l["id"]),
                self.component(2, "10", "nonoperating_cash"),
            ],
        )
        self.assertEqual(
            self.loan_info(l)["principal_outstanding"], O["lent_principal"]
        )
        self.assertEqual(self.balance()["net"], O["lent_net_cash"])
        self.assertEqual(len(self.loan_info(l)["principal_history"]), 2)
        self.classify(
            p,
            [
                self.component(1, "100", "loan_principal", loan_id=l["id"]),
                self.component(2, "10", "nonoperating_cash"),
            ],
        )
        self.assertEqual(self.loan_info(l)["principal_outstanding"], "300.00")
        self.assertEqual(len(self.loan_info(l)["principal_history"]), 2)

    def test_loan_opening_is_stock_close_rules_and_retries(self):
        key = str(uuid4())
        body = self.loan_body(opening_principal="25")
        l = self.register("loans", body, key)
        self.assertEqual(Tx.objects.count(), 0)
        self.assertEqual(
            self.corr(
                "loans", l, dict(status="closed", reason="Close out")
            ).status_code,
            409,
        )
        WriteReceipt.objects.update(expires_at=timezone.now() - timedelta(days=5))
        self.assertEqual(self.register("loans", body, key)["id"], l["id"])
        self.assertNotEqual(self.register("loans", body)["id"], l["id"])
        self.assertEqual(
            self.post(
                self.prefix + "/loans", body | {"name": "Other"}, key=key
            ).status_code,
            409,
        )
        self.movement("-25", "loan_principal", loan_id=l["id"])
        new = self.loan_info(l)
        self.assertEqual(new["principal_outstanding"], "0.00")
        new = self.must(
            self.corr("loans", new, dict(name="Reviewed", reason="Verified terms")), 200
        )
        self.must(self.corr("loans", new, dict(status="closed", reason="Settled")), 200)
        t = self.create_tx("10")
        self.assertEqual(
            self.set_class(
                t, [self.component(1, "10", "loan_principal", loan_id=l["id"])]
            ).status_code,
            409,
        )

    def test_backdated_overpayment_reassignment_and_void_reject(self):
        l = self.loan()
        m = self.loan()
        p = self.movement("75", "loan_principal", day="02", loan_id=l["id"])
        self.movement("-50", "loan_principal", day="03", loan_id=l["id"])
        bad = self.create_tx("-1", effective_at="2024-04-01T00:00:00Z")
        for t, parts in (
            (bad, [self.component(1, "-1", "loan_principal", loan_id=l["id"])]),
            (p, [self.component(1, "75", "operating_revenue")]),
            (p, [self.component(1, "75", "loan_principal", loan_id=m["id"])]),
        ):
            self.assertEqual(self.set_class(t, parts).status_code, 409)
        self.assertEqual(
            self.post(
                self.tx + "/" + p["id"] + "/void",
                {"reason": "incorrect"},
                rev=p["revision"],
            ).status_code,
            409,
        )
        self.assertEqual(self.loan_info(l)["principal_outstanding"], "25.00")

    def test_currency_minor_units_and_invalid_loan_associations(self):
        for c, good, bad in (
            ("JPY", "100", "100.1"),
            ("USD", "0.05", "0.005"),
            ("KWD", "1.005", "1.0005"),
        ):
            l = self.loan(currency=c, opening_principal=good)
            self.assertEqual(D(l["opening_principal"]), D(good))
            self.assertEqual(
                self.post(
                    self.prefix + "/loans",
                    self.loan_body(currency=c, opening_principal=bad),
                ).status_code,
                400,
            )
        for bad in ("-1", "NaN", "1e2", "Infinity", "10000000000000000"):
            self.assertEqual(
                self.post(
                    self.prefix + "/loans", self.loan_body(opening_principal=bad)
                ).status_code,
                400,
            )
        l = self.loan(currency="EUR")
        t = self.create_tx("15")
        self.assertEqual(
            self.set_class(
                t, [self.component(1, "15", "loan_principal", loan_id=l["id"])]
            ).status_code,
            409,
        )
        self.assertEqual(
            self.set_class(
                t, [self.component(1, "15", "owner_equity", loan_id=l["id"])]
            ).status_code,
            400,
        )

    def test_access_scoping_readonly_and_atomic_audit(self):
        self.client.force_login(self.editor)
        l = self.loan()
        a, b = self.pair()
        link = self.link(a, b)
        for name in ("loan.created", "transfer.matched"):
            self.assertTrue(
                AuditLog.objects.filter(organization=self.org, action=name).exists()
            )
        self.client.force_login(self.viewer)
        for w in ("transfers", "refunds", "loans"):
            self.assertEqual(self.client.get(self.prefix + "/" + w).status_code, 200)
            self.assertEqual(self.post(self.prefix + "/" + w, {}).status_code, 403)
        self.assertEqual(
            self.corr("transfers", link, dict(reason="Test")).status_code, 403
        )
        self.client.force_login(self.other)
        self.assertEqual(
            self.client.get(self.prefix + "/loans/" + l["id"]).status_code, 404
        )
        self.client.force_login(self.editor)
        Member.objects.filter(organization=self.org, user=self.editor).update(
            state="revoked"
        )
        self.assertEqual(
            self.post(self.prefix + "/loans", self.loan_body()).status_code, 404
        )
        self.client.force_login(self.owner)
        with patch(
            "apps.accounts.services.log",
            side_effect=RuntimeError("artificial rollback"),
        ):
            with self.assertRaises(RuntimeError):
                self.loan()
        self.assertEqual(Loan.objects.count(), 1)

    def test_all_ten_operations_and_candidate_schema(self):
        root = "/organizations/{orgId}"

        def check(verb, path, pattern, body=None, revision=None):
            op = SPEC["paths"][root + pattern][verb]

            def valid(data, schema):
                Draft202012Validator(
                    schema,
                    resolver=RefResolver.from_schema(SPEC),
                    format_checker=FormatChecker(),
                ).validate(data)

            if body is not None:
                valid(body, op["requestBody"]["content"]["application/json"]["schema"])
            h = {"HTTP_IDEMPOTENCY_KEY": str(uuid4())}
            if revision:
                h["HTTP_IF_MATCH"] = f'"{revision}"'
            r = getattr(self.client, verb)(
                self.prefix + path,
                **(
                    {"data": body, "content_type": "application/json"}
                    if body is not None
                    else {}
                ),
                **h,
            )
            status = 201 if verb == "post" else 200
            v = self.must(r, status)
            valid(
                v, op["responses"][str(status)]["content"]["application/json"]["schema"]
            )
            return v

        a, b = self.pair()
        self.assertEqual(
            len(
                self.client.get(self.tx, {"candidate": "transfer_out"}).json()["items"]
            ),
            1,
        )
        x = check(
            "post",
            "/transfers",
            "/transfers",
            dict(from_transaction_id=a["id"], to_transaction_id=b["id"]),
        )
        self.assertFalse(
            self.client.get(self.tx, {"candidate": "transfer_out"}).json()["items"]
        )
        check("get", "/transfers", "/transfers")
        check(
            "delete",
            "/transfers/" + x["id"],
            "/transfers/{id}",
            {"reason": "Wrong pair"},
            1,
        )
        a = self.movement("10", "operating_revenue")
        b = self.movement("-5", "refund_revenue")
        x = check("post", "/refunds", "/refunds", self.refund_body(a, b))
        check("get", "/refunds", "/refunds")
        check("delete", "/refunds/" + x["id"], "/refunds/{id}", {"reason": "Check"}, 1)
        l = check("post", "/loans", "/loans", self.loan_body())
        check("get", "/loans", "/loans")
        check("get", "/loans/" + l["id"], "/loans/{id}")
        check(
            "patch",
            "/loans/" + l["id"],
            "/loans/{id}",
            {"reason": "Completed", "status": "closed"},
            1,
        )

    def test_actor_cannot_replay_after_revocation_or_as_viewer(self):
        k = str(uuid4())
        self.register("loans", self.loan_body(), k)
        Member.objects.filter(organization=self.org, user=self.owner).update(
            role="viewer"
        )
        self.assertEqual(
            self.post(self.prefix + "/loans", self.loan_body(), key=k).status_code, 403
        )

    def test_pagination_filters_and_stale_updates(self):
        l = self.loan()
        self.loan(direction="lent")
        uri = self.prefix + "/loans"
        p = self.client.get(uri, {"limit": 1}).json()
        q = self.client.get(
            uri, {"limit": 1, "cursor": p["meta"]["next_cursor"]}
        ).json()
        self.assertNotEqual(p["items"][0]["id"], q["items"][0]["id"])
        self.assertEqual(
            len(self.client.get(uri, {"direction": "lent"}).json()["items"]), 1
        )
        self.assertEqual(
            self.corr(
                "loans", l, {"name": "Different", "reason": "Test"}, 9
            ).status_code,
            412,
        )
        self.assertEqual(
            self.client.get(
                self.prefix + "/refunds",
                {"from": "2024-02-01", "to_exclusive": "2024-01-01"},
            ).status_code,
            400,
        )


class DatabaseTests(Cases, TransactionTestCase):
    def check_db(self, fn):
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                fn()
                with connection.cursor() as cur:
                    cur.execute("SET CONSTRAINTS ALL IMMEDIATE")

    def test_raw_cross_tenant_link_and_immutable_evidence(self):
        a, b = self.pair()
        kw = dict(
            organization=self.org2,
            author=self.owner,
            event_id=uuid4(),
            payload_digest="a" * 64,
            from_transaction_id=a["id"],
            to_transaction_id=b["id"],
        )
        self.check_db(lambda: Transfer.objects.create(**kw))
        row = self.link(a, b)
        self.check_db(
            lambda: Transfer.objects.filter(pk=row["id"]).update(
                reason="rewriting history"
            )
        )
        self.check_db(lambda: Transfer.objects.filter(pk=row["id"]).delete())

    def test_direct_database_refund_limit_and_linked_void_guard(self):
        a = self.movement("100", "operating_revenue")
        b = self.movement("-80", "refund_revenue")
        self.register("refunds", self.refund_body(a, b))
        x = self.movement("-30", "refund_revenue")
        piece = Part.objects.get(transaction_id=a["id"], revision=a["current_revision"])
        self.check_db(
            lambda: Refund.objects.create(
                organization=self.org,
                original_transaction_id=a["id"],
                refund_transaction_id=x["id"],
                original_allocation=piece,
                kind="customer",
                amount_original_currency=D(30),
                author=self.owner,
                event_id=uuid4(),
                payload_digest="b" * 64,
            )
        )
        self.check_db(
            lambda: Tx.objects.filter(pk=a["id"]).update(current_revision=3, revision=3)
        )

    def test_direct_loan_reference_and_negative_principal_commit(self):
        l = self.loan(opening_principal="5")
        t = self.create_tx("-8")

        def forge(kind, org):
            Tx.objects.filter(pk=t["id"]).update(current_revision=2, revision=2)
            Part.objects.create(
                organization=org,
                transaction_id=t["id"],
                revision=2,
                component_no=1,
                amount=D("-8"),
                kind=kind,
                loan_id=l["id"],
                author=self.owner,
                reason="Synthetic invalid",
            )

        for k, o in (
            ("loan_principal", self.org),
            ("operating_expense", self.org),
            ("loan_principal", self.org2),
        ):
            self.check_db(lambda: forge(k, o))
        self.assertEqual(self.loan_info(l)["principal_outstanding"], "5.00")

    def run_pair(self, f, g):
        barrier = Barrier(2)

        def run(fn):
            close_old_connections()
            try:
                barrier.wait(10)
                try:
                    return fn()
                except APIException as e:
                    return e.status_code
                except IntegrityError:
                    return "db-rejected"
            finally:
                close_old_connections()

        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = [pool.submit(run, z) for z in (f, g)]
            return [x.result(20) for x in futures]

    def test_concurrent_excessive_refunds_and_direct_database_writes(self):
        a = self.movement("100", "operating_revenue")
        x = self.movement("-70", "refund_revenue")
        y = self.movement("-60", "refund_revenue")

        def form(t):
            return lambda: r.create(
                self.owner,
                self.org.id,
                "refunds",
                self.refund_body(a, t),
                str(uuid4()),
                uuid4(),
            )["state"]

        self.assertCountEqual(self.run_pair(form(x), form(y)), ["matched", 409])
        a2 = self.movement("100", "operating_revenue")
        x = self.movement("-70", "refund_revenue")
        y = self.movement("-60", "refund_revenue")
        part = Part.objects.get(
            transaction_id=a2["id"], revision=a2["current_revision"]
        )

        def direct(t):
            return lambda: Refund.objects.create(
                organization=self.org,
                author=self.owner,
                event_id=uuid4(),
                payload_digest="2" * 64,
                original_transaction_id=a2["id"],
                refund_transaction_id=t["id"],
                original_allocation=part,
                amount_original_currency=abs(D(t["amount"])),
                kind="customer",
            ).state

        self.assertCountEqual(
            self.run_pair(direct(x), direct(y)), ["matched", "db-rejected"]
        )

    def test_concurrent_repayments_and_identical_creation_keys(self):
        key = str(uuid4())
        f = lambda: r.create(
            self.owner,
            self.org.id,
            "loans",
            self.loan_body(opening_principal="100"),
            key,
            uuid4(),
        )["id"]
        ids = self.run_pair(f, f)
        self.assertEqual(ids[0], ids[1])
        x = self.create_tx("-60")
        y = self.create_tx("-70")

        def allocate(t):
            return lambda: s.classify(
                self.owner,
                self.org.id,
                t["id"],
                dict(
                    expected_revision=1,
                    allocations=[
                        self.component(1, t["amount"], "loan_principal", loan_id=ids[0])
                    ],
                    reason="Repayment",
                ),
                '"1"',
                str(uuid4()),
                uuid4(),
            )["revision"]

        self.assertCountEqual(self.run_pair(allocate(x), allocate(y)), [2, 409])

    def test_concurrent_matching_identical_or_opposing_writers(self):
        a, b = self.pair()
        body = dict(from_transaction_id=a["id"], to_transaction_id=b["id"])

        def match():
            return r.create(
                self.owner, self.org.id, "transfers", body, str(uuid4()), uuid4()
            )["state"]

        self.assertCountEqual(self.run_pair(match, match), ["matched", 409])
        self.assertEqual(Transfer.objects.count(), 1)

    def test_link_racing_void_has_exactly_one_authoritative_outcome(self):
        a, b = self.pair()

        def match():
            return r.create(
                self.owner,
                self.org.id,
                "transfers",
                dict(from_transaction_id=a["id"], to_transaction_id=b["id"]),
                str(uuid4()),
                uuid4(),
            )["state"]

        def void():
            return s.void(
                self.editor,
                self.org.id,
                a["id"],
                {"reason": "Incorrect event"},
                f'"{a["revision"]}"',
                str(uuid4()),
                uuid4(),
            )["status"]

        results = self.run_pair(match, void)
        self.assertTrue(409 in results or 412 in results)
        if "matched" in results:
            self.assertEqual(Tx.objects.get(pk=a["id"]).status, "posted")
        else:
            self.assertIn("voided", results)
            self.assertFalse(Transfer.objects.exists())

    def test_link_racing_reclassification_serialize(self):
        a, b = self.pair()
        body = dict(from_transaction_id=a["id"], to_transaction_id=b["id"])

        def link():
            return r.create(
                self.owner, self.org.id, "transfers", body, str(uuid4()), uuid4()
            )["state"]

        def classify():
            return s.classify(
                self.editor,
                self.org.id,
                a["id"],
                dict(
                    expected_revision=a["current_revision"],
                    allocations=[self.component(1, a["amount"], "nonoperating_cash")],
                    reason="Correction",
                ),
                f'"{a["revision"]}"',
                str(uuid4()),
                uuid4(),
            )["revision"]

        out = self.run_pair(link, classify)
        self.assertTrue(409 in out or 412 in out)
        self.assertEqual(Transfer.objects.exists(), "matched" in out)

    def test_waiting_relationship_writer_rechecks_active_membership(self):
        from threading import Event
        from apps.organizations.services import locked_org

        started = Event()

        def job():
            close_old_connections()
            started.set()
            try:
                r.create(
                    self.editor,
                    self.org.id,
                    "loans",
                    self.loan_body(),
                    str(uuid4()),
                    uuid4(),
                )
            except APIException as e:
                return e.status_code
            finally:
                close_old_connections()

        with ThreadPoolExecutor(max_workers=1) as pool:
            with transaction.atomic():
                locked_org(self.org.id)
                f = pool.submit(job)
                self.assertTrue(started.wait(5))
                Member.objects.filter(organization=self.org, user=self.editor).update(
                    state="revoked"
                )
            self.assertEqual(f.result(timeout=12), 404)
        self.assertFalse(Loan.objects.exists())

    def test_loan_opening_boundary_respects_frozen_local_timezone(self):
        self.org.timezone = "Asia/Bishkek"
        self.org.save(update_fields=["timezone"])
        l = self.loan(opening_date="2024-04-02")
        too_early = self.create_tx("10", effective_at="2024-04-01T17:59:59Z")
        right = self.create_tx("10", effective_at="2024-04-01T18:00:00Z")
        self.assertEqual(
            self.set_class(
                too_early, [self.component(1, "10", "loan_principal", loan_id=l["id"])]
            ).status_code,
            409,
        )
        self.classify(
            right, [self.component(1, "10", "loan_principal", loan_id=l["id"])]
        )
        self.assertEqual(self.loan_info(l)["principal_outstanding"], "10.00")

    def test_refund_full_component_in_own_period_and_remaining_zero(self):
        original = self.create_tx("200")
        original = self.classify(
            original,
            [
                self.component(1, "120", "operating_revenue"),
                self.component(2, "80", "owner_equity"),
            ],
        )
        credit = self.movement("-120", "refund_revenue", day="02")
        link = self.register("refunds", self.refund_body(original, credit))
        self.assertEqual(link["remaining_refundable"], "0.00")
        uri = self.prefix + "/refunds"
        self.assertEqual(
            self.client.get(
                uri, {"from": "2024-04-02", "to_exclusive": "2024-04-03"}
            ).json()["items"][0]["id"],
            link["id"],
        )
        self.assertEqual(
            self.client.get(
                uri, {"from": "2024-04-01", "to_exclusive": "2024-04-02"}
            ).json()["items"],
            [],
        )
        self.assertEqual(
            self.set_class(
                self.client.get(self.tx + "/" + original["id"]).json(),
                [self.component(1, "200", "operating_revenue")],
            ).status_code,
            409,
        )
        before = self.balance()
        self.must(
            self.corr("refunds", link, {"reason": "Incorrect credit allocation"}), 200
        )
        self.assertEqual(self.balance()["amount"], before["amount"])

    def test_owner_equity_and_asset_intent_do_not_create_financial_relationships(self):
        for amount, kind in (
            ("50", "owner_equity"),
            ("-20", "owner_equity"),
            ("-11", "asset_purchase"),
            ("3", "nonoperating_cash"),
        ):
            t = self.movement(amount, kind)
            self.assertEqual(t["unresolved_kinds"], [])
            self.assertEqual(t["relationships"], [])
        self.assertEqual(self.balance()["net"], "22.00")
        self.assertEqual(Tx.objects.count(), 4)

    def test_cross_workspace_mutation_does_not_return_sensitive_content(self):
        l = self.loan()
        a, b = self.pair()
        link = self.link(a, b)
        self.client.force_login(self.other)
        for path in ("/transfers", "/refunds", "/loans", "/loans/" + l["id"]):
            resp = self.client.get(self.prefix + path)
            self.assertEqual(resp.status_code, 404)
            self.assertNotIn("Synthetic bridge loan", resp.content.decode())
        self.assertEqual(
            self.corr("transfers", link, {"reason": "Wrong workspace"}).status_code, 404
        )
        self.assertEqual(
            self.post(self.prefix + "/loans", self.loan_body()).status_code, 404
        )

    def test_compensated_movements_and_unclassified_net_payout_never_eligible(self):
        a, b = self.pair()
        v = self.must(
            self.post(
                self.tx + "/" + a["id"] + "/void",
                {"reason": "Wrong event"},
                rev=a["revision"],
            )
        )
        for aid in (a["id"], v["compensation_id"]):
            self.assertEqual(
                self.post(
                    self.prefix + "/transfers",
                    dict(from_transaction_id=aid, to_transaction_id=b["id"]),
                ).status_code,
                409,
            )
        un = self.create_tx("97")
        self.assertEqual(un["classification_state"], "unclassified")
        self.assertEqual(un["relationships"], [])
        self.assertEqual(
            self.client.get(self.tx, {"candidate": "transfer_out"}).json()["items"], []
        )

    def test_loan_without_currency_account_still_locks_minor_units(self):
        from apps.fx.models import Currency

        self.loan(currency="KWD", opening_principal="0.001")
        self.check_db(lambda: Currency.objects.filter(pk="KWD").update(minor_units=2))
        self.assertEqual(Currency.objects.get(pk="KWD").minor_units, 3)

    def test_match_and_unmatch_change_etag_without_posting_or_reclassifying(self):
        a, b = self.pair()
        url = self.tx + "/" + a["id"]
        before = self.client.get(url)
        v0 = before.json()["revision"]
        c0 = before.json()["current_revision"]
        t = self.link(a, b)
        mid = self.client.get(url)
        self.assertEqual(mid["ETag"], f'"{v0+1}"')
        self.assertEqual(
            self.set_class(a, [self.component(1, a["amount"], "transfer")]).status_code,
            412,
        )
        self.must(self.corr("transfers", t, {"reason": "Evidence corrected"}), 200)
        end = self.client.get(url)
        self.assertEqual(end["ETag"], f'"{v0+2}"')
        self.assertEqual(end.json()["current_revision"], c0)
        self.assertEqual(Tx.objects.count(), 2)
