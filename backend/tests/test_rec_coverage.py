"""Coverage assertions, not synthetic cash or inferred completeness (PostgreSQL)."""

import copy
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Barrier
from unittest.mock import patch
from uuid import uuid4

from django.db import close_old_connections, connection, IntegrityError, transaction
from django.test import TestCase, TransactionTestCase
from django.utils import timezone
from rest_framework.exceptions import NotFound, PermissionDenied, ValidationError

from apps.accounts import services as base
from apps.accounts.models import FinancialAccount, WriteReceipt
from apps.audit.models import AuditLog
from apps.finance import rec_coverage as cov, reconciliation as rec, services as cash
from apps.finance.models import Reconciliation
from apps.finance.rec_coverage_models import CoverageDeclaration as Claim
from apps.ingestion import retention
from apps.ingestion.models import ImportOutcome, Transaction
from apps.organizations.models import OrganizationMembership
from tests import test_statement_import as imports
from tests.test_accounts import FinancialFixture


def scope(account, start="2024-04-01", end="2024-05-01"):
    return {"account_id": account["id"], "period_start": start, "period_end": end}


def claim(query, **more):
    return {
        **query,
        "source_type": "manual",
        "source_reference": "Fixture journal 4",
        "reason": "Checked all pages of the journal",
        **more,
    }


def read(case, query, **more):
    return cov.coverage(case.owner, case.org.pk, query | more)


def tag(case, query):
    return '"' + read(case, query)["fingerprint"] + '"'


def save(case, query, **more):
    return cov.declare(
        case.owner, case.org.pk, claim(query, **more), str(uuid4()), uuid4(), tag(case, query)
    )["id"]


def movement(case, account, when):
    return cash.create(
        case.owner,
        case.org.pk,
        {
            "account_id": account["id"],
            "effective_at": when,
            "amount": "1",
            "currency": "USD",
            "description": "Fixture cash",
        },
        str(uuid4()),
        uuid4(),
    )


