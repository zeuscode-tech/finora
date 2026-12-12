"""Public HTTP contract, synthetic native ledger oracles and direct PostgreSQL constraints."""

import json
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta, datetime, timezone as tz
from decimal import Decimal
from threading import Barrier, Event
from uuid import uuid4
from unittest.mock import patch
from django.db import transaction, connection, IntegrityError, close_old_connections
from django.test import TestCase, TransactionTestCase
from django.utils import timezone
from jsonschema import Draft202012Validator, FormatChecker, RefResolver
from rest_framework.exceptions import APIException
from tests.test_accounts import FinancialFixture
from tests.test_contract import SPEC
from apps.accounts.models import WriteReceipt, FinancialAccount
from apps.organizations.models import OrganizationMembership
from apps.organizations.services import locked_org
from apps.audit.models import AuditLog
from apps.finance import services as s
from apps.finance.models import (
    TransactionCategory as Cat,
    TransactionClassification as Part,
)
from apps.ingestion.models import Transaction as Tx, TransactionSource as Src

ORACLE = json.loads(
    (
        Path(__file__).resolve().parents[2]
        / "tests/fixtures/stage-05-2-native-oracle.json"
    ).read_text()
)


class Base(FinancialFixture):
    def setUp(self):
        super().setUp()
        self.a = self.create()
        self.prefix = self.base.rsplit("/", 1)[0]
        self.tx = self.prefix + "/transactions"
        self.cats = self.prefix + "/categories"

    def payload_for(self, amount="200", **kw):
        return (
            dict(
                account_id=self.a["id"],
                currency="USD",
                amount=amount,
                effective_at="2024-04-01T00:00:00Z",
                description="Synthetic event",
                **{},
            )
            | kw
        )

    def post(self, path, body, key=None, rev=None):
        h = {"HTTP_IDEMPOTENCY_KEY": key or str(uuid4())}
        if rev is not None:
            h["HTTP_IF_MATCH"] = f'"{rev}"'
        return self.client.post(path, body, content_type="application/json", **h)

    def must(self, response, code=201):
        self.assertEqual(response.status_code, code, response.content)
        return response.json()

    def create_tx(self, amount="200", **kw):
        return self.must(self.post(self.tx, self.payload_for(amount, **kw)))

    def set_class(self, t, pieces, **kw):
        return self.post(
            self.tx + "/" + t["id"] + "/classifications",
            {
                "expected_revision": t["current_revision"],
                "allocations": pieces,
                "reason": "Documented correction",
            }
            | kw,
            rev=t["revision"],
        )

    def component(self, n, v, k, **more):
        return dict(component_no=n, amount=v, kind=k, **more)

    def balance(self, aid=None, **q):
        return self.client.get(self.base + "/" + (aid or self.a["id"]), q).json()[
            "ledger_balance"
        ]


