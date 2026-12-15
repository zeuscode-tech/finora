"""Actual session, CSRF, authorization-revision and scope tests for the bank grant."""

from datetime import timedelta
from uuid import uuid4

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.db.models import F
from django.test import Client, TestCase
from django.utils import timezone

from apps.fx.models import Currency
from apps.integration.reauth import SESSION_KEY
from apps.organizations.models import Organization, OrganizationMembership


class BankingReauthentication(TestCase):
    password = "A synthetic banking test passphrase 21"

    def setUp(self):
        cache.clear()
        self.user = get_user_model().objects.create_user(
            "bank-owner@example.test", self.password, verified_at=timezone.now(),
        )
        currency, _ = Currency.objects.get_or_create(
            code="USD", defaults={"name": "US Dollar", "minor_units": 2},
        )
        # Schema constraints remain enabled; create workspaces through the real API.
        self.assertEqual(currency.code, "USD")
        self.client = self.session()
        self.first = self.organization("One")
        self.second = self.organization("Two")

    def session(self):
        client = Client(enforce_csrf_checks=True)
        client.get("/api/v1/auth/csrf")
        response = self.post(client, "/api/v1/auth/login", {"email": self.user.email, "password": self.password})
        self.assertEqual(response.status_code, 200)
        return client

    def organization(self, name):
        response = self.post(self.client, "/api/v1/organizations", {
            "name": name, "base_currency": "USD", "timezone": "UTC", "reporting_start": "2025-01-01",
        })
        self.assertEqual(response.status_code, 201)
        return response.json()["id"]

    def post(self, client, path, data, *, csrf=True, **kwargs):
        headers = {"HTTP_X_CSRFTOKEN": client.cookies["csrftoken"].value} if csrf else {}
        return client.post(path, data, content_type="application/json", **headers, **kwargs)

    def banking(self, org):
        return f"/api/v1/organizations/{org}/integrations"

    def grant(self, client, org, password=None, **kwargs):
        return self.post(client, self.banking(org) + "/reauthenticate", {
            "password": self.password if password is None else password,
        }, **kwargs)

    def sensitive(self, client, org):
        # A deliberately nonexistent connection tests authorization order, not provider I/O.
        return client.patch(
            self.banking(org) + f"/connections/{uuid4()}/schedule",
            {"enabled": True, "interval_hours": 6, "reason": "Synthetic schedule review."},
            content_type="application/json", HTTP_X_CSRFTOKEN=client.cookies["csrftoken"].value,
            HTTP_IF_MATCH='"0"', HTTP_IDEMPOTENCY_KEY=str(uuid4()),
        )

    def test_real_csrf_wrong_password_no_store_and_readable_contract(self):
        self.assertEqual(self.grant(self.client, self.first, csrf=False).status_code, 403)
        denied = self.grant(self.client, self.first, password="Wrong current password")
        self.assertEqual(denied.status_code, 403)
        self.assertNotIn(SESSION_KEY, self.client.session)
        ready = self.grant(self.client, self.first)
        self.assertEqual(ready.status_code, 200)
        self.assertEqual(set(ready.json()), {"expires_at"})
        self.assertIn("no-store", ready.headers["Cache-Control"])
        self.assertNotIn(self.password, repr(self.client.session.get(SESSION_KEY)))
        rejected = self.grant(self.client, self.first, password="wrong again")
        self.assertEqual(rejected.status_code, 403)
        self.assertNotIn(SESSION_KEY, self.client.session)

    def test_other_session_organization_expiry_and_authorization_revision(self):
        other_session = self.session()
        self.assertEqual(self.grant(self.client, self.first).status_code, 200)
        scoped = self.sensitive(self.client, self.first)
        self.assertEqual(scoped.status_code, 404, scoped.content)
        for client, org in [(other_session, self.first), (self.client, self.second)]:
            response = self.sensitive(client, org)
            self.assertEqual(response.status_code, 403)
            self.assertEqual(response.json()["code"], "bank_reauthentication_required")
        Organization.objects.filter(pk=self.first).update(authorization_revision=F("authorization_revision") + 1)
        self.assertEqual(self.sensitive(self.client, self.first).status_code, 403)
        self.assertEqual(self.grant(self.client, self.first).status_code, 200)
        saved = self.client.session
        updated = saved[SESSION_KEY]
        updated["expires_at"] = int((timezone.now() - timedelta(seconds=1)).timestamp())
        saved[SESSION_KEY] = updated
        saved.save()
        self.assertEqual(self.sensitive(self.client, self.first).status_code, 403)

    def test_no_grant_for_editor_or_nonmember(self):
        OrganizationMembership.objects.filter(organization_id=self.first, user=self.user).update(role="editor")
        self.assertEqual(self.grant(self.client, self.first).status_code, 403)
        self.assertEqual(self.grant(self.client, uuid4()).status_code, 404)
        self.assertNotIn(SESSION_KEY, self.client.session)
