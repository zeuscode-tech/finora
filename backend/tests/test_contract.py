"""Verify actual foundation HTTP responses against the approved OpenAPI schemas."""

import json
import re
from pathlib import Path

import yaml
from django.contrib.auth import get_user_model
from django.core import mail
from django.test import Client, TransactionTestCase
from django.utils import timezone
from jsonschema import Draft202012Validator, FormatChecker, RefResolver

from apps.fx.models import Currency


SPEC = yaml.safe_load((Path(__file__).resolve().parents[2] / "docs/architecture/10_API_Specification.yaml").read_text())


class ImplementedContractTests(TransactionTestCase):
    def setUp(self):
        Currency.objects.create(code="USD", name="US Dollar", minor_units=2)
        self.client = Client(enforce_csrf_checks=True)
        self.client.get("/api/v1/auth/csrf")
        self.password = "Safe long passphrase #927"

    def call(self, method, path, data=None, *, client=None):
        client = client or self.client
        headers = {"HTTP_X_CSRFTOKEN": client.cookies["csrftoken"].value} if data is not None else {}
        response = getattr(client, method.lower())("/api/v1" + path, data, content_type="application/json", **headers) if data is not None else getattr(client, method.lower())("/api/v1" + path, **headers)
        return response

    def check(self, method, spec_path, response, expected):
        self.assertEqual(response.status_code, expected, response.content)
        operation = SPEC["paths"][spec_path][method.lower()]
        self.assertIn(str(expected), operation["responses"], spec_path)
        content = operation["responses"][str(expected)].get("content")
        if not content:
            self.assertFalse(response.content)
            return
        schema = content["application/json"]["schema"]
        validator = Draft202012Validator(schema, resolver=RefResolver.from_schema(SPEC), format_checker=FormatChecker())
        validator.validate(response.json())

    def test_identity_profile_and_error_contracts(self):
        self.check("GET", "/auth/csrf", self.call("GET", "/auth/csrf"), 200)
        registration = self.call("POST", "/auth/register", {"email":"contract@example.test","password":self.password})
        self.check("POST", "/auth/register", registration, 201)
        token = re.search(r"token=([^\s]+)", mail.outbox[-1].body).group(1)
        self.check("POST", "/auth/verify-email", self.call("POST", "/auth/verify-email", {"token":token}), 200)
        self.check("POST", "/auth/login", self.call("POST", "/auth/login", {"email":"contract@example.test","password":self.password}), 200)
        self.check("GET", "/me", self.call("GET", "/me"), 200)
        self.check("PATCH", "/me", self.call("PATCH", "/me", {"locale":"ru","timezone":"Asia/Bishkek"}), 200)
        self.check("GET", "/auth/me", self.call("GET", "/auth/me"), 200)
        self.check("POST", "/auth/logout", self.call("POST", "/auth/logout", {}), 200)
        denied = self.call("POST", "/auth/login", {"email":"contract@example.test","password":"wrong"})
        self.check("POST", "/auth/login", denied, 400)

    def test_organization_membership_invite_and_audit_contracts(self):
        owner = get_user_model().objects.create_user("owner-contract@example.test", self.password, verified_at=timezone.now())
        recipient = get_user_model().objects.create_user("recipient-contract@example.test", self.password, verified_at=timezone.now())
        self.check("POST", "/auth/login", self.call("POST", "/auth/login", {"email":owner.email,"password":self.password}), 200)
        created = self.call("POST", "/organizations", {"name":"Contract Co","base_currency":"USD","timezone":"UTC","reporting_start":"2026-01-01"})
        self.check("POST", "/organizations", created, 201)
        oid = created.json()["id"]
        self.check("GET", "/organizations", self.call("GET", "/organizations"), 200)
        self.check("GET", "/organizations/{orgId}", self.call("GET", f"/organizations/{oid}"), 200)
        self.check("PATCH", "/organizations/{orgId}", self.call("PATCH", f"/organizations/{oid}", {"name":"Contract Updated"}), 200)
        self.check("GET", "/organizations/{orgId}/settings", self.call("GET", f"/organizations/{oid}/settings"), 200)
        self.check("GET", "/organizations/{orgId}/my-membership", self.call("GET", f"/organizations/{oid}/my-membership"), 200)
        self.check("GET", "/organizations/{orgId}/memberships", self.call("GET", f"/organizations/{oid}/memberships"), 200)
        invited = self.call("POST", f"/organizations/{oid}/invitations", {"email":recipient.email,"role":"editor"})
        self.check("POST", "/organizations/{orgId}/invitations", invited, 201)
        token = re.search(r"token=([^\s]+)", mail.outbox[-1].body).group(1)
        self.check("GET", "/organizations/{orgId}/invitations", self.call("GET", f"/organizations/{oid}/invitations"), 200)
        other = Client(enforce_csrf_checks=True)
        other.get("/api/v1/auth/csrf")
        self.check("POST", "/auth/login", self.call("POST", "/auth/login", {"email":recipient.email,"password":self.password}, client=other), 200)
        self.check("POST", "/invitations/accept", self.call("POST", "/invitations/accept", {"token":token}, client=other), 201)
        self.check("GET", "/organizations/{orgId}/audit-events", self.call("GET", f"/organizations/{oid}/audit-events"), 200)
        self.check("GET", "/organizations", self.call("GET", "/organizations", client=other), 200)

    def test_remaining_foundation_mutation_and_health_contracts(self):
        self.check("GET", "/health/live", self.client.get("/health/live"), 200)
        self.check("GET", "/health/ready", self.client.get("/health/ready"), 200)
        email = "remaining-contract@example.test"
        self.check("POST", "/auth/register", self.call("POST", "/auth/register", {"email": email, "password": self.password}), 201)
        self.check("POST", "/auth/verify-email/resend", self.call("POST", "/auth/verify-email/resend", {"email": email}), 200)
        verify_token = re.search(r"token=([^\s]+)", mail.outbox[-1].body).group(1)
        self.check("POST", "/auth/verify-email", self.call("POST", "/auth/verify-email", {"token": verify_token}), 200)
        self.check("POST", "/auth/password/request", self.call("POST", "/auth/password/request", {"email": email}), 200)
        reset_token = re.search(r"token=([^\s]+)", mail.outbox[-1].body).group(1)
        self.check("POST", "/auth/password/reset", self.call("POST", "/auth/password/reset", {"token": reset_token, "new_password": "Another safe passphrase #927"}), 200)
        self.check("POST", "/auth/login", self.call("POST", "/auth/login", {"email": email, "password": "Another safe passphrase #927"}), 200)
        created = self.call("POST", "/organizations", {"name": "More Contract", "base_currency": "USD", "timezone": "UTC", "reporting_start": "2026-01-01"})
        self.check("POST", "/organizations", created, 201)
        oid = created.json()["id"]
        self.check("PATCH", "/organizations/{orgId}/settings", self.call("PATCH", f"/organizations/{oid}/settings", {"name": "Updated Contract"}), 200)
        editor = get_user_model().objects.create_user("editor-remaining@example.test", self.password, verified_at=timezone.now())
        revoked = self.call("POST", f"/organizations/{oid}/invitations", {"email": "revoke-remaining@example.test", "role": "viewer"})
        self.check("POST", "/organizations/{orgId}/invitations", revoked, 201)
        self.check("DELETE", "/organizations/{orgId}/invitations/{id}", self.call("DELETE", f"/organizations/{oid}/invitations/{revoked.json()['id']}", {}), 204)
        invited = self.call("POST", f"/organizations/{oid}/invitations", {"email": editor.email, "role": "editor"})
        self.check("POST", "/organizations/{orgId}/invitations", invited, 201)
        token = re.search(r"token=([^\s]+)", mail.outbox[-1].body).group(1)
        other = Client(enforce_csrf_checks=True)
        other.get("/api/v1/auth/csrf")
        self.check("POST", "/auth/login", self.call("POST", "/auth/login", {"email": editor.email, "password": self.password}, client=other), 200)
        accepted = self.call("POST", "/invitations/accept", {"token": token}, client=other)
        self.check("POST", "/invitations/accept", accepted, 201)
        member_id = accepted.json()["id"]
        self.check("PATCH", "/organizations/{orgId}/memberships/{id}", self.call("PATCH", f"/organizations/{oid}/memberships/{member_id}", {"role": "viewer"}), 200)
        self.check("POST", "/organizations/{orgId}/ownership-transfer", self.call("POST", f"/organizations/{oid}/ownership-transfer", {"target_membership_id": member_id, "password": "Another safe passphrase #927", "confirmation": "TRANSFER"}), 200)
