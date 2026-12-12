"""Synthetic fixture tests for exact stocks, real PostgreSQL constraints and scoped APIs."""

from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from decimal import Decimal
from io import StringIO
import threading
from unittest import TestCase as UnitCase, mock, skipUnless
from uuid import uuid4

from django.contrib.auth import get_user_model
from django.core.management import call_command, CommandError
from django.db import connection, transaction, IntegrityError, close_old_connections
from django.test import TestCase, Client, TransactionTestCase
from django.utils import timezone
from jsonschema import Draft202012Validator, FormatChecker, RefResolver
from rest_framework.exceptions import NotFound

from apps.accounts import services as svc
from apps.accounts.models import (
    FinancialAccount as Account,
    OpeningBalance as Opening,
    AccountBalanceSnapshot as Observation,
    WriteReceipt,
)
from apps.accounts.money import (
    parse_amount,
    amount_string,
    add_native,
    round_for_reporting,
)
from apps.audit.models import AuditLog
from apps.fx.models import Currency
from apps.organizations.models import Organization, OrganizationMembership as Membership
from tests.test_contract import SPEC


class MonetaryTests(UnitCase):
    def test_exact_arithmetic(self):
        self.assertEqual(
            add_native(("USD", Decimal("0.1")), ("USD", Decimal("0.2"))),
            ("USD", Decimal("0.3")),
        )
        for bad in [("EUR", Decimal(1)), ("USD", 1.0)]:
            with self.assertRaises(ValueError):
                add_native(("USD", Decimal(2)), bad)

    def test_currency_exponents_and_roundtrip(self):
        for value, units, expected in [
            ("0", 2, "0.00"),
            ("-0.0", 2, "0.00"),
            ("1", 0, "1"),
            ("3.2", 2, "3.20"),
            ("-8.123", 3, "-8.123"),
            ("9999999999999999.99999999", 8, "9999999999999999.99999999"),
        ]:
            self.assertEqual(amount_string(parse_amount(value, units), units), expected)

    def test_invalid_input_and_integer_overflow(self):
        for bad in [
            None,
            True,
            1,
            1.0,
            {},
            [],
            "",
            "1e2",
            "NaN",
            "Infinity",
            "-Inf",
            "+1",
            ".1",
            "1.",
            " 2",
            "１",
            "1,500",
            "10000000000000000",
            "1.123456789",
            "1\n",
        ]:
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                parse_amount(bad, 2)

    def test_no_silent_rounding(self):
        for s, u in [("2.0", 0), ("1.230", 2), ("9.2222", 3)]:
            with self.assertRaises(ValueError):
                parse_amount(s, u)
        with self.assertRaises(ValueError):
            amount_string(Decimal("1.001"), 2)

    def test_negative_and_zero_policies(self):
        with self.assertRaises(ValueError):
            parse_amount("-1", 2, allow_negative=False)
        with self.assertRaises(ValueError):
            parse_amount("0", 2, allow_zero=False)
        self.assertEqual(parse_amount("-0", 2, allow_negative=False), 0)

    def test_reporting_half_even_is_separate(self):
        self.assertEqual(round_for_reporting(Decimal("1.225"), 2), Decimal("1.22"))
        self.assertEqual(round_for_reporting(Decimal("1.235"), 2), Decimal("1.24"))


def user(label):
    return get_user_model().objects.create_user(
        label + "@example.test", verified_at=timezone.now()
    )


def organization(name):
    return Organization.objects.create(
        name=name,
        base_currency_id="USD",
        timezone="UTC",
        reporting_start=date(2020, 1, 1),
    )


def seed():
    call_command("seed_currencies", stdout=StringIO())


