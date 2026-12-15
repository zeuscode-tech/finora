"""Cross-lane API response conformance through ordinary synthetic user workflows."""

import base64
import json
import os
from pathlib import Path
import secrets
from tempfile import TemporaryDirectory
from unittest.mock import patch
from uuid import uuid4

from django.test import TransactionTestCase, override_settings
from jsonschema import Draft202012Validator, FormatChecker, RefResolver

from apps.ingestion.models import Transaction
from apps.integration.tasks import execute
from tests.test_accounts import FinancialFixture
from tests.test_contract import SPEC


@override_settings(BANK_MODE="synthetic_test")
class BankingWireContract(FinancialFixture, TransactionTestCase):
    def setUp(self):
        super().setUp()
        folder = self.enterContext(TemporaryDirectory())
        keyring = Path(folder) / "keyring.json"

        def new_key():
            return base64.b64encode(secrets.token_bytes(32)).decode("ascii")

        keyring.write_text(json.dumps({"active": "fixture", "keys": {"fixture": new_key()}, "lookup": new_key()}))
        keyring.chmod(0o600)
        self.enterContext(patch.dict(os.environ, {
            "FINORA_BANK_MODE": "synthetic_test", "FINORA_BANK_ISOLATED_TEST": "1",
            "FINORA_BANK_KEYRING_FILE": str(keyring),
        }))
        self.enterContext(patch("apps.integration.tasks.dispatch"))
        self.bank_base = f"/api/v1/organizations/{self.org.pk}/integrations"
        self.spec = "/organizations/{orgId}/integrations"

    def response(self, method, route, spec, status, data=None, etag=None):
        if method == "GET":
            r = self.client.get(self.bank_base + route)
        else:
            hdrs = {"HTTP_IDEMPOTENCY_KEY": str(uuid4())}
            if etag is not None:
                hdrs["HTTP_IF_MATCH"] = etag
            r = self.client.post(self.bank_base + route, data, content_type="application/json",
                                 HTTP_X_CSRFTOKEN=self.client.cookies["csrftoken"].value, **hdrs)
        self.assertEqual(r.status_code, status, (spec, r.status_code, r.json().get("code")))
        body = r.json()
        definition = SPEC["paths"][self.spec + spec][method.lower()]["responses"][str(status)]
        schema = definition["content"]["application/json"]["schema"]
        # Never include secret values in a failure: only JSON-schema field paths.
        errors = list(Draft202012Validator(
            schema, resolver=RefResolver.from_schema(SPEC), format_checker=FormatChecker(),
        ).iter_errors(body))
        self.assertFalse(errors, [(list(err.path), err.validator) for err in errors])
        return body

    def test_synthetic_consent_mapping_worker_and_normalized_contracts(self):
        self.assertTrue(self.response("GET", "/capabilities", "/capabilities", 200)["available"])
        password = "Synthetic wire compatibility fixture 26"
        self.owner.set_password(password)
        self.owner.save(update_fields=["password"])
        self.client.force_login(self.owner)
        self.client.get("/api/v1/auth/csrf")
        self.response("POST", "/reauthenticate", "/reauthenticate", 200, {"password": password})
        attempt = self.response("POST", "/consent/start", "/consent/start", 201, {})
        connection = self.response("POST", "/consent/complete", "/consent/complete", 201, {
            "attempt_id": attempt["id"], "state": attempt["state"], "public_token": attempt["link_token"],
        })
        cid = "/connections/" + connection["id"]
        anchor = "/connections/{connectionId}"
        page = self.response("GET", "/connections", "/connections", 200)
        self.assertEqual(page["total"], 1)
        accounts = self.response("GET", cid + "/accounts", anchor + "/accounts", 200)
        source = next(a for a in accounts["items"] if a["supported"] and a["currency"] == "USD")
        account = self.create()
        self.response("POST", cid + "/account-mappings", anchor + "/account-mappings", 200, {
            "external_account_id": source["id"], "financial_account_id": account["id"],
            "reason": "Explicit synthetic native-currency mapping.",
        }, etag=connection["etag"])
        connection = self.response("GET", cid, anchor, 200)
        job = self.response("POST", cid + "/sync", anchor + "/sync", 202, {}, etag=connection["etag"])
        execute(str(self.org.pk), job["id"])
        job = self.response("GET", cid + "/sync-jobs/" + job["id"], anchor + "/sync-jobs/{jobId}", 200)
        self.assertEqual(job["state"], "success")
        data = self.response("GET", cid + "/inbox?limit=1", anchor + "/inbox", 200)
        self.assertGreater(data["total"], 1)
        self.assertTrue(data["next_cursor"])
        event = "/inbox/" + data["items"][0]["id"]
        event_spec = "/inbox/{eventId}"
        self.response("GET", cid + event, anchor + event_spec, 200)
        versions = self.response("GET", cid + event + "/history", anchor + event_spec + "/history", 200)
        self.assertGreaterEqual(versions["total"], 1)
        self.assertEqual(Transaction.objects.filter(organization=self.org).count(), 0)
