"""All persisted amounts below are synthetic. No test fetches external data."""

import json, uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from decimal import Decimal as D
from pathlib import Path
from unittest.mock import patch
from django.db import IntegrityError, connection, transaction, close_old_connections
from django.test import TestCase, SimpleTestCase, TransactionTestCase, override_settings
from django.utils import timezone
from rest_framework.exceptions import APIException
from jsonschema import Draft202012Validator, RefResolver, FormatChecker
from tests.test_relationships import Cases
from tests.test_contract import SPEC
from apps.accounts.models import WriteReceipt
from apps.audit.models import AuditLog
from apps.fx import services as fx
from apps.fx.arithmetic import read_rate, converted, distribute, reciprocal
from apps.fx.provider import Quote, fetch_ecb, parse_ecb, SourceError
from apps.organizations.models import OrganizationMembership
from apps.ingestion.models import Transaction as Tx
from apps.fx.models import ExchangeRate as Ref, ExchangeRateSnapshot as Snap, Currency
from apps.finance import services as posting

O = json.loads(
    (
        Path(__file__).resolve().parents[2] / "tests/fixtures/stage-05-4-fx-oracle.json"
    ).read_text()
)


def quote(day="01", rate="1.10", src="EUR", dst="USD", rev="r1", pub=None):
    day = date.fromisoformat("2024-04-" + day)
    return Quote(
        src,
        dst,
        day,
        day,
        rate,
        "DEMO",
        rev,
        posting.digest([str(day), rate, src, dst, rev]),
        pub,
    )


def schema(value, s):
    Draft202012Validator(
        s, resolver=RefResolver.from_schema(SPEC), format_checker=FormatChecker()
    ).validate(value)


class Arithmetic(SimpleTestCase):
    def test_rate_boundary(self):
        self.assertEqual(
            read_rate("9999999999999999.99999999999999"),
            D("9999999999999999.99999999999999"),
        )
        for v in [
            "0",
            "-1",
            "1.000000000000001",
            "10000000000000000",
            "1e2",
            "NaN",
            "Infinity",
            "1,2",
            " 1",
            "1\n",
            False,
            1,
            1.1,
            None,
        ]:
            with self.subTest(v=v), self.assertRaises(ValueError):
                read_rate(v)

    def test_oracle_f_and_signed_half_even(self):
        for a, r, u, v in O["F"]:
            self.assertEqual(converted(D(a), D(r), u), D(v))
        self.assertEqual(converted(D("-0.05"), D("1.1"), 2), D("-0.06"))

    def test_reciprocal_and_product_extremes(self):
        self.assertEqual(reciprocal(D("0.8")), D("1.25"))
        for r in ["3", "9999999999999999.99999999999999"]:
            with self.assertRaises(ValueError):
                reciprocal(D(r))
        with self.assertRaises(ValueError):
            converted(D("9999999999999999.99"), D("9999999999999999.99999999999999"), 2)

    def test_stable_split_zero_and_ties(self):
        self.assertEqual(
            distribute(
                [(3, D("0.01")), (1, D("0.01")), (2, D("0.01"))], D("0.4"), D("0.01"), 2
            ),
            {1: D(".01"), 2: 0, 3: 0},
        )

    def test_ecb_parser_direction_identity_size_and_date(self):
        d = date(2024, 4, 2)
        raw = b"FREQ,CURRENCY,CURRENCY_DENOM,EXR_TYPE,EXR_SUFFIX,TIME_PERIOD,OBS_VALUE\nD,USD,EUR,SP00,A,2024-04-02,1.12345678901234"
        self.assertEqual(parse_ecb(raw, "USD", d).rate, "1.12345678901234")
        for bad, code in [
            (raw.replace(b"USD", b"JPY"), "invalid_source"),
            (raw.replace(b"04-02", b"04-03"), "historical_rate_missing"),
            (raw + b"0", "invalid_source"),
            (b"x" * 65537, "invalid_source"),
        ]:
            with self.assertRaises(SourceError) as cm:
                parse_ecb(bad, "USD", d)
            self.assertEqual(cm.exception.code, code)
        with self.assertRaises(SourceError):
            fetch_ecb("USD", "KGS", d)

    def test_timeout_bounded_public_inputs(self):
        from urllib.error import URLError

        with patch("apps.fx.provider.build_opener") as net, patch(
            "apps.fx.provider.time.sleep"
        ):
            net.return_value.open.side_effect = URLError("timeout")
            with self.assertRaises(SourceError) as e:
                fetch_ecb("EUR", "USD", date(2024, 4, 2))
            self.assertEqual(e.exception.code, "provider_unavailable")
            self.assertEqual(net.return_value.open.call_count, 2)
            url = net.return_value.open.call_args.args[0].full_url
            self.assertEqual(
                url.split("?")[0],
                "https://data-api.ecb.europa.eu/service/data/EXR/D.USD.EUR.SP00.A",
            )
            self.assertNotIn("transaction", url)