class Coverage(FinancialFixture, TestCase):
    def setUp(self):
        super().setUp()
        self.a = self.create()
        self.q = scope(self.a)

    def test_zero_unknown_overlap_adjacent_interior_gap(self):
        before = read(self, self.q)
        self.assertEqual((before["state"], before["gap_count"]), ("not_assessed", 1))
        for left, right in ((1, 5), (4, 8), (8, 10)):
            save(self, scope(self.a, f"2024-04-{left:02d}", f"2024-04-{right:02d}"))
        save(self, scope(self.a, "2024-04-12"))
        result = read(self, self.q)
        self.assertEqual(result["state"], "partial")
        self.assertEqual(
            result["gaps"],
            [
                {
                    "period_start": "2024-04-10T00:00:00+00:00",
                    "period_end": "2024-04-12T00:00:00+00:00",
                }
            ],
        )
        save(self, scope(self.a, "2024-04-10", "2024-04-12"))
        complete = read(self, self.q)
        self.assertEqual((complete["state"], complete["gaps"]), ("attested", []))
        self.assertEqual(complete, read(self, self.q))
        self.assertFalse(Transaction.objects.exists())
        self.assertEqual(read(self, scope(self.create(name="Unrelated")))["state"], "not_assessed")

    def test_changed_scope_stale_cursor_and_bounded_projection(self):
        for label in ("one", "two", "three"):
            save(self, self.q, source_reference=f"Fixture {label}")
        first = read(self, self.q, limit="1")
        self.assertEqual(first["declaration_count"], 3)
        self.assertEqual(first["state"], "attested")
        cursor = first["meta"]["next_cursor"]
        other = self.create(name="Fixture 2")
        retry = {"limit": "1", "cursor": cursor}
        with self.assertRaises(ValidationError):
            read(self, scope(other), **retry)
        with self.assertRaises(ValidationError):
            cov.coverage(self.editor, self.org.pk, self.q | retry)
        with self.assertRaises(ValidationError):
            read(self, self.q, cursor=cursor, limit="2")
        second = read(self, self.q, **retry)
        self.assertNotEqual(first["declarations"], second["declarations"])
        self.assertEqual(first["fingerprint"], second["fingerprint"])
        save(self, self.q)
        with self.assertRaises(cov.StaleCursor):
            read(self, self.q, **retry)

    def test_supersede_withdraw_replay_and_revoked_actor(self):
        event, key = str(uuid4()), str(uuid4())
        first = claim(self.q, event_id=event)
        etag = tag(self, self.q)

        def attempt(body, original=key):
            return cov.declare(self.editor, self.org.id, body, original, uuid4(), etag)

        original = attempt(first)
        corrected = save(
            self, self.q, supersedes_id=original["id"], reason="Scope reconfirmed by owner"
        )
        save(
            self,
            self.q,
            supersedes_id=corrected,
            reason="Source no longer trusted",
            withdrawal=True,
        )
        self.assertEqual(read(self, self.q)["state"], "not_assessed")
        self.assertEqual(read(self, self.q)["declaration_count"], 0)
        self.assertEqual(Claim.objects.count(), 3)
        WriteReceipt.objects.update(expires_at=timezone.now() - timedelta(days=1))
        self.assertEqual(attempt(first), original)
        self.assertEqual(Claim.objects.count(), 3)
        self.assertEqual(AuditLog.objects.filter(action__startswith="coverage.").count(), 3)
        with self.assertRaises(base.Conflict):
            attempt(first | {"reason": "A different conclusion"})
        with self.assertRaises(base.Conflict):
            attempt(first | {"reason": "Same event changed"}, str(uuid4()))
        with self.assertRaises(base.Stale):
            save(self, self.q, supersedes_id=original["id"])
        OrganizationMembership.objects.filter(organization=self.org, user=self.editor).update(
            state="revoked"
        )
        with self.assertRaises(NotFound):
            attempt(first)

    def test_manual_claim_and_review_changed_by_backdate_but_not_reporting(self):
        entry = movement(self, self.a, "2024-04-05T12:00:00Z")
        previous = save(self, self.q)
        known = tag(self, self.q)
        movement(self, self.create(name="B"), "2024-04-06T12:00:00Z")
        movement(self, self.a, "2024-05-01T00:00:00Z")
        cash.classify(
            self.owner,
            self.org.id,
            entry["id"],
            {
                "expected_revision": 1,
                "reason": "Synthetic classification",
                "allocations": [{"component_no": 1, "amount": "1", "kind": "operating_revenue"}],
            },
            '"1"',
            str(uuid4()),
            uuid4(),
        )
        self.assertEqual(tag(self, self.q), known)
        movement(self, self.a, "2024-04-02T12:00:00Z")
        later = read(self, self.q)
        self.assertFalse(later["declarations"][0]["eligible"])
        self.assertIn("SOURCE_STALE", later["reason_codes"])
        self.assertEqual(later["state"], "partial")
        with self.assertRaises(base.Stale):
            cov.declare(
                self.owner,
                self.org.id,
                claim(self.q, supersedes_id=previous),
                str(uuid4()),
                uuid4(),
                known,
            )
        save(self, self.q, supersedes_id=previous, reason="Reviewed the late posting")
        self.assertEqual(read(self, self.q)["state"], "attested")

    def test_no_partial_decision_on_audit_failure(self):
        self.org.refresh_from_db()
        revision = self.org.data_revision
        receipts = WriteReceipt.objects.count()
        with patch.object(cov.base, "log", side_effect=RuntimeError("audit unavailable")):
            with self.assertRaises(RuntimeError):
                save(self, self.q)
        self.org.refresh_from_db()
        self.assertEqual(self.org.data_revision, revision)
        self.assertFalse(Claim.objects.exists())
        self.assertEqual(WriteReceipt.objects.count(), receipts)

    def test_authorization_and_explicit_scope(self):
        old = tag(self, self.q)

        def attempt(user, data, etag=old):
            return cov.declare(user, self.org.id, data, str(uuid4()), uuid4(), etag)

        with self.assertRaises(PermissionDenied):
            attempt(self.viewer, claim(self.q))
        with self.assertRaises(NotFound):
            attempt(self.other, claim(self.q))
        with self.assertRaises(NotFound):
            attempt(self.owner, claim(self.q, batch_id=str(uuid4()), source_type="statement"))
        with self.assertRaises(base.Stale):
            attempt(self.owner, claim(self.q), None)
        for extra in (
            {"reason": " "},
            {"period_start": "2018-05-01"},
            {"period_end": "2024-03-01"},
            {"source_reference": "x"},
            {"batch_id": str(uuid4())},
            {"withdrawal": True},
            {"nonmovement_reason": "Excluded source"},
            {"state": "attested"},
            {"source_type": "statement"},
        ):
            with self.subTest(extra=extra), self.assertRaises(ValidationError):
                attempt(self.owner, claim(self.q, **extra))
        save(self, self.q)
        base.edit(self.owner, self.org.id, self.a["id"], {"state": "archived"}, '"1"', uuid4())
        self.assertEqual(cov.coverage(self.viewer, self.org.pk, self.q)["state"], "attested")
        with self.assertRaises(base.Conflict):
            save(self, self.q, source_reference="Other fixture source")

    def test_database_immutable_identity_and_lineage(self):
        prior = Claim.objects.get(pk=save(self, self.q))
        with self.assertRaises(IntegrityError), transaction.atomic():
            Claim.objects.update(reason="Not a correction")
        with self.assertRaises(IntegrityError), transaction.atomic():
            Claim.objects.all().delete()
        other = self.create(name="Other account")
        for fields in (
            {"account_id": other["id"], "supersedes_id": prior.pk},
            {"currency_id": "EUR"},
            {"actor": self.viewer},
            {"organization": self.org2},
            {"period_end": prior.period_start},
            {"period_start": prior.period_start - timedelta(days=2600)},
            {"source_digest": "a" * 64},
            {"reason": " "},
            {"source_type": "statement"},
            {"withdrawal": True},
            {"reporting_timezone": "Asia/Bishkek"},
            {"period_end": timezone.now() + timedelta(days=5)},
        ):
            with self.subTest(fields=fields), self.assertRaises(
                IntegrityError
            ), transaction.atomic():
                duplicate = copy.copy(prior)
                duplicate.pk, duplicate.event_id = uuid4(), uuid4()
                duplicate.request_key_hash = "b" * 64
                for name, value in fields.items():
                    setattr(duplicate, name, value)
                duplicate.save(force_insert=True)
        self.assertEqual(Claim.objects.count(), 1)