class PostingTests(Base, TestCase):
    def test_independent_literal_oracle(self):
        a, b, c, d, e = (ORACLE[k] for k in "ABCDE")
        inc = self.create_tx(a["movements"][0])
        self.create_tx(a["movements"][1])
        self.assertEqual(
            (self.balance()["net"], self.balance()["amount"]), (a["net"], a["closing"])
        )
        self.must(self.observe(self.a["id"], amount=b["observed"]))
        self.assertEqual(self.balance()["amount"], b["closing"])
        void = self.must(
            self.post(
                self.tx + "/" + inc["id"] + "/void", {"reason": "Oracle C"}, rev=1
            )
        )
        self.assertEqual(
            self.client.get(self.tx + "/" + void["compensation_id"]).json()["amount"],
            c["reversal"],
        )
        self.assertEqual(self.balance()["amount"], c["after"])
        eur = self.create(currency=d["currency"], opening_balance=d["opening"])
        self.create_tx(d["movements"][0], currency=d["currency"], account_id=eur["id"])
        self.assertEqual(self.balance(eur["id"])["amount"], d["closing"])
        evt = self.create_tx(e["movement"])
        n = self.balance()["amount"]
        self.must(
            self.set_class(
                evt,
                [
                    self.component(1, e["components"][0], "loan_principal"),
                    self.component(2, e["components"][1], "operating_expense"),
                ],
            )
        )
        self.assertEqual(self.balance()["amount"], n)

    def test_oracles_a_b_c_and_historical_cutoff(self):
        inc = self.create_tx()
        self.create_tx("-80")
        self.assertEqual(self.balance()["amount"], "1120.00")
        self.must(self.observe(self.a["id"], amount="1100"))
        a = self.client.get(self.base + "/" + self.a["id"]).json()
        self.assertEqual(
            (
                a["ledger_balance"]["amount"],
                a["observed_balance"]["amount"],
                a["reconciliation_status"],
            ),
            ("1120.00", "1100.00", "not_assessed"),
        )
        void = self.must(
            self.post(
                self.tx + "/" + inc["id"] + "/void", {"reason": "Wrong entry"}, rev=1
            )
        )
        at = datetime.fromisoformat(void["voided_at"])
        self.assertEqual(
            self.balance(as_of=(at - timedelta(microseconds=1)).isoformat())["amount"],
            "1120.00",
        )
        self.assertEqual(self.balance(as_of=at.isoformat())["amount"], "920.00")
        rev = self.client.get(self.tx + "/" + void["compensation_id"]).json()
        self.assertEqual(
            (rev["amount"], rev["reverses_id"], rev["classification_state"]),
            ("-200.00", inc["id"], "unclassified"),
        )
        self.assertEqual(self.balance()["inflows"], "200.00")
        self.assertEqual(self.balance()["outflows"], "-280.00")

    def test_oracle_d_separates_currencies(self):
        eur = self.create(currency="EUR", opening_balance="500")
        self.create_tx("100", account_id=eur["id"], currency="EUR")
        self.assertEqual(self.balance(eur["id"])["amount"], "600.00")
        self.assertEqual(
            {
                v["currency"]: v["amount"]
                for v in self.client.get(self.base).json()["meta"]["ledger_totals"]
            },
            {"EUR": "600.00", "USD": "1000.00"},
        )

    def test_oracle_e_split_partial_complete_historical_correction(self):
        t = self.create_tx("-55")
        old = self.must(
            self.set_class(
                t,
                [
                    self.component(1, "-50", "loan_principal"),
                    self.component(2, "-5", "unclassified"),
                ],
            )
        )["transaction"]
        self.assertEqual(old["classification_state"], "partial")
        new = self.must(
            self.set_class(
                old,
                [
                    self.component(1, "-50", "loan_principal"),
                    self.component(2, "-5", "operating_expense"),
                ],
            )
        )["transaction"]
        self.assertEqual([r["revision"] for r in new["history"]], [1, 2, 3])
        self.assertEqual(new["unresolved_kinds"], ["loan_principal"])
        self.assertEqual(new["classification_state"], "classified")
        self.assertEqual(self.balance()["net"], "-55.00")
        self.assertEqual(
            self.set_class(old, [self.component(1, "-55", "unclassified")]).status_code,
            412,
        )

    def test_permanent_identity_receipt_expiry_and_distinct_identical_events(self):
        event, key = str(uuid4()), str(uuid4())
        b = self.payload_for(event_id=event)
        t = self.must(self.post(self.tx, b, key))
        self.assertEqual(t, self.must(self.post(self.tx, b, key)))
        WriteReceipt.objects.update(expires_at=timezone.now() - timedelta(days=1))
        self.assertEqual(t["id"], self.must(self.post(self.tx, b, key))["id"])
        self.assertEqual(t["id"], self.must(self.post(self.tx, b, str(uuid4())))["id"])
        self.assertEqual(self.post(self.tx, b | {"amount": "201"}).status_code, 409)
        self.assertNotEqual(t["id"], self.create_tx()["id"])
        self.assertEqual((Tx.objects.count(), Src.objects.count()), (2, 2))

    def test_key_fallback_survives_expiry(self):
        key = str(uuid4())
        a = self.must(self.post(self.tx, self.payload_for(), key))
        WriteReceipt.objects.all().delete()
        self.assertEqual(
            a["id"], self.must(self.post(self.tx, self.payload_for(), key))["id"]
        )
        self.assertEqual(
            self.post(self.tx, self.payload_for("201"), key).status_code, 409
        )

    def test_minimum_units_overflow_negative_cash_and_precision(self):
        for k, valid, bad in [
            ("JPY", "-7", "1.0"),
            ("KWD", "-0.001", "1.0000"),
            ("USD", "-0.01", "1.001"),
        ]:
            a = self.create(currency=k, type="cash", opening_balance="0")
            self.create_tx(valid, currency=k, account_id=a["id"])
            self.assertEqual(self.balance(a["id"])["amount"], valid)
            self.assertEqual(
                self.post(
                    self.tx, self.payload_for(bad, currency=k, account_id=a["id"])
                ).status_code,
                400,
            )
        for raw in [
            "0",
            "-0.00",
            1.1,
            "1e2",
            "NaN",
            "Infinity",
            ".10",
            "10000000000000000",
            "1.000000000",
            " 7",
        ]:
            self.assertEqual(self.post(self.tx, self.payload_for(raw)).status_code, 400)
        self.create_tx("9999999999999999.99")
        self.assertEqual(self.balance()["amount"], "10000000000000999.99")
        self.assertEqual(
            self.post(self.tx, self.payload_for(currency="EUR")).status_code, 400
        )

    def test_opening_local_midnight_timezone_stability_and_future(self):
        self.org.timezone = "Asia/Bishkek"
        self.org.save()
        a = self.create(opening_on="2024-04-01")
        self.org.timezone = "America/New_York"
        self.org.save()
        self.assertEqual(
            self.post(
                self.tx,
                self.payload_for(
                    account_id=a["id"], effective_at="2024-03-31T17:59:59Z"
                ),
            ).status_code,
            400,
        )
        t = self.create_tx(account_id=a["id"], effective_at="2024-03-31T18:00:00Z")
        self.assertEqual(
            self.balance(a["id"], as_of=t["effective_at"])["net"], "200.00"
        )
        self.assertEqual(
            self.post(
                self.tx,
                self.payload_for(
                    effective_at=(timezone.now() + timedelta(days=1)).isoformat()
                ),
            ).status_code,
            400,
        )

    def test_actionable_queue_omits_voids_and_reversals(self):
        a = self.create_tx()
        b = self.create_tx("-80")
        self.must(
            self.post(self.tx + "/" + a["id"] + "/void", {"reason": "Duplicate"}, rev=1)
        )
        queued = self.client.get(self.tx, {"needs_classification": "true"}).json()[
            "items"
        ]
        self.assertEqual([item["id"] for item in queued], [b["id"]])
        self.assertEqual(
            self.client.get(self.tx, {"needs_classification": "maybe"}).status_code, 400
        )

    def test_optional_counterparty_is_immutable_and_part_of_event_identity(self):
        event = str(uuid4())
        t = self.create_tx(event_id=event, counterparty="Example supplier")
        self.assertEqual(t["counterparty"], "Example supplier")
        self.assertEqual(
            self.post(
                self.tx, self.payload_for(event_id=event, counterparty="Other supplier")
            ).status_code,
            409,
        )
        with self.assertRaises(IntegrityError), transaction.atomic():
            Tx.objects.filter(pk=t["id"]).update(counterparty="Changed")

    def test_noncontributing_pending(self):
        a = FinancialAccount.objects.get(pk=self.a["id"])
        src = Src.objects.create(
            organization=self.org,
            account=a,
            currency=a.currency,
            original_amount=Decimal("7"),
            event_id=uuid4(),
            fingerprint="1" * 64,
            payload_digest="2" * 64,
            author=self.owner,
        )
        t = Tx.objects.create(
            organization=self.org,
            account=a,
            currency=a.currency,
            amount=7,
            source=src,
            status="pending",
            effective_at=timezone.now(),
            description="Pending fixture",
        )
        Part.objects.create(
            organization=self.org,
            transaction=t,
            amount=7,
            revision=1,
            component_no=1,
            kind="unclassified",
            author=self.owner,
        )
        self.assertEqual(self.balance()["net"], "0.00")
        self.assertEqual(
            self.post(
                self.tx + "/" + str(t.id) + "/void", {"reason": "No"}, rev=1
            ).status_code,
            409,
        )

    def test_void_retries_do_not_duplicate_or_void_compensation(self):
        t = self.create_tx()
        url = self.tx + "/" + t["id"] + "/void"
        k = str(uuid4())
        b = {"reason": "Duplicate entry"}
        a = self.must(self.post(url, b, k, 1))
        self.assertEqual(a, self.must(self.post(url, b, k, 1)))
        self.assertEqual(self.post(url, b, rev=2).status_code, 409)
        self.assertEqual(
            self.post(
                self.tx + "/" + a["compensation_id"] + "/void", b, rev=1
            ).status_code,
            409,
        )
        self.assertEqual(Tx.objects.count(), 2)

    def test_invalid_classification_preserves_original(self):
        t = self.create_tx("-55")
        for parts in [
            [self.component(1, "-54", "unclassified")],
            [
                self.component(1, "1", "unclassified"),
                self.component(2, "-56", "unclassified"),
            ],
            [self.component(1, "-55", "unsupported")],
            [self.component(1, "-55", "loan_principal", loan_id=str(uuid4()))],
            [
                self.component(1, "-50", "unclassified"),
                self.component(1, "-5", "unclassified"),
            ],
            [],
        ]:
            self.assertEqual(self.set_class(t, parts).status_code, 400)
        self.assertEqual(
            self.set_class(
                t, [self.component(1, "-55", "unclassified")], reason=" "
            ).status_code,
            400,
        )
        self.assertEqual(Part.objects.count(), 1)

    def test_categories_active_uniqueness_rename_archive_and_history(self):
        c = self.must(
            self.post(self.cats, {"name": "Sales", "kind": "operating_revenue"})
        )
        self.assertEqual(
            self.post(self.cats, {"name": "SALES", "kind": c["kind"]}).status_code, 409
        )
        self.assertEqual(
            self.post(
                self.cats, {"name": "Unsorted", "kind": "unclassified"}
            ).status_code,
            400,
        )
        t = self.create_tx()
        bad = self.component(1, "200", "operating_expense", category_id=c["id"])
        self.assertEqual(self.set_class(t, [bad]).status_code, 400)
        p = self.component(1, "200", c["kind"], category_id=c["id"])
        t = self.must(self.set_class(t, [p]))["transaction"]
        for rev, name, archive in [(1, "Sales net", False), (2, "Sales net", True)]:
            self.must(
                self.client.patch(
                    self.cats + "/" + c["id"],
                    {"name": name, "archived": archive},
                    content_type="application/json",
                    HTTP_IF_MATCH=f'"{rev}"',
                ),
                200,
            )
        self.assertEqual(self.set_class(t, [p]).status_code, 400)
        self.assertEqual(
            self.client.get(self.tx + "/" + t["id"]).json()["history"][1][
                "allocations"
            ][0]["category_id"],
            c["id"],
        )
        self.must(self.post(self.cats, {"name": "Sales net", "kind": c["kind"]}))

    def test_filters_keyset_and_scoped_read(self):
        a = self.create_tx("3")
        self.create_tx("5", effective_at="2024-04-02T00:00:00Z")
        p = self.client.get(self.tx, {"limit": 1}).json()
        q = self.client.get(
            self.tx, {"cursor": p["meta"]["next_cursor"], "limit": 1}
        ).json()
        self.assertEqual(q["items"][0]["id"], a["id"])
        self.assertEqual(
            len(
                self.client.get(
                    self.tx,
                    {
                        "from": "2024-04-01",
                        "to_exclusive": "2024-04-02",
                        "status": "posted",
                        "kind": "unclassified",
                        "account_id": self.a["id"],
                    },
                ).json()["items"]
            ),
            1,
        )
        for bad in [
            {"limit": 0},
            {"cursor": "invalid"},
            {"from": "today"},
            {"q": "text"},
            {"kind": "other"},
        ]:
            self.assertEqual(self.client.get(self.tx, bad).status_code, 400)

    def test_roles_replay_revocation_and_tenant_boundaries(self):
        key = str(uuid4())
        t = self.must(self.post(self.tx, self.payload_for(), key))
        self.client.force_login(self.viewer)
        self.assertEqual(self.client.get(self.tx + "/" + t["id"]).status_code, 200)
        for url, body in [
            (self.tx, self.payload_for()),
            (self.cats, {}),
            (self.tx + "/" + t["id"] + "/classifications", {}),
            (self.tx + "/" + t["id"] + "/void", {}),
        ]:
            self.assertEqual(self.post(url, body).status_code, 403)
        self.client.force_login(self.other)
        self.assertEqual(self.client.get(self.tx).status_code, 404)
        self.assertEqual(self.post(self.tx, self.payload_for(), key).status_code, 404)
        path = self.tx.replace(str(self.org.id), str(self.org2.id))
        self.assertEqual(self.client.get(path + "/" + t["id"]).status_code, 404)
        self.assertEqual(self.post(path, self.payload_for()).status_code, 404)
        self.client.force_login(self.editor)
        kt = str(uuid4())
        self.must(self.post(self.tx, self.payload_for(), kt))
        OrganizationMembership.objects.filter(
            organization=self.org, user=self.editor
        ).update(state="revoked")
        self.assertEqual(self.post(self.tx, self.payload_for(), kt).status_code, 404)

    def test_archived_account_blocks_new_writes(self):
        t = self.create_tx()
        a = self.client.get(self.base + "/" + self.a["id"]).json()
        self.assertEqual(
            self.patch(a["id"], {"state": "archived"}, rev=a["revision"]).status_code,
            200,
        )
        self.assertEqual(self.post(self.tx, self.payload_for()).status_code, 409)
        self.assertEqual(
            self.set_class(t, [self.component(1, "200", "unclassified")]).status_code,
            409,
        )
        self.assertEqual(
            self.post(
                self.tx + "/" + t["id"] + "/void", {"reason": "Correction"}, rev=1
            ).status_code,
            409,
        )

    def test_atomic_audit_success_and_rollback(self):
        baseline = AuditLog.objects.count()
        with patch(
            "apps.finance.services.base.log", side_effect=RuntimeError("unavailable")
        ):
            with self.assertRaises(RuntimeError):
                self.post(self.tx, self.payload_for())
        self.assertFalse(Tx.objects.exists())
        self.assertFalse(Src.objects.exists())
        self.assertEqual(AuditLog.objects.count(), baseline)
        self.create_tx()
        self.assertTrue(
            {"source.created", "transaction.created", "classification.created"}
            <= set(AuditLog.objects.values_list("action", flat=True))
        )

    def test_all_eight_operations_request_response_contract(self):
        base = "/organizations/{orgId}"

        def checked(method, ref, path, payload=None, status=200, rev=None):
            op = SPEC["paths"][base + ref][method.lower()]

            def check(value, schema):
                Draft202012Validator(
                    schema,
                    resolver=RefResolver.from_schema(SPEC),
                    format_checker=FormatChecker(),
                ).validate(value)

            if payload is not None:
                check(
                    payload, op["requestBody"]["content"]["application/json"]["schema"]
                )
            h = {"HTTP_IDEMPOTENCY_KEY": str(uuid4())}
            if rev:
                h["HTTP_IF_MATCH"] = f'"{rev}"'
            r = getattr(self.client, method.lower())(
                path,
                **(
                    {"data": payload, "content_type": "application/json"}
                    if payload is not None
                    else {}
                ),
                **h,
            )
            v = self.must(r, status)
            check(
                v, op["responses"][str(status)]["content"]["application/json"]["schema"]
            )
            return v

        c = checked(
            "POST",
            "/categories",
            self.cats,
            {"name": "Services", "kind": "operating_revenue"},
            201,
        )
        checked("GET", "/categories", self.cats)
        checked(
            "PATCH",
            "/categories/{id}",
            self.cats + "/" + c["id"],
            {"name": "Other services", "archived": False},
            rev=1,
        )
        t = checked(
            "POST",
            "/transactions",
            self.tx,
            self.payload_for(event_id=str(uuid4())),
            201,
        )
        url = self.tx + "/" + t["id"]
        checked("GET", "/transactions", self.tx)
        checked("GET", "/transactions/{id}", url)
        checked(
            "POST",
            "/transactions/{id}/classifications",
            url + "/classifications",
            {
                "expected_revision": 1,
                "allocations": [
                    self.component(1, "200", "operating_revenue", category_id=c["id"])
                ],
                "reason": "Evidence",
            },
            201,
            1,
        )
        checked(
            "POST",
            "/transactions/{id}/void",
            url + "/void",
            {"reason": "Remove duplicate"},
            201,
            2,
        )
        self.assertEqual(
            set(self.post(self.tx, {}).json()),
            {"code", "request_id", "message", "details"},
        )


