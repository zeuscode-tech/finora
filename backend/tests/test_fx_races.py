"""Independent connections, organization lock order, recovery and private boundaries."""

import uuid
from threading import Barrier, Event
from concurrent.futures import ThreadPoolExecutor
from django.db import transaction, close_old_connections, IntegrityError
from django.test import TestCase, TransactionTestCase, override_settings
from rest_framework.exceptions import APIException
from unittest.mock import patch
from tests.test_fx import (
    Setup,
    quote,
    fx,
    Snap,
    Ref,
    Tx,
    posting,
    OrganizationMembership,
)
from apps.fx.availability import note
from apps.organizations.services import locked_org
from apps.finance import relationships
from apps.ingestion.models import TransactionSource
from apps.finance.models import TransactionClassification
from django.utils import timezone
from datetime import date, timedelta
from decimal import Decimal


@override_settings(FX_FIXTURE_MODE=True)
class AtomicFX(Setup, TransactionTestCase):
    def change(self, t, key=None, rate="1.11", actor=None):
        return fx.correct(
            actor or self.editor,
            self.org.pk,
            {
                "transaction_id": t["id"],
                "rate": rate,
                "rate_on": t["valuation"]["business_date"],
                "reason": "Reviewed actual dated evidence",
            },
            key or str(uuid.uuid4()),
            t["valuation"]["etag"],
            uuid.uuid4(),
            manual=True,
        )

    def together(self, a, b):
        barrier = Barrier(2)

        def run(fn):
            close_old_connections()
            try:
                barrier.wait(8)
                try:
                    return fn()
                except APIException as ex:
                    return ex.status_code
            finally:
                close_old_connections()

        with ThreadPoolExecutor(max_workers=2) as pool:
            fs = [pool.submit(run, fn) for fn in [a, b]]
            return [f.result(16) for f in fs]

    def test_duplicate_and_competing_overrides(self):
        t = self.foreign()
        k = str(uuid.uuid4())
        same = self.together(
            lambda: self.change(t, k)["id"], lambda: self.change(t, k)["id"]
        )
        self.assertEqual(same[0], same[1])
        self.assertEqual(Snap.objects.count(), 2)
        t = self.detail(t)
        result = self.together(
            lambda: self.change(t, rate="1.18")["revision"],
            lambda: self.change(t, rate="1.25")["revision"],
        )
        self.assertCountEqual(result, [3, 412])

    def test_concurrent_backfill_and_reference_ingestion(self):
        with patch("apps.fx.services.initial", return_value=None):
            t = self.foreign()
        self.assertCountEqual(
            self.together(lambda: fx.ingest(quote())[1], lambda: fx.ingest(quote())[1]),
            [True, False],
        )
        work = lambda: fx.backfill(self.editor, self.org.pk, 1, None, uuid.uuid4())[
            "processed"
        ]
        self.assertCountEqual(self.together(work, work), [0, 1])
        self.assertEqual(Snap.objects.count(), 1)
        self.assertEqual(
            self.changefx(t).status_code, 412
        )  # no row -> first selected row changes dedicated ETag

    def test_classification_and_fx_edits_serialize(self):
        t = self.foreign()

        def classify():
            return posting.classify(
                self.owner,
                self.org.pk,
                t["id"],
                {
                    "expected_revision": 1,
                    "allocations": [
                        {
                            "component_no": 1,
                            "kind": "operating_revenue",
                            "amount": "100",
                        }
                    ],
                    "reason": "Reviewed classification",
                },
                '"1"',
                str(uuid.uuid4()),
                uuid.uuid4(),
            )["transaction"]["current_revision"]

        res = self.together(classify, lambda: self.change(t)["revision"])
        self.assertCountEqual(res, [2, 412])
        self.assertEqual(Tx.objects.get(pk=t["id"]).amount, Decimal("100"))

    def test_transfer_matching_and_fx_correction_serialized(self):
        a = self.movement("-110", "transfer")
        b = self.movement("100", "transfer", self.eur)

        def match():
            return relationships.create(
                self.owner,
                self.org.pk,
                "transfers",
                {
                    "from_transaction_id": a["id"],
                    "to_transaction_id": b["id"],
                    "actual_rate": "1.1",
                },
                str(uuid.uuid4()),
                uuid.uuid4(),
            )["state"]

        res = self.together(match, lambda: self.change(b)["kind"])
        self.assertIn("matched", res)
        self.assertTrue("manual" in res or 412 in res)
        current = self.detail(b)
        self.assertTrue(current["valuation"]["evidence_changed"])
        self.assertFalse(current["valuation"]["manual_allowed"])

    def test_revocation_that_holds_org_lock_beats_queued_correction(self):
        t = self.foreign()
        start = Event()

        def job():
            close_old_connections()
            try:
                start.set()
                try:
                    self.change(t)
                except APIException as e:
                    return e.status_code
            finally:
                close_old_connections()

        with ThreadPoolExecutor(max_workers=1) as pool:
            with transaction.atomic():
                locked_org(self.org.pk)
                future = pool.submit(job)
                self.assertTrue(start.wait(5))
                OrganizationMembership.objects.filter(
                    organization=self.org, user=self.editor
                ).update(state="revoked")
            self.assertEqual(future.result(timeout=15), 404)
        self.assertEqual(Snap.objects.count(), 1)