class Competition(FinancialFixture, TransactionTestCase):
    def test_same_review_revision_has_one_winner(self):
        q = scope(self.create())
        previous = save(self, q)
        etag = tag(self, q)
        barrier = Barrier(2)

        def submit(label):
            close_old_connections()
            try:
                barrier.wait(timeout=10)
                return cov.declare(
                    self.owner,
                    self.org.id,
                    claim(q, supersedes_id=previous, reason=f"Checked again: {label}"),
                    str(uuid4()),
                    uuid4(),
                    etag,
                )["id"]
            except base.Stale:
                return "stale"
            finally:
                connection.close()

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(submit, ("A", "B")))
        self.assertEqual(results.count("stale"), 1)
        self.assertEqual(Claim.objects.count(), 2)
        row = read(self, q)["declarations"][0]
        self.assertEqual(row["supersedes_id"], previous)
        self.assertIn(row["id"], results)
        self.assertEqual(AuditLog.objects.filter(action="coverage.corrected").count(), 1)
        self.assertFalse(Transaction.objects.exists())


class CoverageStatements(TransactionTestCase):
    """Existing import workflow; fixture substitutes transport, not finance or DB."""

    def setUp(self):
        case = self.case = imports.StatementFlows()
        case.client = self.client
        self.addCleanup(case.doCleanups)
        case.setUp()
        self.q = scope(case.account)

    def test_date_only_intraday_boundary_uses_source_zone_and_dst(self):
        case = self.case
        batch = case.post_rows(
            case.preview(
                b"Date,Description,Amount,ID\n2024-03-10,Item,20,fixture\n",
                cfg=imports.M | {"timezone": "America/New_York"},
            )
        )
        # Source-local 10 March lasts 23 hours, although the organization is UTC.
        midnight = "2024-03-10T05:00:00Z"
        following = "2024-03-11T04:00:00Z"
        save(
            case,
            scope(case.account, midnight, "2024-03-12T04:00:00Z"),
            source_type="statement",
            batch_id=str(batch.pk),
        )
        self.assertEqual(read(case, scope(case.account, midnight, following))["state"], "attested")
        for start, end, gap_start, gap_end in (
            (midnight, "2024-03-10T12:00:00Z", midnight, "2024-03-10T12:00:00Z"),
            ("2024-03-10T12:00:00Z", "2024-03-11T12:00:00Z", "2024-03-10T12:00:00Z", following),
        ):
            query = scope(case.account, start, end)
            result = read(case, query)
            self.assertEqual(result["state"], "partial")
            self.assertIn("DATE_ONLY_BOUNDARY", result["reason_codes"])
            self.assertEqual(
                result["gaps"],
                [
                    {
                        "period_start": gap_start.replace("Z", "+00:00"),
                        "period_end": gap_end.replace("Z", "+00:00"),
                    }
                ],
            )
        self.assertEqual(Transaction.objects.count(), 1)

    def test_invalid_only_review_is_not_a_coverage_interval(self):
        case, q = self.case, self.q
        batch = case.post_rows(
            case.preview(
                b"Date,Description,Amount,ID\n2024-04-01,bad,not-money,X\n2024-04-02,Total,123,Z\n"
            )
        )
        summary = read(case, q)["sources"][0]
        self.assertEqual((summary["invalid"], summary["ignored"], summary["posted"]), (1, 1, 0))
        save(
            case,
            q,
            source_type="statement",
            batch_id=str(batch.pk),
            nonmovement_reason="Reviewed annotation only; no cash effect.",
        )
        after = read(case, q)
        self.assertTrue(after["sources"][0]["invalid_resolved"])
        self.assertFalse(after["declarations"][0]["eligible"])
        self.assertEqual(after["state"], "partial")
        save(case, q, reason="Separately checked empty journal for this interval")
        self.assertEqual(read(case, q)["state"], "attested")
        self.assertFalse(Transaction.objects.exists())

    def test_existing_canonical_file_exclusions_need_specific_disposition(self):
        case, q = self.case, self.q
        batch = case.preview()
        source = {"source_type": "statement", "batch_id": str(batch.pk)}
        with self.assertRaises(base.Conflict):
            save(case, q, **source)
        case.post_rows(batch)
        summary = read(case, q)
        row = summary["sources"][0]
        self.assertEqual(
            (row["posted"], row["skipped"], row["invalid"], row["date_only"]), (7, 1, 1, 8)
        )
        self.assertTrue(row["eligible"])
        self.assertEqual((row["mapping_version"], row["preview_version"]), (1, 1))
        self.assertIn("INVALID_ROWS", summary["reason_codes"])
        self.assertEqual(summary["state"], "partial")
        # A matching ledger and an independent, overlapping claim cannot erase
        # an excluded invalid statement row.
        self.assertEqual(case.balance()["amount"], "1255.00")
        save(case, q)
        self.assertEqual(read(case, q)["state"], "partial")
        claim_id = save(case, q, **source)
        self.assertEqual(read(case, q)["state"], "partial")
        save(
            case,
            q,
            **source,
            supersedes_id=claim_id,
            nonmovement_reason="The excluded line is a heading, not a cash movement.",
        )
        reviewed = read(case, q)
        self.assertTrue(reviewed["sources"][0]["invalid_resolved"])
        self.assertEqual(reviewed["state"], "attested")
        self.assertEqual(ImportOutcome.objects.filter(result="invalid").count(), 1)
        self.assertEqual(Transaction.objects.count(), 7)
        pre = rec.preview(case.owner, case.org.id, q)
        answer = rec.create(
            case.owner,
            case.org.id,
            {
                **q,
                "observed_closing": "1255.00",
                "boundary_claim": "before_exclusive_end",
                "reason": "Synthetic closing statement at the exclusive boundary",
            },
            str(uuid4()),
            uuid4(),
            '"' + pre["fingerprint"] + '"',
        )
        decision = rec.review(
            case.owner,
            case.org.id,
            answer["id"],
            {"reason": "Reviewed the independent control"},
            str(uuid4()),
            uuid4(),
            '"' + answer["fingerprint"] + '"',
        )
        self.assertEqual(decision["status"], "reconciled")
        check = Reconciliation.objects.get(pk=decision["id"])
        self.assertTrue(rec.verify(check))
        with connection.cursor() as cursor:
            cursor.execute(
                """
                SELECT count(rec_declaration_id),count(rec_batch_id),count(rec_preview_id)
                FROM finance_reconciliationevidence WHERE reconciliation_id=%s
            """,
                [check.pk],
            )
            self.assertEqual(cursor.fetchone(), (3, 3, 3))
        source_pin = next(p for p in self.pins() if p["kind"] == "statement")
        self.assertTrue(source_pin["original_available"] and source_pin["raw_available"])
        with patch("django.utils.timezone.now", return_value=timezone.now() + timedelta(days=91)):
            retention.sweep(dry=False)
        after = next(p for p in self.pins() if p["kind"] == "statement")
        self.assertFalse(after["original_available"] or after["raw_available"])
        for field in (
            "outcome_digest",
            "preview_digest",
            "preview_id",
            "mapping_id",
            "posted",
            "skipped",
        ):
            self.assertEqual(source_pin[field], after[field])
        self.assertNotEqual(read(case, q)["fingerprint"], reviewed["fingerprint"])
        self.assertEqual(read(case, q)["state"], "attested")
        self.assertTrue(rec.verify(check))
        self.assertTrue(rec.detail(case.owner, case.org.id, check.pk)["stale"])
        self.assertEqual(Transaction.objects.count(), 7)

    def pins(self):
        account = FinancialAccount.objects.get(pk=self.q["account_id"])
        start, end = cov.period(account, self.q["period_start"], self.q["period_end"])
        with transaction.atomic():
            cov.authorized_org(self.case.owner, self.case.org.pk)
            return cov.assess(account=account, period_start=start, period_end=end)["evidence"]

    def test_skip_only_does_not_extend_coverage_rollback_cannot_attest(self):
        case, q = self.case, self.q
        first = case.post_rows(
            case.preview(b"Date,Description,Amount,ID\n2024-04-01,First,200,A\n")
        )
        skipped = case.post_rows(
            case.preview(b"Date,Description,Amount,ID\n2024-04-01,First,200,A")
        )
        by_id = {s["batch_id"]: s for s in read(case, q)["sources"]}
        self.assertEqual(
            (by_id[str(skipped.pk)]["skipped"], by_id[str(skipped.pk)]["posted"]), (1, 0)
        )
        self.assertFalse(by_id[str(skipped.pk)]["eligible"])
        with self.assertRaises(base.Conflict):
            save(case, q, source_type="statement", batch_id=str(skipped.pk))
        with self.assertRaises(base.Conflict):
            save(
                case,
                scope(case.account, "2024-04-02"),
                source_type="statement",
                batch_id=str(first.pk),
            )
        save(case, q, source_type="statement", batch_id=str(first.pk))
        self.assertEqual(read(case, q)["state"], "attested")
        self.assertEqual(Transaction.objects.count(), 1)
        case.call(
            first,
            "rollback",
            {
                "confirm": True,
                "password": "Synthetic fixture pass 05!",
                "reason": "Corrected statement replaced in a synthetic test",
            },
        )
        self.assertEqual(case.worker(first).phase, "done")
        rolled = read(case, q)
        self.assertEqual(rolled["state"], "partial")
        self.assertFalse(rolled["declarations"][0]["eligible"])
        self.assertEqual(Transaction.objects.count(), 2)
        self.assertEqual(
            ImportOutcome.objects.get(record__batch=skipped).movement_id,
            ImportOutcome.objects.get(record__batch=first).movement_id,
        )
        with self.assertRaises(base.Conflict):
            save(case, q, source_type="statement", batch_id=str(first.pk))
