"""PostgreSQL-only tenant races; each worker uses its own database connection."""

import hashlib
import secrets
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from unittest import skipUnless

from django.contrib.auth import get_user_model
from django.db import close_old_connections, connection
from django.test import TransactionTestCase
from django.utils import timezone

from apps.fx.models import Currency
from apps.organizations.models import Invitation, OrganizationMembership
from apps.organizations.services import (
    accept_invite,
    create_org,
    invite,
    membership,
    mutate_member,
    revoke_invite,
    transfer_ownership,
)


@skipUnless(connection.vendor == "postgresql", "These races require PostgreSQL row locks")
class OrganizationConcurrencyTests(TransactionTestCase):
    def setUp(self):
        Currency.objects.create(code="USD", name="US Dollar", minor_units=2)
        self.password = "Safe long passphrase #927"
        self.owner = self.user("owner-race@example.test")
        self.org = create_org(self.owner, {"name": "Race", "base_currency": "USD", "timezone": "UTC", "reporting_start": "2026-01-01"}, uuid.uuid4())
        self.owner_member = OrganizationMembership.objects.get(organization=self.org, user=self.owner)

    def user(self, email):
        return get_user_model().objects.create_user(email, self.password, verified_at=timezone.now())

    def add_member(self, email, role="editor"):
        user = self.user(email)
        member = OrganizationMembership.objects.create(organization=self.org, user=user, role=role)
        return user, member

    def race(self, *operations):
        barrier = threading.Barrier(len(operations))

        def run(operation):
            close_old_connections()
            try:
                barrier.wait(timeout=15)
                operation()
                return "ok"
            except Exception as error:
                return type(error).__name__
            finally:
                connection.close()

        with ThreadPoolExecutor(max_workers=len(operations)) as executor:
            futures = [executor.submit(run, operation) for operation in operations]
            return [future.result(timeout=30) for future in futures]

    def owner_count(self):
        return OrganizationMembership.objects.filter(organization=self.org, role="owner", state="active").count()

    def test_two_owners_cannot_remove_each_other_to_zero(self):
        second, second_member = self.add_member("second-owner@example.test", "owner")
        outcomes = self.race(
            lambda: mutate_member(self.owner, self.org.id, second_member.id, revoke=True, request_id=uuid.uuid4()),
            lambda: mutate_member(second, self.org.id, self.owner_member.id, revoke=True, request_id=uuid.uuid4()),
        )
        self.assertEqual(outcomes.count("ok"), 1, outcomes)
        self.assertEqual(self.owner_count(), 1)

    def test_concurrent_owner_downgrades_preserve_last_owner(self):
        second, second_member = self.add_member("second-downgrade@example.test", "owner")
        outcomes = self.race(
            lambda: mutate_member(self.owner, self.org.id, second_member.id, role="viewer", request_id=uuid.uuid4()),
            lambda: mutate_member(second, self.org.id, self.owner_member.id, role="editor", request_id=uuid.uuid4()),
        )
        self.assertEqual(outcomes.count("ok"), 1, outcomes)
        self.assertEqual(self.owner_count(), 1)

    def test_concurrent_transfers_preserve_old_and_new_owners(self):
        _, first = self.add_member("transfer-one@example.test")
        _, second = self.add_member("transfer-two@example.test")
        outcomes = self.race(
            lambda: transfer_ownership(self.owner, self.org.id, first.id, self.password, uuid.uuid4()),
            lambda: transfer_ownership(self.owner, self.org.id, second.id, self.password, uuid.uuid4()),
        )
        self.assertEqual(outcomes, ["ok", "ok"])
        self.assertEqual(self.owner_count(), 3)
        self.owner_member.refresh_from_db()
        self.assertEqual(self.owner_member.role, "owner")

    def invitation(self, user):
        raw = secrets.token_urlsafe(32)
        entry = Invitation.objects.create(organization=self.org, email=user.email, role="editor", token_hash=hashlib.sha256(raw.encode()).hexdigest(), expires_at=timezone.now() + timedelta(hours=72), invited_by=self.owner)
        return entry, raw

    def test_same_invitation_can_be_accepted_only_once(self):
        user = self.user("accept-once@example.test")
        entry, raw = self.invitation(user)
        outcomes = self.race(
            lambda: accept_invite(user, raw, uuid.uuid4()),
            lambda: accept_invite(user, raw, uuid.uuid4()),
        )
        self.assertEqual(outcomes.count("ok"), 1, outcomes)
        entry.refresh_from_db()
        self.assertIsNotNone(entry.accepted_at)
        self.assertEqual(OrganizationMembership.objects.filter(organization=self.org, user=user, state="active").count(), 1)

    def test_concurrent_duplicate_invitations_leave_one_pending(self):
        outcomes = self.race(
            lambda: invite(self.owner, self.org.id, "same@example.test", "editor", uuid.uuid4()),
            lambda: invite(self.owner, self.org.id, "same@example.test", "viewer", uuid.uuid4()),
        )
        self.assertEqual(outcomes.count("ok"), 1, outcomes)
        self.assertEqual(Invitation.objects.filter(organization=self.org, email="same@example.test", revoked_at__isnull=True, accepted_at__isnull=True).count(), 1)

    def test_acceptance_racing_revocation_has_only_one_winner(self):
        user = self.user("accept-revoke@example.test")
        entry, raw = self.invitation(user)
        outcomes = self.race(
            lambda: accept_invite(user, raw, uuid.uuid4()),
            lambda: revoke_invite(self.owner, self.org.id, entry.id, uuid.uuid4()),
        )
        self.assertEqual(outcomes.count("ok"), 1, outcomes)
        entry.refresh_from_db()
        self.assertNotEqual(entry.accepted_at is None, entry.revoked_at is None)
        self.assertEqual(OrganizationMembership.objects.filter(organization=self.org, user=user, state="active").exists(), entry.accepted_at is not None)

    def test_revoked_member_cannot_reuse_prior_authorization(self):
        user, member = self.add_member("revoked-race@example.test", "owner")
        authorized = threading.Event()
        revoked = threading.Event()

        def stale_actor():
            close_old_connections()
            try:
                membership(user, self.org.id, owner=True)
                authorized.set()
                self.assertTrue(revoked.wait(15))
                try:
                    invite(user, self.org.id, "forbidden@example.test", "viewer", uuid.uuid4())
                except Exception:
                    return "denied"
                return "incorrectly_allowed"
            finally:
                connection.close()

        with ThreadPoolExecutor(max_workers=1) as executor:
            future = executor.submit(stale_actor)
            self.assertTrue(authorized.wait(15))
            mutate_member(self.owner, self.org.id, member.id, revoke=True, request_id=uuid.uuid4())
            revoked.set()
            self.assertEqual(future.result(timeout=30), "denied")
        self.assertFalse(Invitation.objects.filter(organization=self.org, email="forbidden@example.test").exists())