class Setup(Cases):
    def setUp(self):
        super().setUp()
        self.eur = self.create(
            currency="EUR", opening_balance="0", name="Synthetic EUR"
        )
        self.rates = self.prefix + "/exchange-rates"

    def foreign(self, amount="100", day="01", **more):
        return self.create_tx(
            amount,
            account_id=self.eur["id"],
            currency="EUR",
            effective_at="2024-04-" + day + "T00:00:00Z",
            **more
        )

    def detail(self, t):
        return self.client.get(self.tx + "/" + t["id"]).json()

    def changefx(
        self, t, rate="1.12", why="Source document was reviewed", key=None, etag=None
    ):
        body = dict(transaction_id=t["id"], reason=why)
        if rate is not None:
            body.update(rate=rate, rate_on=t["valuation"]["business_date"])
        return self.client.post(
            self.rates + ("/overrides" if rate is not None else "/resolutions"),
            body,
            content_type="application/json",
            HTTP_IDEMPOTENCY_KEY=key or str(uuid.uuid4()),
            HTTP_IF_MATCH=etag or t["valuation"]["etag"],
        )


@override_settings(FX_FIXTURE_MODE=True)
class FXTests(Setup, TestCase):
    def test_A_historical_receipt_identity_and_source_provenance(self):
        r, _ = fx.ingest(quote())
        t = self.foreign()
        v = t["valuation"]["current"]
        self.assertEqual(
            (
                v["original_amount"],
                v["base_amount"],
                v["from_currency"],
                v["to_currency"],
            ),
            (O["A"]["native"], O["A"]["base"], "EUR", "USD"),
        )
        self.assertEqual(v["reference"]["id"], str(r.pk))
        self.assertEqual(self.balance(self.eur["id"])["amount"], O["A"]["native"])
        b = self.create_tx()
        self.assertEqual(b["valuation"]["current"]["kind"], "identity")
        self.assertEqual(self.changefx(b).status_code, 409)

    def test_B_no_tomorrow_queue_recovery_and_no_empty_zero(self):
        fx.ingest(quote("02"))
        t = self.foreign()
        v = t["valuation"]
        self.assertIsNone(v["current"]["base_amount"])
        q = self.client.get(
            self.rates, {"view": "missing", "effective_on": O["D1"]}
        ).json()
        self.assertEqual(q["summary"]["fx_status"], "FX_MISSING")
        self.assertIsNone(q["summary"]["known_subtotal"])
        self.assertEqual(q["items"][0]["transaction_id"], t["id"])
        fx.ingest(quote())
        self.assertIsNone(self.detail(t)["valuation"]["current"]["base_amount"])
        v = self.must(self.changefx(t, None))
        self.assertEqual(v["base_amount"], O["B"]["resolved"])
        self.assertEqual(
            self.client.get(self.rates, {"view": "missing"}).json()["items"], []
        )

    def test_C_immutable_expired_receipt_replay_stale_and_key_conflict(self):
        fx.ingest(quote())
        t = self.foreign()
        k = str(uuid.uuid4())
        new = self.must(self.changefx(t, key=k))
        self.assertEqual(new["base_amount"], O["C"]["new"])
        self.assertEqual(self.changefx(t).status_code, 412)
        WriteReceipt.objects.filter(endpoint="fx-correction").update(
            expires_at=timezone.now() - timedelta(hours=1)
        )
        self.assertEqual(self.must(self.changefx(t, key=k))["id"], new["id"])
        self.assertEqual(self.changefx(t, "1.15", key=k).status_code, 409)
        old = self.client.get(self.tx + "/" + t["id"] + "/valuations/1").json()[
            "valuation"
        ]
        self.assertEqual(old["base_amount"], O["C"]["old"])
        self.assertEqual(new["supersedes_id"], old["id"])
        self.assertEqual(Snap.objects.count(), 2)
        self.assertEqual(Ref.objects.count(), 1)

    def test_D_signed_round_once_before_sum(self):
        fx.ingest(quote())
        p = [
            self.foreign("0.05")["valuation"]["current"]["base_amount"]
            for _ in range(2)
        ]
        self.assertEqual(p, O["D"]["positive"])
        self.assertEqual(
            fx.subtotal(self.org)["known_subtotal"], O["D"]["positive_sum"]
        )
        for _ in range(2):
            self.foreign("-0.05")
        self.assertEqual(fx.subtotal(self.org)["known_subtotal"], "0.00")
        self.assertEqual(fx.subtotal(self.org)["known_count"], 4)

    def test_E_pinned_split_since_reclassified(self):
        fx.ingest(quote())
        t = self.foreign("-0.10")
        n = self.classify(
            t,
            [
                self.component(2, "-0.05", "unclassified"),
                self.component(1, "-0.05", "operating_expense"),
            ],
        )
        self.assertEqual(
            n["valuation"]["current"]["id"], t["valuation"]["current"]["id"]
        )
        self.assertEqual(
            [p["base_amount"] for p in n["valuation"]["allocations"]], O["E"]["parts"]
        )
        v = self.client.get(
            self.tx + "/" + t["id"] + "/valuations/1", {"classification_revision": "1"}
        ).json()
        self.assertEqual(
            [p["base_amount"] for p in v["allocations"]], [O["E"]["total"]]
        )

    def test_G_trade_normalization_stale_unmatch_no_new_movement(self):
        fx.ingest(quote(rate="1.12"))
        out = self.movement("-110", "transfer")
        inc = self.movement("100", "transfer", self.eur)
        link = self.link(out, inc, actual_rate="1.10")
        inc = self.detail(inc)
        self.assertTrue(inc["valuation"]["evidence_changed"])
        self.assertEqual(inc["valuation"]["current"]["base_amount"], "112.00")
        self.assertEqual(self.changefx(inc).status_code, 409)
        selected = self.must(self.changefx(inc, None))
        self.assertEqual(
            (selected["kind"], selected["base_amount"], selected["transfer_id"]),
            ("actual", O["G"]["in"], link["id"]),
        )
        self.assertEqual(
            self.client.get(self.prefix + "/transfers").json()["items"][0]["reporting"][
                "translation_effect"
            ],
            O["G"]["effect"],
        )
        self.create_tx("-2")
        self.assertEqual(fx.subtotal(self.org)["known_subtotal"], O["G"]["fee"])
        self.assertEqual(Tx.objects.count(), 3)
        self.assertEqual(
            self.corr(
                "transfers", link, {"reason": "Review ended the match"}
            ).status_code,
            200,
        )
        old = self.detail(inc)
        self.assertTrue(old["valuation"]["evidence_changed"])
        self.assertEqual(self.must(self.changefx(old, None))["kind"], "reference")
        self.assertEqual(
            Snap.objects.get(pk=selected["id"]).transfer_id, uuid.UUID(link["id"])
        )

    def test_G_neither_leg_base_no_inferred_rate_or_profit(self):
        jpy = self.create(currency="JPY", name="JPY leg", opening_balance="0")
        fx.ingest(quote(rate="1.20"))
        a = self.movement("-100", "transfer", self.eur)
        b = self.movement("100", "transfer", jpy)
        link = self.link(a, b, actual_rate="1")
        self.assertIsNone(link["reporting"]["translation_effect"])
        fx.ingest(quote(rate="1.18", src="JPY"))
        self.must(self.changefx(self.detail(b), None))
        s = self.client.get(self.prefix + "/transfers").json()["items"][0]["reporting"]
        self.assertEqual(
            [
                s["outgoing"]["base_amount"],
                s["incoming"]["base_amount"],
                s["translation_effect"],
            ],
            O["G"]["other"],
        )
        self.assertEqual(Tx.objects.count(), 2)

    def test_H_refund_valued_on_own_date(self):
        fx.ingest(quote())
        fx.ingest(quote("02", "1.20"))
        a = self.movement("100", "operating_revenue", self.eur)
        b = self.movement("-20", "refund_revenue", self.eur, day="02")
        rr = self.register("refunds", self.refund_body(a, b))
        self.assertEqual(rr["remaining_refundable"], O["H"]["remaining"])
        self.assertEqual(
            [
                a["valuation"]["current"]["base_amount"],
                b["valuation"]["current"]["base_amount"],
                fx.subtotal(self.org)["known_subtotal"],
            ],
            [O["H"]["original"], O["H"]["refund"], O["H"]["net"]],
        )

    def test_I_compensation_snapshot_independence_temporal_net(self):
        fx.ingest(quote())
        t = self.foreign()
        # The reversal is a new posting today, not backdated to D1.
        today = timezone.now().date()
        fx.ingest(
            Quote("EUR", "USD", today, today, "1.20", "DEMO", "reverse-day", "a" * 64)
        )
        before = timezone.now()
        self.must(
            self.post(
                self.tx + "/" + t["id"] + "/void",
                {"reason": "Cancel duplicate source"},
                rev=t["revision"],
            )
        )
        self.must(self.observe(self.eur["id"], amount="900"))
        self.assertEqual(
            fx.subtotal(self.org, as_of=before)["known_subtotal"], O["I"]["before"]
        )
        self.assertEqual(fx.subtotal(self.org)["known_subtotal"], O["I"]["after"])
        self.assertEqual(self.balance(self.eur["id"])["net"], O["I"]["native_net"])

    def test_J_capture_timezone_and_no_get_rewrite(self):
        j = O["J"]
        type(self.org).objects.filter(pk=self.org.pk).update(timezone=j["zone"])
        r, _ = fx.ingest(quote("02"))
        t = self.create_tx(
            "1", account_id=self.eur["id"], currency="EUR", effective_at=j["utc"]
        )
        initial = t["valuation"]["current"]
        self.assertEqual(initial["business_date"], j["local"])
        type(self.org).objects.filter(pk=self.org.pk).update(
            timezone="America/New_York"
        )
        fx.ingest(quote("02", "1.9", rev="corrected"))
        self.assertEqual(self.detail(t)["valuation"]["current"]["id"], initial["id"])
        self.assertEqual(
            fx.reference("EUR", "USD", r.effective_on, r.recorded_at).id, r.id
        )
        self.assertIsNone(
            fx.reference(
                "EUR", "USD", r.effective_on, r.recorded_at - timedelta(seconds=1)
            )
        )
        sat = self.foreign(day="06")
        self.assertEqual(sat["valuation"]["status"], "FX_MISSING")

    def test_references_idempotent_no_tenant_or_effective_data_mutation(self):
        q = quote()
        r, new = fx.ingest(q)
        self.assertTrue(new)
        self.assertFalse(fx.ingest(q)[1])
        with self.assertRaises(ValueError):
            fx.ingest(quote(rate="1.33"))
        with self.assertRaises(IntegrityError), transaction.atomic():
            Ref.objects.filter(pk=r.pk).update(rate=D(2))
        with self.assertRaises(IntegrityError), transaction.atomic():
            Ref.objects.filter(pk=r.pk).delete()
        Currency.objects.filter(pk="CHF").update(enabled=False)
        with self.assertRaises(ValueError):
            fx.ingest(quote(dst="CHF"))
        fx.ingest(quote(src="CAD", dst="KWD"))
        with self.assertRaises(IntegrityError), transaction.atomic():
            Currency.objects.filter(pk="CAD").update(minor_units=3)

    def test_reject_bad_rate_date_reason_and_scope(self):
        t = self.foreign()
        for bad in [
            "0",
            "-1",
            "1e2",
            "1.000000000000001",
            "NaN",
            1.2,
            "10000000000000000",
        ]:
            self.assertEqual(self.changefx(t, bad).status_code, 400)
        self.assertEqual(self.changefx(t, why="short").status_code, 400)
        b = {
            "transaction_id": t["id"],
            "rate": "1",
            "rate_on": "2024-04-02",
            "reason": "Wrong day supplied",
        }
        self.assertEqual(
            self.client.post(
                self.rates + "/overrides",
                b,
                content_type="application/json",
                HTTP_IDEMPOTENCY_KEY=str(uuid.uuid4()),
                HTTP_IF_MATCH=t["valuation"]["etag"],
            ).status_code,
            400,
        )
        self.assertEqual(Snap.objects.count(), 1)

    def test_service_and_direct_write_cross_tenant_fact_guards(self):
        fx.ingest(quote())
        t = self.foreign()
        s = Snap.objects.get(transaction_id=t["id"])
        for change in [
            dict(organization_id=self.org2.pk),
            dict(source_currency_id="JPY"),
            dict(target_currency_id="EUR"),
            dict(source_units=0),
            dict(original_amount=D("120")),
            dict(revision=9),
            dict(base_amount=D("999")),
            dict(source_id=uuid.uuid4()),
        ]:
            new = {f.attname: getattr(s, f.attname) for f in Snap._meta.fields}
            new.update(
                id=uuid.uuid4(),
                revision=2,
                supersedes_id=s.id,
                event_id=uuid.uuid4(),
                org_revision=self.org.data_revision + 5,
                **{}
            )
            # Use correct authoritative org/clock so the invalid field itself causes the error.
            self.org.refresh_from_db()
            new["org_revision"] = self.org.data_revision + 1
            new.update(change)
            with self.subTest(change=change), self.assertRaises(
                IntegrityError
            ), transaction.atomic():
                Snap.objects.create(**new)
        with self.assertRaises(IntegrityError), transaction.atomic():
            Snap.objects.filter(pk=s.pk).update(reason="replaced fact")
        with self.assertRaises(IntegrityError), transaction.atomic():
            Snap.objects.filter(pk=s.pk).delete()

    def test_editor_viewer_foreign_revoked_and_cache(self):
        t = self.foreign()
        k = str(uuid.uuid4())
        self.client.force_login(self.editor)
        self.must(self.changefx(t, key=k))
        self.client.force_login(self.viewer)
        self.assertEqual(self.changefx(t, key=k).status_code, 403)
        self.assertIn("no-store", self.client.get(self.rates).headers["Cache-Control"])
        self.client.force_login(self.other)
        self.assertEqual(
            self.client.get(self.tx + "/" + t["id"] + "/valuations/1").status_code, 404
        )
        self.assertEqual(self.changefx(t, key=k).status_code, 404)
        OrganizationMembership.objects.filter(
            organization=self.org, user=self.editor
        ).update(state="revoked")
        self.client.force_login(self.editor)
        self.assertEqual(self.changefx(t, key=k).status_code, 404)

    def test_audit_failure_rolls_back_manual_revision(self):
        t = self.foreign()
        with patch(
            "apps.fx.services.core.log",
            side_effect=RuntimeError("simulated unavailable audit"),
        ), self.assertRaises(RuntimeError):
            self.changefx(t)
        self.assertEqual(Snap.objects.count(), 1)
        self.assertFalse(AuditLog.objects.filter(action="fx.superseded").exists())

    def test_pagination_and_live_contracts(self):
        fx.ingest(quote())
        fx.ingest(quote("02", "1.2"))
        b = "/organizations/{orgId}"

        def check(route, method, body, code):
            schema(
                body,
                SPEC["paths"][b + route][method]["responses"][str(code)]["content"][
                    "application/json"
                ]["schema"],
            )

        p = self.client.get(
            self.rates, {"limit": "1", "from_currency": "EUR", "to_currency": "USD"}
        ).json()
        check("/exchange-rates", "get", p, 200)
        second = self.client.get(
            self.rates, {"limit": 1, "cursor": p["meta"]["next_cursor"]}
        ).json()
        self.assertNotEqual(second["items"][0]["id"], p["items"][0]["id"])
        t = self.foreign()
        r = self.must(self.changefx(t))
        check("/exchange-rates/overrides", "post", r, 201)
        resolved = self.must(self.changefx(self.detail(t), None))
        check("/exchange-rates/resolutions", "post", resolved, 201)
        check(
            "/transactions/{id}/valuations/{revision}",
            "get",
            self.client.get(self.tx + "/" + t["id"] + "/valuations/1").json(),
            200,
        )
        check(
            "/exchange-rates",
            "get",
            self.client.get(self.rates, {"view": "valuations"}).json(),
            200,
        )

    def test_backfill_resumable_idempotent_and_legacy_timezone(self):
        with patch("apps.fx.services.initial", return_value=None):
            t = self.foreign()
            self.foreign("2")
        type(self.org).objects.filter(pk=self.org.pk).update(timezone="Asia/Bishkek")
        r = fx.backfill(self.owner, self.org.id, 1, None, uuid.uuid4())
        self.assertEqual(r["processed"], 1)
        self.assertTrue(r["next_cursor"])
        self.assertEqual(
            fx.backfill(self.owner, self.org.id, 1, r["next_cursor"], uuid.uuid4())[
                "processed"
            ],
            1,
        )
        self.assertEqual(
            fx.backfill(self.owner, self.org.id, 2, None, uuid.uuid4())["processed"], 0
        )
        self.assertEqual(
            self.detail(t)["valuation"]["current"]["reporting_timezone"], "UTC"
        )

    def test_large_totals_and_single_posting_overflow(self):
        fx.ingest(quote(rate="2"))
        t = self.foreign("9999999999999999.99")
        self.assertEqual(t["valuation"]["current"]["reason_code"], "amount_overflow")
        self.create_tx("9999999999999999.99")
        self.create_tx("9999999999999999.99")
        self.assertEqual(
            fx.subtotal(self.org)["known_subtotal"], "19999999999999999.98"
        )
        self.assertEqual(fx.subtotal(self.org)["missing_count"], 1)