class DatabaseAndConcurrency(Base, TransactionTestCase):
    def invalid(self, fn):
        with self.assertRaises(IntegrityError), transaction.atomic():
            fn()
            with connection.cursor() as c:
                c.execute("SET CONSTRAINTS ALL IMMEDIATE")

    def test_database_source_and_posting_immutable(self):
        t = self.create_tx()
        ref = Tx.objects.get(pk=t["id"])
        for fn in [
            lambda: Src.objects.filter(pk=ref.source_id).update(event_id=uuid4()),
            lambda: Tx.objects.filter(pk=ref.pk).update(amount=99),
            lambda: Part.objects.filter(transaction=ref).update(
                kind="operating_expense"
            ),
            lambda: Part.objects.filter(transaction=ref).delete(),
        ]:
            self.invalid(fn)

    def test_database_cross_org_source_and_category_rejected(self):
        t = self.create_tx()
        row = Tx.objects.get(pk=t["id"])
        c = Cat.objects.create(
            organization=self.org2, name="Other", kind="operating_expense"
        )
        self.invalid(
            lambda: Src.objects.create(
                organization=self.org2,
                account=row.account,
                currency=row.currency,
                original_amount=5,
                event_id=uuid4(),
                fingerprint="3" * 64,
                payload_digest="4" * 64,
                author=self.other,
            )
        )

        def cross_component():
            Tx.objects.filter(pk=row.id).update(current_revision=2, revision=2)
            Part.objects.create(
                organization=self.org,
                transaction=row,
                revision=2,
                component_no=1,
                amount=row.amount,
                kind=c.kind,
                category=c,
                author=self.owner,
                reason="test",
            )

        self.invalid(cross_component)

    def test_database_allocation_financial_invariants_at_commit(self):
        t = self.create_tx()
        row = Tx.objects.get(pk=t["id"])

        def direct(v, k="unclassified", cat=None):
            Tx.objects.filter(pk=row.pk).update(current_revision=2, revision=2)
            Part.objects.create(
                organization=self.org,
                transaction=row,
                revision=2,
                component_no=1,
                amount=v,
                kind=k,
                category=cat,
                author=self.owner,
                reason="fixture",
            )

        for v in [199, -200, 0, Decimal("200.001")]:
            self.invalid(lambda: direct(v))
        self.invalid(
            lambda: Tx.objects.filter(pk=row.pk).update(current_revision=2, revision=2)
        )
        self.invalid(
            lambda: Tx.objects.filter(pk=row.pk).update(
                status="voided", voided_at=timezone.now(), revision=2
            )
        )
        self.assertEqual(Tx.objects.get(pk=row.pk).current_revision, 1)

    def test_composite_posting_source_key_rejects_wrong_account_currency_or_amount(
        self,
    ):
        a = FinancialAccount.objects.get(pk=self.a["id"])
        other = FinancialAccount.objects.get(pk=self.create()["id"])
        source = Src.objects.create(
            organization=self.org,
            account=a,
            currency_id="USD",
            original_amount=7,
            event_id=uuid4(),
            fingerprint="8" * 64,
            payload_digest="6" * 64,
            author=self.owner,
        )
        for account, currency, amount in [
            (other, "USD", 7),
            (a, "EUR", 7),
            (a, "USD", 8),
        ]:
            with self.subTest(account=account.id, currency=currency, amount=amount):
                self.invalid(
                    lambda: Tx.objects.create(
                        organization=self.org,
                        account=account,
                        currency_id=currency,
                        amount=amount,
                        source=source,
                        effective_at=timezone.now(),
                        description="Scoped proof",
                    )
                )
        self.assertFalse(Tx.objects.exists())

    def test_database_compensation_cannot_be_duplicated_or_forged(self):
        t = self.create_tx()
        self.must(
            self.post(
                self.tx + "/" + t["id"] + "/void", {"reason": "Correction"}, rev=1
            )
        )
        original = Tx.objects.get(pk=t["id"])
        a = original.account

        def invalid_reversal():
            src = Src.objects.create(
                organization=self.org,
                account=a,
                currency=a.currency,
                original_amount=-original.amount,
                event_id=uuid4(),
                fingerprint="b" * 64,
                payload_digest="e" * 64,
                author=self.owner,
            )
            Tx.objects.create(
                organization=self.org,
                account=a,
                currency=a.currency,
                amount=-original.amount,
                source=src,
                effective_at=timezone.now(),
                description="Second reversal",
                reverses=original,
            )

        self.invalid(invalid_reversal)
        self.assertEqual(Tx.objects.count(), 2)

    def test_competing_void_and_classification_only_one_succeeds(self):
        t = self.create_tx()
        body = {
            "expected_revision": 1,
            "reason": "Review",
            "allocations": [self.component(1, "200", "operating_revenue")],
        }
        adj = lambda: s.classify(
            self.owner, self.org.pk, t["id"], body, '"1"', str(uuid4()), uuid4()
        )
        void = lambda: s.void(
            self.editor,
            self.org.pk,
            t["id"],
            {"reason": "Correction"},
            '"1"',
            str(uuid4()),
            uuid4(),
        )
        self.assertCountEqual([r[0] for r in self.run_pair(adj, void)], ["ok", 412])
        obj = Tx.objects.get(pk=t["id"])
        self.assertEqual(obj.revision, 2)
        self.assertEqual(
            self.balance()["amount"], "1000.00" if obj.status == "voided" else "1200.00"
        )

    def run_pair(self, f, g):
        barrier = Barrier(2)

        def work(fn):
            close_old_connections()
            barrier.wait(timeout=10)
            try:
                return ("ok", fn())
            except APIException as e:
                return (e.status_code, None)
            finally:
                close_old_connections()

        with ThreadPoolExecutor(max_workers=2) as pool:
            jobs = [pool.submit(work, fn) for fn in (f, g)]
            return [x.result(timeout=15) for x in jobs]

    def test_concurrent_permanent_event_and_double_void(self):
        key = str(uuid4())
        f = lambda: s.create(self.owner, self.org.pk, self.payload_for(), key, uuid4())
        out = self.run_pair(f, f)
        self.assertEqual(out[0][1]["id"], out[1][1]["id"])
        self.assertEqual(Tx.objects.count(), 1)
        pk = out[0][1]["id"]

        def v():
            return s.void(
                self.owner,
                self.org.pk,
                pk,
                {"reason": "duplicate"},
                '"1"',
                str(uuid4()),
                uuid4(),
            )

        self.assertCountEqual([x[0] for x in self.run_pair(v, v)], ["ok", 412])
        self.assertEqual(Tx.objects.count(), 2)

    def test_concurrent_classification_replacement(self):
        t = self.create_tx()
        b = {
            "expected_revision": 1,
            "reason": "Reviewed",
            "allocations": [self.component(1, "200", "operating_revenue")],
        }

        def fn():
            return s.classify(
                self.editor, self.org.pk, t["id"], b, '"1"', str(uuid4()), uuid4()
            )

        self.assertCountEqual([x[0] for x in self.run_pair(fn, fn)], ["ok", 412])

    def test_after_competing_revocation_lock_recheck(self):
        started = Event()

        def worker():
            close_old_connections()
            started.set()
            try:
                s.create(
                    self.editor, self.org.pk, self.payload_for(), str(uuid4()), uuid4()
                )
            except APIException as e:
                return e.status_code
            finally:
                close_old_connections()

        with ThreadPoolExecutor(max_workers=1) as pool:
            with transaction.atomic():
                locked_org(self.org.pk)
                job = pool.submit(worker)
                self.assertTrue(started.wait(5))
                OrganizationMembership.objects.filter(
                    organization=self.org, user=self.editor
                ).update(state="revoked")
            self.assertEqual(job.result(timeout=10), 404)
        self.assertFalse(Tx.objects.exists())
