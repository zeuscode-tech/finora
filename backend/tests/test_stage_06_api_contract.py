"""Exercise real sessions, scope reads and capture against the OpenAPI contract."""
from base64 import b64encode
from os import environ, urandom
from unittest.mock import patch
from uuid import uuid4

from django.contrib.auth import get_user_model
from django.test import Client, TransactionTestCase
from django.utils import timezone
from jsonschema import Draft202012Validator, FormatChecker, RefResolver

from apps.fx.models import Currency
from .test_contract import SPEC


class ReportingContractTests(TransactionTestCase):
    def setUp(self):
        Currency.objects.create(code="USD", name="US Dollar", minor_units=2)
        self.client = Client(enforce_csrf_checks=True)
        self.client.get("/api/v1/auth/csrf")
        self.key = patch.dict(environ, {"FINORA_STATEMENT_KEY": b64encode(urandom(32)).decode()})
        self.key.start()
        self.addCleanup(self.key.stop)
        password = "Synthetic contract test passphrase 01"
        user = get_user_model().objects.create_user(email="report-contract@example.test", password=password, verified_at=timezone.now())
        login = self.post("/auth/login", {"email": user.email, "password": password})
        self.assertEqual(login.status_code, 200)
        org = self.post("/organizations", {"name": "Reporting contract", "base_currency": "USD", "timezone": "UTC", "reporting_start": "2024-01-01"})
        self.assertEqual(org.status_code, 201)
        self.base = f"/organizations/{org.json()['id']}"

    def post(self, path, body, **headers):
        return self.client.post(
            "/api/v1" + path, body, content_type="application/json",
            HTTP_X_CSRFTOKEN=self.client.cookies["csrftoken"].value,
            **headers,
        )

    def get(self, path, params=None):
        return self.client.get("/api/v1" + path, params)

    def check(self, method, path, response, status=200):
        self.assertEqual(response.status_code, status, f"{path}: HTTP {response.status_code}")
        self.assertIn("no-store", response.headers["Cache-Control"])
        schema = SPEC["paths"]["/organizations/{orgId}" + path][method]["responses"][str(status)]["content"]["application/json"]["schema"]
        errors = list(Draft202012Validator(schema, format_checker=FormatChecker(),
                      resolver=RefResolver.from_schema(SPEC)).iter_errors(response.json()))
        self.assertFalse(errors, [(e.json_path, e.validator) for e in errors])
        return response.json()

    def test_all_four_current_views_use_private_typed_contract(self):
        for route in ("/dashboard", "/reports/cash-flow", "/reports/operating-result", "/reports/obligations"):
            with self.subTest(route=route):
                response = self.get(self.base + route, {"from": "2024-01-01", "to_exclusive": "2024-02-01"})
                data = self.check("get", route, response)
                self.assertEqual(data["scope"]["currency_mode"], "native_and_base_flows")
                self.assertNotEqual(data["status"], "complete")
                self.assertEqual(data["native"], {})

    def test_view_snapshot_evidence_and_queued_export_contract(self):
        route = "/reports/cash-flow"
        data = self.check("get", route, self.get(self.base + route, {"from": "2024-01-01", "to_exclusive": "2024-02-01"}))
        body = {
            "type": "cash-flow", "query": data["query"], "report_token": data["report_token"],
            "expected_data_revision": data["scope"]["data_revision"], "expected_fingerprint": data["fingerprint"],
        }
        captured = self.check("post", "/reports/snapshots",
                              self.post(self.base + "/reports/snapshots", body, HTTP_IDEMPOTENCY_KEY=str(uuid4())), 201)
        detail = f"/reports/snapshots/{captured['id']}"
        self.check("get", "/reports/snapshots/{id}", self.get(self.base + detail))
        self.check("get", "/reports/snapshots/{id}/evidence", self.get(self.base + detail + "/evidence"))
        request = {
            "type": "cash-flow", "snapshot_id": captured["id"], "format": "csv",
            "expected_data_revision": body["expected_data_revision"], "expected_fingerprint": body["expected_fingerprint"],
            "acknowledge_incomplete": True,
        }
        response = self.post(self.base + "/reports/exports", request, HTTP_IDEMPOTENCY_KEY=str(uuid4()))
        job = self.check("post", "/reports/exports", response, 202)
        self.assertEqual(job["status"], "queued")
        self.check("get", "/reports/exports", self.get(self.base + "/reports/exports"))
        self.check("get", "/reports/exports/{id}", self.get(self.base + "/reports/exports/" + job["id"]))
