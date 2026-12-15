"""Independent financial service/DB checks. Synthetic identities only, no network."""

import base64
import json
import os
import secrets
import tempfile
from datetime import timedelta
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4
from django.db import transaction, IntegrityError, connection
from django.test import TransactionTestCase
from django.utils import timezone
from rest_framework.exceptions import APIException
from apps.accounts.models import FinancialAccount
from apps.finance import services as ledger
from apps.fx.models import ExchangeRateSnapshot
from apps.integration import review
from apps.integration.event_models import ProviderEvent as Event, ReviewDecision
from apps.integration.event_seal import seal_page_facts
from apps.integration.models import (
    IntegrationConnection,
    ExternalAccount,
    SyncJob,
    SyncRound,
)
from apps.ingestion.models import Transaction as Tx, TransactionSource as Source
from tests.test_transactions import Base


class BankMoney(Base, TransactionTestCase):
    def setUp(self):
        super().setUp()
        folder = self.enterContext(tempfile.TemporaryDirectory())
        keyfile = Path(folder) / "disposable.json"
        rand = lambda: base64.b64encode(secrets.token_bytes(32)).decode()
        keyfile.write_text(
            json.dumps({"active": "v1", "keys": {"v1": rand()}, "lookup": rand()})
        )
        self.enterContext(
            patch.dict(
                os.environ,
                {
                    "FINORA_BANK_KEYRING_FILE": str(keyfile),
                    "FINORA_BANK_MODE": "synthetic_test",
                    "FINORA_BANK_ISOLATED_TEST": "1",
                    "DJANGO_SETTINGS_MODULE": "config.settings.ci",
                },
            )
        )
        from apps.integration.common import ctx
        from apps.integration.providers.vault import lookup,seal
        from django.test import override_settings
        self.enterContext(override_settings(BANK_MODE="synthetic_test"))
        self.account = FinancialAccount.objects.get(pk=self.a["id"])
        cid=uuid4();mode="synthetic_test";rawitem="synthetic-item-"+str(uuid4())
        self.c = IntegrationConnection.objects.create(
            id=cid,organization=self.org,provider_mode=mode,
            item_digest=lookup(rawitem,ctx(self.org.pk,mode,self.org.pk,"tenant-item-identity")),
            routing_digest=lookup(rawitem,{"purpose":"webhook-item-routing","environment":mode}),
            item_envelope=seal(rawitem,ctx(self.org.pk,mode,cid,"item")),authorized_by=self.owner,
        )
        self.ext=self.external(self.account,"USD","acct")

    def external(self,account,currency,raw):
        from apps.integration.common import ctx
        from apps.integration.providers.vault import lookup,seal
        eid=uuid4();mode=self.c.provider_mode
        self.bank_account_ref=raw
        return ExternalAccount.objects.create(
            id=eid,organization=self.org,connection=self.c,
            identity_digest=lookup(raw,ctx(self.org.pk,mode,self.c.pk,"account-scope")),
            identity_envelope=seal(raw,ctx(self.org.pk,mode,eid,"external-account")),
            label="Synthetic bank",account_kind="depository",currency=currency,
            supported=True,financial_account=account,
        )

    def change(
        self,
        key,
        raw="100.00",
        kind="added",
        pending=False,
        link=None,
        day="2024-04-01",
        **over,
    ):
        item = {
            "external_account_id": self.bank_account_ref,
            "external_transaction_id": key,
            "change": kind,
            "pending": pending,
            "pending_transaction_id": link,
            "source_amount": str(-Decimal(raw)),
            "signed_amount": raw,
            "currency": "USD",
            "effective_date": day,
            "effective_timestamp": None,
            "description": "Synthetic receipt",
            "provider_revision": None,
        }
        if kind == "removed":
            for k in (
                "pending",
                "source_amount",
                "signed_amount",
                "effective_date",
                "currency",
                "description",
            ):
                item[k] = None
        item.update(over)
        item["digest"] = ledger.digest(item)
        return item

    def seal(self, *items):
        job = SyncJob.objects.create(
            organization=self.org,
            connection=self.c,
            actor=self.owner,
            request_key=uuid4(),
            origin="manual",
            intent_digest="d" * 64,
            generation=self.c.generation,
            scope_revision=1,
            actor_revision=1,
            state="success",
        )
        r = SyncRound.objects.create(
            organization=self.org,
            connection=self.c,
            job=job,
            generation=self.c.generation,
            attempt=1,
            state="staging",
        )
        with transaction.atomic():
            n = seal_page_facts(self.org, self.c, r.pk, {self.bank_account_ref: self.ext}, items)
            r.state = "sealed"
            r.sealed_at = timezone.now()
            r.save(update_fields=["state", "sealed_at"])
            ledger.revision_bump(self.org)
        return n

    def ev(self, change):
        return Event.objects.get(fact_digest=change["digest"])

    def info(self, change, usr=None):
        return review.detail(
            usr or self.owner, self.org.pk, self.c.pk, self.ev(change).pk
        )

    def move(self, change, action="approve", usr=None, **kw):
        actor = usr or self.owner
        return review.decide(
            actor,
            self.org.pk,
            self.c.pk,
            self.ev(change).pk,
            {"action": action, "reason": "Reviewed synthetic bank evidence", **kw},
            self.info(change, actor)["etag"],
            str(uuid4()),
            str(uuid4()),
        )

    def test_a_final_only_replay_signed_balance_and_lineage(self):
        pending = self.change("pending", pending=True)
        posted = self.change("final", link="pending")
        expense = self.change("expense", "-30.00")
        self.assertEqual(self.seal(pending, posted, expense, posted), 3)
        self.assertEqual(self.balance()["amount"], "1000.00")
        self.assertEqual(self.info(pending)["status"], "superseded")
        self.assertEqual(
            self.info(posted)["pending_event_id"], str(self.ev(pending).pk)
        )
        with self.assertRaises(APIException):
            self.move(pending)
        receipt = self.move(posted)
        self.move(expense)
        self.assertEqual(self.balance()["amount"], "1070.00")
        self.assertEqual(self.seal(posted, expense), 0)
        self.assertEqual(
            (
                Source.objects.count(),
                Tx.objects.count(),
                ExchangeRateSnapshot.objects.count(),
            ),
            (2, 2, 2),
        )
        fetched = self.client.get(self.tx + "/" + receipt["movement_id"]).json()
        self.assertEqual(
            (
                fetched["source"]["type"],
                fetched["source"]["provider_lineage"]["precision"],
                fetched["classification_state"],
            ),
            ("provider", "date_only", "unclassified"),
        )
        with self.assertRaises(APIException):
            self.move(posted)
        with self.assertRaises(APIException):
            ledger.void(
                self.owner,
                self.org.pk,
                receipt["movement_id"],
                {"reason": "wrong path"},
                '"1"',
                str(uuid4()),
                str(uuid4()),
            )
        self.assertEqual(self.balance()["amount"], "1070.00")

    def test_b_cross_channel_overlap_duplicate_and_distinct_not_cash_from_sync(self):
        t = self.create_tx("25.00")
        ch = self.change("equal", "25.00")
        different = self.change("genuine", "25.00")
        self.seal(ch, different)
        it = self.info(ch)
        self.assertEqual(it["status"], "needs_review")
        with self.assertRaises(APIException):
            self.move(ch)
        self.assertEqual(
            self.move(ch, "duplicate", target_id=t["id"])["movement_id"], t["id"]
        )
        self.assertEqual(self.balance()["amount"], "1025.00")
        self.move(different, "distinct")
        self.assertEqual(self.balance()["amount"], "1050.00")
        ledger.void(
            self.owner,
            self.org.pk,
            t["id"],
            {"reason": "documented manual void"},
            '"1"',
            str(uuid4()),
            str(uuid4()),
        )
        self.assertEqual(
            (self.info(ch)["status"], self.info(ch)["allowed_actions"]),
            ("disputed", []),
        )
        self.assertEqual(self.balance()["amount"], "1025.00")
        with self.assertRaises(APIException):
            self.move(ch, "compensate")

    def test_c_compensate_then_replacement_preserves_cutoff(self):
        from apps.integration.provider_coverage import evidence
        from datetime import datetime, UTC
        def current():
            return evidence(self.account, datetime(2024,4,1,tzinfo=UTC), datetime(2024,5,1,tzinfo=UTC))
        orig = self.change("tx", "200.00")
        rev = self.change("tx", "180.00", "modified")
        self.seal(orig)
        t = self.move(orig)
        self.seal(rev)
        self.assertEqual(self.info(rev)["status"], "correction_required")
        self.assertEqual(self.balance()["amount"], "1200.00")
        self.assertEqual(
            self.info(rev)["compensation_preview"],
            {"movement_id": t["movement_id"], "amount": "-200.00", "currency": "USD"},
        )
        first = review.history(
            self.owner, self.org.pk, self.c.pk, self.ev(rev).pk, {"limit": "1"}
        )
        second = review.history(
            self.owner,
            self.org.pk,
            self.c.pk,
            self.ev(rev).pk,
            {"limit": "1", "cursor": first["next_cursor"]},
        )
        self.assertEqual(
            [first["items"][0]["version"], second["items"][0]["version"]], [2, 1]
        )
        with self.assertRaises(APIException):
            self.move(rev, "compensate", usr=self.editor)
        undo = self.move(rev, "compensate")
        comp = Tx.objects.get(pk=undo["movement_id"])
        self.assertEqual(str(comp.reverses_id), t["movement_id"])
        self.assertEqual(self.balance()["amount"], "1000.00")
        gap = current()
        self.assertEqual((gap["review_required"],gap["correction_required"]),(1,1))
        with self.assertRaises(APIException):
            self.move(rev,usr=self.editor)
        self.assertEqual(
            self.balance(
                as_of=(comp.effective_at - timedelta(microseconds=1)).isoformat()
            )["amount"],
            "1200.00",
        )
        self.move(rev)
        self.assertFalse(current()["blocking"])
        self.assertEqual(self.balance()["amount"], "1180.00")
        with self.assertRaises(APIException):
            self.move(rev, "compensate")
        self.assertEqual(Tx.objects.count(), 3)

    def test_removed_pending_and_unproven_account_dont_change_cash(self):
        p = self.change("pending", pending=True)
        rem = self.change("pending", kind="removed", external_account_id=None)
        self.seal(p, rem)
        self.assertEqual(self.info(rem)["status"], "removed")
        unknown = self.change("never-seen", kind="removed", external_account_id=None)
        self.seal(unknown)
        self.assertEqual(self.info(unknown)["issue"], "unmapped_provider_identity")
        self.assertFalse(Source.objects.exists())

    def test_owner_reviewed_metadata_and_stale_etag(self):
        original = self.change("m")
        changed = self.change("m", kind="modified", description="Renamed merchant")
        self.seal(original)
        ex = self.info(original)
        self.move(original)
        self.seal(changed)
        self.assertEqual(self.info(changed)["allowed_actions"], ["accept_metadata"])
        with self.assertRaises(APIException):
            review.decide(
                self.owner,
                self.org.pk,
                self.c.pk,
                self.ev(changed).pk,
                {"action": "accept_metadata", "reason": "Reviewed change"},
                ex["etag"],
                str(uuid4()),
                str(uuid4()),
            )
        self.move(changed, "accept_metadata")
        self.assertEqual(Tx.objects.count(), 1)
        self.assertEqual(Tx.objects.get().description, "Synthetic receipt")

    def test_financial_authority_scope_and_immutable_source(self):
        ev = self.change("safe")
        self.seal(ev)
        with self.assertRaises(APIException):
            self.move(ev, usr=self.viewer)
        with self.assertRaises(APIException):
            self.info(ev, self.other)
        with self.assertRaises(IntegrityError), transaction.atomic():
            Event.objects.filter(pk=self.ev(ev).pk).update(amount=Decimal(1))
        self.move(ev)
        self.assertEqual(Tx.objects.count(), 1)
        with self.assertRaises(IntegrityError), transaction.atomic():
            ReviewDecision.objects.filter(event=self.ev(ev)).delete()

    def test_exact_inbox_scope_totals_and_cursor_binding(self):
        self.seal(self.change("a", "50.00"), self.change("b", "-40.00"))
        first = review.inbox(
            self.owner,
            self.org.pk,
            self.c.pk,
            {"limit": "1", "account_id": str(self.account.pk)},
        )
        self.assertEqual(first["status_counts"], {"eligible": 2})
        self.assertEqual(first["eligible"], 2)
        self.assertEqual(first["total"], 2)
        self.assertEqual(Decimal(first["totals"][0]["amount"]), Decimal(10))
        nextq = {
            "limit": "1",
            "account_id": str(self.account.pk),
            "cursor": first["next_cursor"],
        }
        another = review.inbox(self.owner, self.org.pk, self.c.pk, nextq)
        self.assertNotEqual(first["items"][0]["id"], another["items"][0]["id"])
        with self.assertRaises(APIException):
            review.inbox(self.editor, self.org.pk, self.c.pk, nextq)

    def test_c_active_obligation_blocks_and_release_does_not_move_cash(self):
        from tests.settlement_dependency_fixture import opened, link, release

        orig = self.change("linked", "200")
        changed = self.change("linked", "180", "modified")
        self.seal(orig)
        initial = self.move(orig)
        tx = self.must(self.client.get(self.tx + "/" + initial["movement_id"]), 200)
        self.must(
            self.set_class(tx, [self.component(1, "200", "operating_revenue")]), 201
        )
        tx = self.must(self.client.get(self.tx + "/" + initial["movement_id"]), 200)
        alloc = link(self, self.prefix, opened(self, self.prefix), tx, amount="120")
        self.seal(changed)
        before = (
            Tx.objects.count(),
            ReviewDecision.objects.count(),
            ExchangeRateSnapshot.objects.count(),
        )
        with self.assertRaises(APIException):
            self.move(changed, "compensate")
        self.assertEqual(
            (
                Tx.objects.count(),
                ReviewDecision.objects.count(),
                ExchangeRateSnapshot.objects.count(),
            ),
            before,
        )
        self.assertEqual(self.balance()["amount"], "1200.00")
        tx = self.must(self.client.get(self.tx + "/" + initial["movement_id"]), 200)
        release(self, self.prefix, alloc, tx)
        self.assertEqual(self.balance()["amount"], "1200.00")
        self.move(changed, "compensate")
        self.assertEqual(self.balance()["amount"], "1000.00")

    def test_later_trusted_statement_id_is_not_provider_identity(self):
        from apps.ingestion.review import build
        from apps.ingestion.normalization import config
        from types import SimpleNamespace

        evt = self.change("bank", "25.00")
        self.seal(evt)
        post = self.move(evt)
        b = SimpleNamespace(
            account=self.account, organization=self.org, format="csv", sha256="d" * 64
        )
        mapping = config(
            {
                "columns": {"date": 0, "description": 1, "amount": 2, "external_id": 3},
                "timezone": "UTC",
                "assume_currency": True,
                "scheme": "separate-csv-namespace",
            }
        )
        table = {
            "rows": [
                (1, ["Date", "Memo", "Amount", "ID"]),
                (2, ["2024-04-01", "Different memo", "25.00", "bank"]),
            ],
            "sheet": "",
        }
        rows, total = build(b, mapping, table, {})
        self.assertEqual((rows[0][0]["decision"], total["possible"]), ("possible", 1))
        self.assertEqual(rows[0][0]["evidence"]["candidates"], [post["movement_id"]])
        rows, total = build(
            b,
            mapping,
            table,
            {
                "2": {
                    "action": "skip",
                    "reason": "Checked statement reference",
                    "target_id": post["movement_id"],
                }
            },
        )
        self.assertEqual(
            (rows[0][0]["decision"], total["ready"], self.balance()["amount"]),
            ("duplicate", 0, "1025.00"),
        )
        self.assertEqual(Tx.objects.count(), 1)

    def test_replay_revalidates_mode_generation_role_and_mapping(self):
        evt = self.change("proof")
        self.seal(evt)
        e = self.ev(evt)
        etag = self.info(evt, self.editor)["etag"]
        key = str(uuid4())
        data = {"action": "approve", "reason": "Reviewed captured source"}

        def request():
            return review.decide(
                self.editor, self.org.pk, self.c.pk, e.pk, data, etag, key, str(uuid4())
            )

        result = request()
        self.assertEqual(request()["id"], result["id"])
        with (
            patch.dict(os.environ, {"FINORA_BANK_MODE": "disabled"}),
            self.assertRaises(APIException),
        ):
            request()
        self.ext.revision += 1
        self.ext.save(update_fields=["revision"])
        with self.assertRaises(APIException):
            request()
        self.assertEqual(Tx.objects.count(), 1)

    def test_partial_round_is_not_financial_evidence(self):
        ev = self.change("unsealed")
        job = SyncJob.objects.create(
            organization=self.org,
            connection=self.c,
            actor=self.owner,
            request_key=uuid4(),
            origin="manual",
            intent_digest="d" * 64,
            generation=1,
            scope_revision=1,
            actor_revision=1,
            state="success",
        )
        rnd = SyncRound.objects.create(
            organization=self.org,
            connection=self.c,
            job=job,
            generation=1,
            attempt=1,
            state="staging",
        )
        with self.assertRaises(IntegrityError), transaction.atomic():
            seal_page_facts(self.org, self.c, rnd.pk, {self.bank_account_ref: self.ext}, [ev])
        self.assertFalse(Event.objects.filter(round=rnd).exists())
        self.assertEqual(self.balance()["amount"], "1000.00")

    def test_future_evidence_not_charged_to_earlier_period_but_posted_correction_is(
        self,
    ):
        from datetime import datetime, UTC
        from apps.integration.provider_coverage import evidence

        start = datetime(2024, 4, 1, tzinfo=UTC)
        end = datetime(2024, 5, 1, tzinfo=UTC)
        orig = self.change("old", "200", day="2024-04-01")
        future = self.change("later", "20.00", day="2024-06-01")
        self.seal(future)
        p = evidence(self.account, start, end)
        self.assertFalse(p["interval_proven"])
        self.assertEqual((p["current_identities"], p["review_required"]), (0, 0))
        self.seal(orig)
        self.move(orig)
        changed = self.change("old", "180", "modified", day="2024-06-15")
        self.seal(changed)
        p = evidence(self.account, start, end)
        self.assertEqual((p["current_identities"], p["correction_required"]), (1, 1))
        self.assertIn("PROVIDER_CORRECTION_PENDING", p["reason_codes"])
        self.assertEqual(self.balance()["amount"], "1200.00")

    def test_d_provider_fx_missing_current_resolution_and_frozen_report_source(self):
        from django.test import override_settings
        from apps.fx import services as fx
        from tests.test_fx import quote
        from apps.reporting import evidence, render
        from apps.reporting.models import ReportSnapshot

        self.enterContext(override_settings(FX_FIXTURE_MODE=True))
        self.enterContext(
            patch.dict(
                os.environ,
                {
                    "FINORA_STATEMENT_KEY": base64.b64encode(
                        secrets.token_bytes(32)
                    ).decode()
                },
            )
        )
        eur = self.create(
            name="Separate euro account", opening_balance="0", currency="EUR"
        )
        self.ext=self.external(FinancialAccount.objects.get(pk=eur["id"]),"EUR","euro-acct")
        # Only test fixture variables name external references; none is returned in a trace/export.
        private_id = "private-provider-reference-fixture-2024"
        first = self.change(private_id, "100.00", currency="EUR")
        later = self.change(
            "different-private-provider-reference",
            "20.00",
            currency="EUR",
            day="2024-04-02",
        )
        fx.ingest(quote())
        self.seal(first, later)

        def report():
            res = self.client.get(
                self.prefix + "/reports/cash-flow",
                {
                    "from": "2024-04-01",
                    "to_exclusive": "2024-05-01",
                    "account_id": eur["id"],
                },
            )
            return self.must(res, 200)

        def capture(r):
            body = {
                "type": r["report_type"],
                "query": r["query"],
                "report_token": r["report_token"],
                "expected_fingerprint": r["fingerprint"],
                "expected_data_revision": r["scope"]["data_revision"],
            }
            return ReportSnapshot.objects.get(
                pk=self.must(self.post(self.prefix + "/reports/snapshots", body))["id"]
            )

        before = capture(report())
        self.assertEqual(
            evidence.read_projection(before)["native"]["EUR"]["closing"], "0.00"
        )
        self.move(first)
        result = self.move(later)
        after = report()
        scope = after["scope"]
        self.assertEqual(
            (
                after["native"]["EUR"]["closing"],
                after["base_flow"]["net"],
                after["base_flow"]["missing_count"],
            ),
            ("120.00", "110.00", 1),
        )
        self.assertNotIn("closing", after["base_flow"])
        snap = capture(after)
        pinned = evidence.read_projection(snap)
        csv = render.csv_bytes(snap, pinned, snap.captured_at)
        event = self.ev(first)
        self.assertTrue(str(event.pk).encode() in csv)
        self.assertNotIn(private_id.encode(), csv)
        self.assertEqual(
            evidence.read_projection(before)["native"]["EUR"]["closing"], "0.00"
        )
        t = self.must(self.client.get(self.tx + "/" + result["movement_id"]), 200)
        self.must(
            self.client.post(
                self.prefix + "/exchange-rates/overrides",
                {
                    "transaction_id": t["id"],
                    "rate": "1.20",
                    "rate_on": t["valuation"]["business_date"],
                    "reason": "Confirmed test rate evidence",
                },
                content_type="application/json",
                HTTP_IF_MATCH=t["valuation"]["etag"],
                HTTP_IDEMPOTENCY_KEY=str(uuid4()),
            )
        )
        self.assertEqual(report()["base_flow"]["net"], "134.00")
        self.assertEqual(evidence.read_projection(snap)["base_flow"]["net"], "110.00")
        self.assertEqual(render.csv_bytes(snap, pinned, snap.captured_at), csv)

    def test_future_and_excess_precision_are_not_reviewable_movements(self):
        ch = self.change("too-precise", "0.123")
        later = self.change("future", "12.50", day="2099-01-01")
        self.seal(ch, later)
        for event in (ch, later):
            self.assertEqual(self.info(event)["status"], "invalid")
            with self.assertRaises(APIException):
                self.move(event)
        self.assertEqual(
            (Source.objects.count(), self.balance()["amount"]), (0, "1000.00")
        )

    def test_source_native_exponent_and_original_offset_survive_utc_storage(self):
        kwd = self.create(name="Test KWD", opening_balance="0", currency="KWD")
        self.ext = self.external(FinancialAccount.objects.get(pk=kwd["id"]), "KWD", "kd")
        # Its UTC instant lies on the previous day. The original calendar day and
        # offset are evidence in their own right, not inferred from the ledger.
        item = self.change("source-offset", "1.234", currency="KWD",
                           effective_timestamp="2024-04-01T00:02:05.123456+05:45")
        self.seal(item)
        d = self.info(item)
        self.assertEqual((d["amount"], d["source_amount"], d["native_minor_units"],
                          d["effective_date"], d["effective_timestamp"], d["source_utc_offset"]),
                         ("1.234", "-1.234", 3, "2024-04-01",
                          "2024-03-31T18:17:05.123456+00:00", "+05:45"))
        tx = self.move(item)
        row = self.must(self.client.get(self.tx + "/" + tx["movement_id"]), 200)
        self.assertEqual((row["provider_lineage"]["source_utc_offset"],
                          row["provider_lineage"]["native_minor_units"]), ("+05:45", 3))
        yen = self.create(name="Test JPY", opening_balance="0", currency="JPY")
        self.ext = self.external(FinancialAccount.objects.get(pk=yen["id"]), "JPY", "yen")
        yen_fact = self.change("source-yen", "123", currency="JPY")
        self.seal(yen_fact)
        d = self.info(yen_fact)
        self.assertEqual((d["amount"], d["native_minor_units"], d["precision"],
                          d["source_utc_offset"], d["effective_timestamp"]),
                         ("123", 0, "date_only", None, None))
        zero_offset = self.change("offset-unknown", "4", currency="JPY",
                                  effective_timestamp="2024-04-01T00:22:00-00:00")
        self.seal(zero_offset)
        self.assertEqual(self.info(zero_offset)["source_utc_offset"], "-00:00")
        removal = self.change("source-yen", kind="removed")
        self.seal(removal)
        d = self.info(removal)
        self.assertEqual((d["amount"], d["native_minor_units"], d["precision"],
                          d["source_utc_offset"]), (None, None, "unknown", None))
        with self.assertRaises(IntegrityError), transaction.atomic():
            Event.objects.filter(pk=self.ev(item).pk).update(source_utc_offset="Z")

    def test_collision_disputes_existing_cash_and_withdrawn_duplicate_never_owns_it(self):
        from datetime import datetime, UTC
        from apps.integration.provider_coverage import evidence
        def current():
            return evidence(self.account, datetime(2024,4,1,tzinfo=UTC), datetime(2024,5,1,tzinfo=UTC))
        original = self.change("reused", "8.00")
        self.seal(original)
        self.move(original)
        peer = self.change("reused", "8.00", external_account_id="unmapped-separate")
        self.seal(peer)
        self.assertEqual(self.info(original)["status"], "disputed")
        self.assertIn("PROVIDER_REVIEW_REQUIRED", current()["reason_codes"])
        original_tx = Tx.objects.get()
        self.assertTrue(review.has_open_correction(original_tx))
        self.assertEqual(self.balance()["amount"], "1008.00")
        manual = self.create_tx("7")
        dup = self.change("later-removed", "7")
        self.seal(dup)
        self.move(dup, "duplicate", target_id=manual["id"])
        withdraw = self.change("later-removed", kind="removed")
        self.seal(withdraw)
        self.assertEqual(self.info(withdraw)["status"], "disputed")
        self.assertNotIn("compensate", self.info(withdraw)["allowed_actions"])
        self.assertEqual(current()["review_required"], 3)
        self.assertEqual(self.balance()["amount"], "1015.00")