class FinancialFixture:
    def setUp(self):
        seed()
        self.owner = user("financial-owner")
        self.editor = user("financial-editor")
        self.viewer = user("financial-viewer")
        self.other = user("other-owner")
        self.org = organization("Synthetic North")
        self.org2 = organization("Synthetic South")
        for org, actor, role in [
            (self.org, self.owner, "owner"),
            (self.org, self.editor, "editor"),
            (self.org, self.viewer, "viewer"),
            (self.org2, self.other, "owner"),
        ]:
            Membership.objects.create(organization=org, user=actor, role=role)
        self.base = f"/api/v1/organizations/{self.org.id}/accounts"
        self.payload = {
            "name": "Operating account",
            "currency": "USD",
            "type": "bank",
            "opening_on": "2020-01-01",
            "opening_balance": "1000",
        }
        self.client.force_login(self.owner)

    def create(self, **overrides):
        response = self.client.post(
            self.base,
            self.payload | overrides,
            content_type="application/json",
            HTTP_IDEMPOTENCY_KEY=str(uuid4()),
        )
        self.assertEqual(response.status_code, 201, response.content)
        return response.json()

    def observe(self, pk, **fields):
        payload = {
            "amount": "987.65",
            "source_kind": "manual",
            "as_of": "2024-04-01T09:00:00Z",
        } | fields
        return self.client.post(
            f"{self.base}/{pk}/balance-snapshots",
            payload,
            content_type="application/json",
            HTTP_IDEMPOTENCY_KEY=str(uuid4()),
        )

    def patch(self, pk, data, rev=1):
        return self.client.patch(
            f"{self.base}/{pk}",
            data,
            content_type="application/json",
            HTTP_IF_MATCH=f'"{rev}"',
        )


