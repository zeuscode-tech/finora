"""Additional lifecycle/replay invariants, exercised with real PostgreSQL transactions."""

import hashlib
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from decimal import Decimal
from threading import Barrier
from uuid import uuid4

from django.db import (
    DatabaseError,
    IntegrityError,
    close_old_connections,
    connection,
    transaction,
)
from django.test import TestCase, TransactionTestCase
from django.utils import timezone

from apps.accounts import services as base
from apps.accounts.models import WriteReceipt
from apps.audit.models import AuditLog
from apps.finance import obligations as api, services as posting
from apps.finance.obligation_models import (
    Obligation,
    ObligationEvent as Event,
    ObligationSettlement as S,
)
from tests.test_obligation_domain import Fixture, token


class PermanentRequests(Fixture, TestCase):
    def test_original_http_key_and_permanent_event_both_survive_receipt(self):
        key, event = token(), token()
        body = {
            "direction": "receivable",
            "counterparty": "Synthetic",
            "currency": "USD",
            "total_amount": "50",
            "event_id": event,
        }
        before = api.create(self.owner, self.org.id, body, key, uuid4())
        WriteReceipt.objects.update(expires_at=timezone.now() - timedelta(days=2))
        with self.assertRaises(base.Conflict):
            api.create(
                self.owner, self.org.id, body | {"event_id": token()}, key, uuid4()
            )
        with self.assertRaises(base.Conflict):
            api.create(
                self.owner, self.org.id, body | {"total_amount": "60"}, token(), uuid4()
            )
        self.assertEqual(
            before,
            api.create(
                self.owner, self.org.id, body | {"total_amount": "50.00"}, key, uuid4()
            ),
        )
        after = api.create(
            self.owner, self.org.id, body | {"event_id": token()}, token(), uuid4()
        )
        self.assertNotEqual(before["id"], after["id"])
        e = Event.objects.get(obligation_id=before["id"])
        self.assertEqual(e.request_key_hash, hashlib.sha256(key.encode()).hexdigest())
        self.assertEqual(e.request_scope, "obl:create:")
        self.assertEqual(Obligation.objects.count(), 2)
        self.force_constraints()

    def test_patch_is_one_http_endpoint_not_two_actions(self):
        o = self.commitment("100")
        key, event = token(), token()
        b = {
            "due_on": "2025-02-02",
            "reason": "Previously unspecified",
            "event_id": event,
        }
        r = api.change(self.owner, self.org.id, o.pk, b, '"1"', key, uuid4())
        delta = Event.objects.count()
        # Every combination that reuses one of the identities must be refused for a changed action.
        for expire in (False, True):
            if expire:
                WriteReceipt.objects.update(
                    expires_at=timezone.now() - timedelta(days=2)
                )
            for k, req in ((key, token()), (token(), event)):
                with self.subTest(expire=expire), self.assertRaises(base.Conflict):
                    api.change(
                        self.owner,
                        self.org.id,
                        o.pk,
                        {
                            "status": "cancelled",
                            "reason": "Earlier change reversed",
                            "event_id": req,
                        },
                        '"2"',
                        k,
                        uuid4(),
                    )
        self.assertEqual(
            r, api.change(self.owner, self.org.id, o.pk, b, '"1"', key, uuid4())
        )
        self.assertEqual(delta, Event.objects.count())
        o.refresh_from_db()
        self.assertIsNone(o.cancelled_at)
        self.force_constraints()

    def test_direct_db_independent_face_and_component_caps(self):
        x = self.commitment("100")
        a = self.commitment("20")
        b = self.commitment("100")
        t = self.movement("100", "operating_revenue")
        link = self.alloc(x, t, "40")
        template = S.objects.get(pk=link["settlement_id"])
        # Both amounts are identical and fit storage: only the indicated independent cap fails.
        for o, n in ((a, 30), (b, 70)):
            with self.assertRaisesMessage(
                IntegrityError, "aggregate capacity exceeded"
            ), transaction.atomic():
                copy_settlement(template, o, n).save(force_insert=True)
        self.assertEqual(S.objects.count(), 1)
        self.force_constraints()


def copy_settlement(template, o, amount):
    f = {f.attname: getattr(template, f.attname) for f in template._meta.fields}
    f.update(
        id=uuid4(),
        event_id=uuid4(),
        obligation_id=o.pk,
        native_amount=Decimal(amount),
        obligation_amount=Decimal(amount),
        created_at=timezone.now(),
        payload_digest=posting.digest([str(o.pk), amount]),
    )
    return S(**f)


class DirectConcurrentCaps(Fixture, TransactionTestCase):
    def test_repeatable_read_writers_cannot_both_spend_one_payment(self):
        # Deliberately bypass the capacity pre-check in the domain service, using real SQL-backed rows.
        # The example is limited to these test-owned records, never an external DB or account.
        t = self.movement("100", "operating_revenue")
        initial = self.commitment("100")
        first = self.alloc(initial, t, "10")
        self.unlink(initial, first)
        tmpl = S.objects.get(pk=first["settlement_id"])
        left, right = self.commitment("100"), self.commitment("100")
        gate = Barrier(2)

        def write(o):
            close_old_connections()
            try:
                with transaction.atomic():
                    with connection.cursor() as c:
                        c.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
                        c.execute(
                            "SELECT id FROM finance_obligation WHERE id=%s", [o.pk]
                        )
                        self.assertEqual(c.fetchone()[0], o.pk)
                    gate.wait(timeout=8)
                    s = copy_settlement(tmpl, o, 80)
                    s.save(force_insert=True)
                    Obligation.objects.filter(pk=o.pk).update(
                        revision=2, updated_at=s.created_at
                    )
                    Event.objects.create(
                        organization=self.org,
                        obligation=o,
                        settlement=s,
                        author=self.owner,
                        kind="attached",
                        revision=2,
                        recorded_at=s.created_at,
                        effective_on=s.business_date,
                        due_on=o.due_on,
                        request_scope=f"obl:attach:{o.pk}",
                        request_key_hash=hashlib.sha256(
                            str(s.event_id).encode()
                        ).hexdigest(),
                        event_id=s.event_id,
                        payload_digest=s.payload_digest,
                        reviewed_classification_revision=s.classification_revision,
                        reviewed_valuation_revision=s.valuation_revision,
                    )
                    base.bump(self.org)
                    base.log(
                        self.org,
                        self.owner,
                        uuid4(),
                        "settlement.linked",
                        s,
                        after={"obligation": str(o.pk), "revision": 2},
                    )
                return "committed"
            except DatabaseError as exc:
                return getattr(exc.__cause__, "sqlstate", None)
            finally:
                close_old_connections()

        with ThreadPoolExecutor(2) as pool:
            outcome = list(pool.map(write, [left, right]))
        self.assertCountEqual(outcome, ["committed", "40001"])
        self.assertEqual(
            self.active_total(left) + self.active_total(right), Decimal(80)
        )
        self.assertEqual(
            AuditLog.objects.filter(action="settlement.linked").count(), 2
        )  # original released history + winning writer