@override_settings(FX_FIXTURE_MODE=True)
class AdditionalFX(Setup, TestCase):
    def test_outage_never_hides_stored_quote_and_absence_reason_is_specific(self):
        day = date(2024, 4, 1)
        try:
            note("EUR", "USD", day, "provider_unavailable")
            t = self.foreign()
            self.assertEqual(
                t["valuation"]["current"]["reason_code"], "provider_unavailable"
            )
            fx.ingest(quote())
            next_t = self.foreign()
            self.assertEqual(next_t["valuation"]["current"]["base_amount"], "110.00")
            response = self.client.get(
                self.rates,
                {
                    "view": "reference",
                    "from_currency": "EUR",
                    "to_currency": "USD",
                    "effective_on": str(day),
                },
            ).json()
            self.assertEqual(
                response["provider_status"]["code"], "provider_unavailable"
            )
            self.assertEqual(len(response["items"]), 1)
        finally:
            note("EUR", "USD", day, None)

    def test_unavailable_source_does_not_erase_manual_revision(self):
        t = self.foreign()
        self.must(self.changefx(t))
        t = self.detail(t)
        self.assertEqual(self.changefx(t, None).status_code, 409)
        self.assertEqual(Snap.objects.count(), 2)

    def test_pending_never_contributes_even_when_quote_exists(self):
        fx.ingest(quote())
        a = self.eur["id"]
        with transaction.atomic():
            src = TransactionSource.objects.create(
                organization=self.org,
                account_id=a,
                currency_id="EUR",
                original_amount=Decimal("99"),
                event_id=uuid.uuid4(),
                fingerprint=uuid.uuid4().hex * 2,
                payload_digest=uuid.uuid4().hex * 2,
                author=self.owner,
            )
            t = Tx.objects.create(
                organization=self.org,
                account_id=a,
                currency_id="EUR",
                source=src,
                amount=src.original_amount,
                status="pending",
                effective_at=timezone.now() - timedelta(days=2),
                description="Synthetic pending receipt",
            )
            TransactionClassification.objects.create(
                organization=self.org,
                transaction=t,
                revision=1,
                component_no=1,
                kind="unclassified",
                author=self.owner,
                amount=t.amount,
            )
        self.assertIsNone(fx.subtotal(self.org)["known_subtotal"])
        self.assertEqual(fx.subtotal(self.org)["missing_count"], 0)
        self.assertFalse(
            self.client.get(self.rates, {"view": "missing"}).json()["items"]
        )

    def test_cross_currency_exact_inverse_or_explicitly_unavailable(self):
        a = self.movement("-100", "transfer", self.eur)
        b = self.movement("80", "transfer")
        self.link(a, b, actual_rate="1.25")
        s = self.must(self.changefx(self.detail(a), None))
        self.assertEqual(
            (s["method"], s["base_amount"]), ("inverse_execution", "-80.00")
        )
        x = self.movement("-300", "transfer", self.eur)
        y = self.movement("100", "transfer")
        self.link(x, y, actual_rate="3")
        s = self.must(self.changefx(self.detail(x), None))
        self.assertEqual(s["reason_code"], "unapproved_derivation")
        self.assertIsNone(s["base_amount"])

    def test_incompatible_provider_provenance_and_foreign_supersession_rejected(self):
        x, _ = fx.ingest(quote())
        y, _ = fx.ingest(quote("02"))
        a = self.foreign()
        b = self.foreign(day="02")
        s = Snap.objects.get(transaction_id=a["id"])
        other = Snap.objects.get(transaction_id=b["id"])
        self.org.refresh_from_db()
        for delta in [
            {"reference_id": y.id},
            {"supersedes_id": other.id},
            {"reporting_timezone": "Asia/Bishkek"},
            {"kind": "actual", "reference_id": None, "transfer_id": None},
            {"classification_revision": 88},
        ]:
            vals = {f.attname: getattr(s, f.attname) for f in Snap._meta.fields}
            vals.update(
                id=uuid.uuid4(),
                supersedes_id=s.id,
                event_id=uuid.uuid4(),
                revision=2,
                org_revision=self.org.data_revision + 1,
            )
            vals.update(delta)
            with self.subTest(delta=delta), self.assertRaises(
                IntegrityError
            ), transaction.atomic():
                Snap.objects.create(**vals)

    def test_external_or_missing_csrf_cannot_write(self):
        from django.test import Client

        client = Client(enforce_csrf_checks=True)
        client.force_login(self.owner)
        t = self.foreign()
        self.assertEqual(
            client.post(
                self.rates + "/overrides",
                {
                    "transaction_id": t["id"],
                    "rate": "1",
                    "rate_on": "2024-04-01",
                    "reason": "Reviewed transaction",
                },
                content_type="application/json",
                HTTP_IF_MATCH=t["valuation"]["etag"],
                HTTP_IDEMPOTENCY_KEY=str(uuid.uuid4()),
            ).status_code,
            403,
        )

    def test_persist_jpy_kwd_exponents_and_real_zero_is_not_missing(self):
        from apps.organizations.models import Organization
        from apps.accounts import services as accounts

        for dst, rate, expected in [
            ("JPY", "150.5", "150"),
            ("KWD", "0.3055", "0.306"),
            ("JPY", "0.49", "0"),
        ]:
            org = Organization.objects.create(
                name="Synthetic exponent workspace",
                base_currency_id=dst,
                timezone="UTC",
                reporting_start=date(2020, 1, 1),
            )
            OrganizationMembership.objects.create(
                organization=org, user=self.owner, role="owner"
            )
            fx.ingest(quote(src="USD", dst=dst, rate=rate, rev="r" + rate))
            stock = accounts.create(
                self.owner,
                org.id,
                {**self.payload, "opening_balance": "0"},
                str(uuid.uuid4()),
                uuid.uuid4(),
            )
            tx = posting.create(
                self.owner,
                org.id,
                {
                    "account_id": stock["id"],
                    "currency": "USD",
                    "amount": "1",
                    "effective_at": "2024-04-01T12:00:00Z",
                    "description": "Synthetic exponent posting",
                },
                str(uuid.uuid4()),
                uuid.uuid4(),
            )
            current = tx["valuation"]["current"]
            self.assertEqual(current["base_amount"], expected)
            self.assertEqual(current["target_units"], 0 if dst == "JPY" else 3)
            self.assertEqual(fx.subtotal(org)["known_count"], 1)
            self.assertEqual(fx.subtotal(org)["missing_count"], 0)

    def test_disabled_currency_can_be_read_but_no_new_override(self):
        from apps.fx.models import Currency

        t = self.foreign()
        Currency.objects.filter(pk="EUR").update(enabled=False)
        self.assertEqual(
            self.detail(t)["valuation"]["current"]["original_amount"], "100.00"
        )
        self.assertEqual(self.changefx(t).status_code, 409)

    def test_real_override_resolve_request_schemas_and_14_place_wire(self):
        from tests.test_fx import schema, SPEC
        from jsonschema import ValidationError as InvalidSchema
        from apps.fx.provider import parse_ecb

        t = self.foreign("10")
        body = {
            "transaction_id": t["id"],
            "rate": "1.12345678901234",
            "rate_on": "2024-04-01",
            "reason": "Confirmed evidence for input contract",
        }
        base = SPEC["paths"]["/organizations/{orgId}/exchange-rates/overrides"]["post"]
        shape = base["requestBody"]["content"]["application/json"]["schema"]
        schema(body, shape)
        for invalid in ["0", "0.0", "1e2", "1.000000000000001", "1\n", "１", 3]:
            with self.subTest(invalid=invalid), self.assertRaises(InvalidSchema):
                schema({**body, "rate": invalid}, shape)
        new = self.must(self.changefx(t, body["rate"], body["reason"]))
        self.assertEqual(new["rate"], body["rate"])
        schema(new, base["responses"]["201"]["content"]["application/json"]["schema"])
        fx.ingest(quote())
        t = self.detail(t)
        resolve = {
            "transaction_id": t["id"],
            "reason": "Review dated reference evidence",
        }
        op = SPEC["paths"]["/organizations/{orgId}/exchange-rates/resolutions"]["post"]
        schema(resolve, op["requestBody"]["content"]["application/json"]["schema"])
        schema(
            self.must(self.changefx(t, None, resolve["reason"])),
            op["responses"]["201"]["content"]["application/json"]["schema"],
        )