class AccountTests(FinancialFixture, TestCase):
    def test_create_opening_balance_and_incomplete_ledger(self):
        data = self.create(source_kind="statement")
        row = Account.objects.get(pk=data["id"])
        self.assertEqual(
            data["opening_balance"], {"amount": "1000.00", "currency": "USD"}
        )
        self.assertEqual(data["source_kind"], "statement")
        self.assertIsNone(data["observed_balance"])
        self.assertEqual(
            data["ledger_balance"]["amount"], data["opening_balance"]["amount"]
        )
        self.assertEqual(data["ledger_balance"]["coverage"], "not_assessed")
        self.assertEqual(data["reconciliation_status"], "not_assessed")
        self.assertEqual(row.opening.recorded_by, self.owner)
        self.assertEqual(row.opening.organization, self.org)
        self.assertEqual(row.opening.effective_on, row.opened_at)

    def test_zero_jpy_and_three_decimal_kwd_recorded_exactly(self):
        for c, a in [
            ("JPY", "0"),
            ("KWD", "9999999999999999.123"),
            ("EUR", "-0.01"),
            ("USD", "-99.00"),
        ]:
            row = self.create(currency=c, opening_balance=a)
            self.assertEqual(
                Opening.objects.get(account_id=row["id"]).amount, Decimal(a)
            )
            self.assertEqual(row["opening_balance"]["amount"], a)

    def test_invalid_types_currencies_dates_and_precision_no_write(self):
        Currency.objects.filter(pk="CNY").update(enabled=False)
        for override in [
            {"opening_balance": 1},
            {"currency": "xxx"},
            {"currency": "XYZ"},
            {"currency": "CNY"},
            {"currency": "JPY", "opening_balance": "1.0"},
            {"type": "cash", "opening_balance": "-0.01"},
            {"opening_balance": "99999999999999999"},
            {"type": "wallet"},
            {"opening_on": "2026-02-30"},
            {"opening_on": "2999-01-01"},
            {"source_kind": "live"},
            {"name": "   "},
            {"unexpected": 2},
        ]:
            with self.subTest(override=override):
                r = self.client.post(
                    self.base,
                    self.payload | override,
                    content_type="application/json",
                    HTTP_IDEMPOTENCY_KEY=str(uuid4()),
                )
                self.assertEqual(r.status_code, 400, r.content)
        self.assertFalse(Account.objects.exists())
        self.assertFalse(AuditLog.objects.exists())

    def test_failed_opening_rolls_back_whole_creation(self):
        with (
            mock.patch.object(
                Opening.objects,
                "create",
                side_effect=RuntimeError("stock write unavailable"),
            ),
            self.assertRaises(RuntimeError),
        ):
            svc.create(self.owner, self.org.pk, self.payload, str(uuid4()), uuid4())
        self.assertFalse(Account.objects.exists())
        self.assertFalse(WriteReceipt.objects.exists())

    def test_audit_failure_rolls_back_account_and_opening(self):
        with (
            mock.patch.object(
                svc, "append", side_effect=RuntimeError("audit unavailable")
            ),
            self.assertRaises(RuntimeError),
        ):
            svc.create(self.owner, self.org.pk, self.payload, str(uuid4()), uuid4())
        self.assertFalse(Account.objects.exists())
        self.assertFalse(Opening.objects.exists())

    def test_idempotent_create_replay_and_conflict(self):
        key = str(uuid4())
        do = lambda p: self.client.post(
            self.base, p, content_type="application/json", HTTP_IDEMPOTENCY_KEY=key
        )
        a = do(self.payload)
        b = do(self.payload | {"opening_balance": "1000.00"})
        self.assertEqual(a.json(), b.json())
        self.assertEqual(do(self.payload | {"name": "different"}).status_code, 409)
        self.assertEqual(
            (
                Account.objects.count(),
                Opening.objects.count(),
                AuditLog.objects.count(),
            ),
            (1, 1, 2),
        )
        self.assertEqual(
            self.client.post(
                self.base, self.payload, content_type="application/json"
            ).status_code,
            400,
        )

    def test_receipt_pruning_does_not_touch_financial_history(self):
        self.create(name="Keep")
        self.create(name="Expired retry")
        expired = WriteReceipt.objects.order_by("pk").first()
        WriteReceipt.objects.filter(pk=expired.pk).update(
            expires_at=timezone.now() - timedelta(seconds=1)
        )
        call_command("prune_financial_receipts", stdout=StringIO())
        self.assertEqual(WriteReceipt.objects.count(), 1)
        self.assertEqual(Account.objects.count(), 2)
        self.assertEqual(Opening.objects.count(), 2)
        self.assertEqual(AuditLog.objects.count(), 4)

    def test_filter_search_pagination_and_separate_totals(self):
        self.create(name="Checking", opening_balance="200")
        self.create(name="Checking B", opening_balance="300")
        self.create(name="Till", currency="EUR", type="cash", opening_balance="8")
        first = self.client.get(self.base, {"limit": 1}).json()
        self.assertEqual(len(first["items"]), 1)
        self.assertEqual(
            first["meta"]["opening_totals"],
            [
                {"currency": "EUR", "amount": "8.00"},
                {"currency": "USD", "amount": "500.00"},
            ],
        )
        self.assertNotEqual(
            first["items"][0]["id"],
            self.client.get(
                self.base, {"cursor": first["meta"]["next_cursor"], "limit": 1}
            ).json()["items"][0]["id"],
        )
        filtered = self.client.get(
            self.base,
            {"q": "chec", "type": "bank", "currency": "USD", "state": "active"},
        ).json()
        self.assertEqual(len(filtered["items"]), 2)
        self.assertEqual(len(filtered["meta"]["currencies"]), 13)
        for query in [
            {"limit": 0},
            {"cursor": "invalid"},
            {"type": "mystery"},
            {"state": "open"},
            {"unknown": "x"},
        ]:
            self.assertEqual(self.client.get(self.base, query).status_code, 400)

    def test_update_archive_read_only_and_if_match(self):
        pk = self.create()["id"]
        r = self.patch(pk, {"name": "Renamed"})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.headers["ETag"], '"2"')
        self.assertEqual(self.patch(pk, {"state": "archived"}).status_code, 412)
        self.assertEqual(self.patch(pk, {"currency": "EUR"}, 2).status_code, 400)
        self.assertEqual(self.patch(pk, {"state": "archived"}, 2).status_code, 200)
        self.assertEqual(self.patch(pk, {"name": "x"}, 3).status_code, 409)
        self.assertEqual(self.observe(pk).status_code, 409)
        self.assertEqual(self.client.delete(self.base + "/" + pk).status_code, 405)
        self.assertEqual(
            len(self.client.get(self.base, {"state": "archived"}).json()["items"]), 1
        )

    def test_snapshot_independent_latest_and_duplicate(self):
        pk = self.create()["id"]
        first = self.observe(pk)
        self.assertEqual(first.status_code, 201, first.content)
        self.assertEqual(self.observe(pk).status_code, 409)
        self.assertEqual(
            self.observe(pk, as_of="2024-03-01T00:00:00Z", amount="50").status_code, 201
        )
        value = self.client.get(self.base + "/" + pk).json()
        self.assertEqual(value["observed_balance"]["amount"], "987.65")
        self.assertEqual(value["opening_balance"]["amount"], "1000.00")
        self.assertEqual(value["ledger_balance"]["amount"], "1000.00")
        page = self.client.get(
            self.base + "/" + pk + "/balance-snapshots", {"limit": 1}
        ).json()
        self.assertEqual(page["items"][0]["amount"], "987.65")
        more = self.client.get(
            self.base + "/" + pk + "/balance-snapshots",
            {"cursor": page["meta"]["next_cursor"]},
        ).json()
        self.assertEqual(more["items"][0]["amount"], "50.00")

    def test_snapshot_date_precision_source_and_filters(self):
        pk = self.create()["id"]
        for data in [
            {"as_of": "2019-01-01T00:00:00Z"},
            {"as_of": "2999-01-01T00:00:00Z"},
            {"as_of": "2024-01-01T00:00:00"},
            {"as_of": "2024-01-01T00:00:00.0000001Z"},
            {"amount": "1.001"},
            {"source_kind": "statement"},
        ]:
            self.assertEqual(self.observe(pk, **data).status_code, 400)
        self.observe(pk)
        url = self.base + "/" + pk + "/balance-snapshots"
        self.assertEqual(
            len(
                self.client.get(
                    url, {"from": "2024-04-01", "to_exclusive": "2024-04-02"}
                ).json()["items"]
            ),
            1,
        )
        self.assertEqual(
            self.client.get(
                url, {"from": "2024-04-02", "to_exclusive": "2024-04-01"}
            ).status_code,
            400,
        )
        self.assertEqual(self.client.get(url, {"cursor": "bad"}).status_code, 400)

    def test_snapshot_idempotency(self):
        pk = self.create()["id"]
        key = str(uuid4())
        p = {
            "as_of": "2024-03-01T10:30:00+06:00",
            "amount": "0.00",
            "source_kind": "manual",
        }

        def post(payload):
            return self.client.post(
                self.base + "/" + pk + "/balance-snapshots",
                payload,
                content_type="application/json",
                HTTP_IDEMPOTENCY_KEY=key,
            )

        a = post(p)
        self.assertEqual(a.status_code, 201)
        self.assertEqual(a.json(), post(p).json())
        self.assertEqual(post(p | {"amount": "2"}).status_code, 409)
        self.assertEqual(Observation.objects.count(), 1)

    def test_audit_digests_actions_no_raw_payloads(self):
        pk = self.create()["id"]
        self.patch(pk, {"name": "Renamed"})
        self.observe(pk)
        self.patch(pk, {"state": "archived"}, 3)
        qs = AuditLog.objects.filter(organization=self.org)
        self.assertEqual(
            set(qs.values_list("action", flat=True)),
            {
                "account.created",
                "account.updated",
                "account.archived",
                "opening_balance.created",
                "balance_snapshot.created",
            },
        )
        for event in qs:
            self.assertEqual(len(event.event_hash), 64)
            self.assertNotIn("amount", event.metadata)
            self.assertNotIn("name", event.metadata)

    def test_viewer_cannot_mutate_and_editor_can(self):
        pk = self.create()["id"]
        self.client.force_login(self.viewer)
        for end in ["", "/" + pk, "/" + pk + "/balance-snapshots"]:
            self.assertEqual(self.client.get(self.base + end).status_code, 200)
        self.assertEqual(
            self.client.post(
                self.base,
                self.payload,
                content_type="application/json",
                HTTP_IDEMPOTENCY_KEY=str(uuid4()),
            ).status_code,
            403,
        )
        self.assertEqual(self.patch(pk, {"name": "Viewer"}).status_code, 403)
        self.assertEqual(self.observe(pk).status_code, 403)
        self.client.force_login(self.editor)
        other = self.create()["id"]
        self.assertEqual(self.observe(other).status_code, 201)
        self.assertEqual(self.patch(other, {"state": "archived"}, 2).status_code, 200)

    def test_org_scope_unknown_ids_revoked_and_anonymous(self):
        pk = self.create()["id"]
        self.client.force_login(self.other)
        self.assertEqual(self.client.get(self.base).status_code, 404)
        self.assertEqual(self.client.get(self.base + "/" + pk).status_code, 404)
        self.assertEqual(self.observe(pk).status_code, 404)
        self.assertEqual(self.patch(pk, {"name": "x"}).status_code, 404)
        allowed = f"/api/v1/organizations/{self.org2.pk}/accounts"
        self.assertEqual(self.client.get(allowed).json()["items"], [])
        self.assertEqual(self.client.get(allowed + "/" + pk).status_code, 404)
        self.assertEqual(self.client.get(allowed + "/" + str(uuid4())).status_code, 404)
        self.assertEqual(
            self.client.get(f"/api/v1/organizations/{uuid4()}/accounts").status_code,
            404,
        )
        self.client.force_login(self.owner)
        Membership.objects.filter(organization=self.org, user=self.owner).update(
            state="revoked"
        )
        self.assertEqual(self.client.get(self.base).status_code, 404)
        self.assertEqual(self.observe(pk).status_code, 404)
        self.assertEqual(Client().get(self.base).status_code, 403)

    def test_csrf_verified_and_no_store(self):
        limited = Client(enforce_csrf_checks=True)
        limited.force_login(self.owner)
        self.assertEqual(
            limited.post(
                self.base,
                self.payload,
                content_type="application/json",
                HTTP_IDEMPOTENCY_KEY=str(uuid4()),
            ).status_code,
            403,
        )
        self.owner.verified_at = None
        self.owner.save(update_fields=["verified_at"])
        self.assertEqual(
            self.client.post(
                self.base,
                self.payload,
                content_type="application/json",
                HTTP_IDEMPOTENCY_KEY=str(uuid4()),
            ).status_code,
            403,
        )
        self.assertIn("no-store", self.client.get(self.base).headers["Cache-Control"])

    def test_openapi_all_six_actual_responses_and_error(self):
        account = "/organizations/{orgId}/accounts"
        item = account + "/{id}"
        snap = item + "/balance-snapshots"

        def check(r, path, verb, code):
            self.assertEqual(r.status_code, code, r.content)
            schema = SPEC["paths"][path][verb]["responses"][str(code)]["content"][
                "application/json"
            ]["schema"]
            Draft202012Validator(
                schema,
                resolver=RefResolver.from_schema(SPEC),
                format_checker=FormatChecker(),
            ).validate(r.json())

        r = self.client.post(
            self.base,
            self.payload,
            content_type="application/json",
            HTTP_IDEMPOTENCY_KEY=str(uuid4()),
        )
        check(r, account, "post", 201)
        pk = r.json()["id"]
        check(self.client.get(self.base), account, "get", 200)
        check(self.client.get(self.base + "/" + pk), item, "get", 200)
        check(self.patch(pk, {"name": "Updated"}), item, "patch", 200)
        check(self.observe(pk), snap, "post", 201)
        check(
            self.client.get(self.base + "/" + pk + "/balance-snapshots"),
            snap,
            "get",
            200,
        )
        check(
            self.client.post(self.base, {}, content_type="application/json"),
            account,
            "post",
            400,
        )

    def test_seed_reproducible_and_rejects_drift(self):
        seed()
        self.assertEqual(Currency.objects.count(), 13)
        Currency.objects.filter(pk="JPY").update(minor_units=2)
        with self.assertRaises(CommandError):
            seed()

    @skipUnless(
        connection.vendor == "postgresql", "Composite constraints are PostgreSQL"
    )
    def test_db_opening_and_snapshot_tenant_currency_date_and_uniqueness(self):
        pk = self.create()["id"]
        a = Account.objects.get(pk=pk)
        other = Account.objects.create(
            organization=self.org,
            name="Unused",
            type="bank",
            source_kind="manual",
            currency_id="USD",
            opened_at=date(2020, 1, 1),
        )
        for account, org, currency, day in [
            (other, self.org2, "USD", other.opened_at),
            (other, self.org, "EUR", other.opened_at),
            (other, self.org, "USD", date(2020, 1, 2)),
            (a, self.org, "USD", a.opened_at),
        ]:
            with self.assertRaises(IntegrityError), transaction.atomic():
                Opening.objects.create(
                    account=account,
                    organization=org,
                    currency_id=currency,
                    effective_on=day,
                    recorded_by=self.owner,
                    amount=0,
                )
        for org, c in [(self.org2, "USD"), (self.org, "EUR")]:
            with self.assertRaises(IntegrityError), transaction.atomic():
                Observation.objects.create(
                    account=a,
                    organization=org,
                    currency_id=c,
                    as_of=timezone.now(),
                    amount=2,
                )
        self.assertEqual(self.observe(pk).status_code, 201)
        one = Observation.objects.get(account=a)
        with self.assertRaises(IntegrityError), transaction.atomic():
            Observation.objects.create(
                account=a,
                organization=self.org,
                currency_id="USD",
                as_of=one.as_of,
                amount=2,
            )

    @skipUnless(connection.vendor == "postgresql", "PostgreSQL evidence immutability")
    def test_db_immutable_stock_and_currency_exponent(self):
        pk = self.create()["id"]
        self.observe(pk)
        for operation in [
            lambda: Opening.objects.filter(account_id=pk).update(amount=1),
            lambda: Observation.objects.all().delete(),
            lambda: Currency.objects.filter(code="USD").update(minor_units=3),
        ]:
            with self.assertRaises(IntegrityError), transaction.atomic():
                operation()


@skipUnless(connection.vendor == "postgresql", "PostgreSQL row locks required")
class FinanceRevocationRace(FinancialFixture, TransactionTestCase):
    def test_mutation_waits_for_revocation_and_rechecks_membership(self):
        started = threading.Event()

        def write():
            close_old_connections()
            try:
                started.set()
                svc.create(
                    self.editor, self.org.pk, self.payload, str(uuid4()), uuid4()
                )
            finally:
                close_old_connections()

        with ThreadPoolExecutor(max_workers=1) as pool:
            with transaction.atomic():
                Organization.objects.select_for_update().get(pk=self.org.pk)
                pending = pool.submit(write)
                self.assertTrue(started.wait(3))
                Membership.objects.filter(
                    organization=self.org, user=self.editor
                ).update(state="revoked")
            with self.assertRaises(NotFound):
                pending.result(timeout=10)
        self.assertFalse(Account.objects.exists())
        self.assertFalse(AuditLog.objects.exists())
