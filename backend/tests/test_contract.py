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
