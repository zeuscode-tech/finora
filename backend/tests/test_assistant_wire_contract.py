"""Actual session, REST schema and read-only assistant integration checks."""

import base64
import json
import os
from pathlib import Path
import secrets
from tempfile import TemporaryDirectory
from unittest.mock import patch
from uuid import uuid4

from django.test import Client, TransactionTestCase, override_settings
from jsonschema import Draft202012Validator, FormatChecker, RefResolver

from apps.accounts.models import FinancialAccount
from apps.fx.models import ExchangeRateSnapshot
from apps.ingestion.models import Transaction, TransactionSource
from apps.organizations.models import Organization
from tests.test_accounts import FinancialFixture
from tests.test_contract import SPEC


@override_settings(ASSISTANT_MODE="deterministic")
class AssistantWireContract(FinancialFixture, TransactionTestCase):
    def setUp(self):
        super().setUp()
        temp = self.enterContext(TemporaryDirectory())
        keyring = Path(temp) / "keyring.json"

        def unique():
            return base64.b64encode(secrets.token_bytes(32)).decode("ascii")

        keyring.write_text(json.dumps({"active": "local", "keys": {"local": unique()}, "lookup": unique()}))
        keyring.chmod(0o600)
        self.enterContext(patch.dict(os.environ, {
            "FINORA_ASSISTANT_MODE": "deterministic",
            "FINORA_ASSISTANT_KEYRING_FILE": str(keyring),
        }))
        self.client = Client(enforce_csrf_checks=True)
        self.client.force_login(self.owner)
        self.client.get("/api/v1/auth/csrf")
        self.url = f"/api/v1/organizations/{self.org.pk}/assistant"
        self.contract = "/organizations/{orgId}/assistant"

    def assert_response(self, response, operation, logical_path, wanted):
        self.assertEqual(response.status_code, wanted)
        spec = SPEC["paths"][self.contract + logical_path][operation]["responses"][str(wanted)]
        data = response.json() if response.content else None
        if data is not None:
            schema = spec["content"]["application/json"]["schema"]
            issues = list(Draft202012Validator(
                schema, resolver=RefResolver.from_schema(SPEC), format_checker=FormatChecker(),
            ).iter_errors(data))
            self.assertFalse(issues, [(list(i.path), i.validator) for i in issues])
        self.assertIn("no-store", response.headers.get("Cache-Control", ""))
        return data

    def post(self, path, data, *, csrf=True, key=None, match=None):
        headers = {"HTTP_IDEMPOTENCY_KEY": key or str(uuid4())}
        if csrf:
            headers["HTTP_X_CSRFTOKEN"] = self.client.cookies["csrftoken"].value
        if match is not None:
            headers["HTTP_IF_MATCH"] = match
        return self.client.post(self.url + path, data, content_type="application/json", **headers)

    def financial_state(self):
        org = Organization.objects.get(pk=self.org.pk)
        return (
            org.data_revision,
            FinancialAccount.objects.filter(organization=org).count(),
            Transaction.objects.filter(organization=org).count(),
            TransactionSource.objects.filter(organization=org).count(),
            ExchangeRateSnapshot.objects.filter(organization=org).count(),
        )

    def test_thread_private_csrf_idempotency_and_delete(self):
        baseline = self.financial_state()
        capabilities = self.assert_response(self.client.get(self.url + "/capabilities"), "get", "/capabilities", 200)
        self.assertTrue(capabilities["enabled"])
        self.assertFalse(capabilities["external_enabled"])
        self.assertEqual(capabilities["mode"], "deterministic")
        unauthorized = self.post("/threads", {}, csrf=False)
        self.assertEqual(unauthorized.status_code, 403)
        key = str(uuid4())
        a = self.assert_response(self.post("/threads", {}, key=key), "post", "/threads", 201)
        self.assertEqual(self.assert_response(self.post("/threads", {}, key=key), "post", "/threads", 200)["id"], a["id"])
        self.assertEqual(self.post("/threads", {"title": "Different fixture"}, key=key).status_code, 409)
        resource = "/threads/" + a["id"]
        path = "/threads/{threadId}"
        public = self.client.get(self.url + resource)
        self.assertEqual(self.assert_response(public, "get", path, 200)["id"], a["id"])
        foreign_actor = Client(enforce_csrf_checks=True)
        foreign_actor.force_login(self.editor)
        self.assertEqual(foreign_actor.get(self.url + resource).status_code, 404)
        foreign_missing = foreign_actor.get(self.url + "/threads")
        self.assertEqual(foreign_missing.status_code, 200)
        self.assertEqual(foreign_missing.json()["items"], [])
        self.assertEqual(self.client.get(self.url + "/threads?limit=51").status_code, 400)
        headers = {
            "HTTP_X_CSRFTOKEN": self.client.cookies["csrftoken"].value,
            "HTTP_IDEMPOTENCY_KEY": str(uuid4()),
            "HTTP_IF_MATCH": public.headers["ETag"],
        }
        removed = self.client.delete(self.url + resource, **headers)
        self.assert_response(removed, "delete", path, 204)
        self.assert_response(self.client.delete(self.url + resource, **headers), "delete", path, 204)
        self.assertIn(self.client.get(self.url + resource).status_code, {404, 410})
        self.assertEqual(baseline, self.financial_state())

    def test_job_acceptance_cancel_and_wrong_private_thread(self):
        from apps.assistant.models import AssistantJob

        before = self.financial_state()
        thread = self.assert_response(self.post("/threads", {}), "post", "/threads", 201)
        other = self.assert_response(self.post("/threads", {}), "post", "/threads", 201)
        resource = "/threads/" + thread["id"] + "/turns"
        spec = "/threads/{threadId}/turns"
        question = {"question": "What is my cash position?", "scope": {
            "from": "2024-04-01", "to_exclusive": "2024-05-01", "display": "native",
        }}
        with patch("apps.assistant.tasks.dispatch") as queued:
            key = str(uuid4())
            accepted = self.assert_response(self.post(resource, question, key=key), "post", spec, 202)
            replay = self.assert_response(self.post(resource, question, key=key), "post", spec, 200)
            self.assertEqual(accepted["id"], replay["id"])
            self.assertEqual(accepted["state"], "queued")
            self.assertIsNone(accepted.get("answer"))
            job = AssistantJob.objects.get(organization=self.org, turn_id=accepted["id"])
            self.assertEqual(queued.call_count, 1)
            self.assertEqual(tuple(str(v) for v in queued.call_args.args), (str(self.org.pk), str(job.pk)))
        tail = "/" + accepted["id"]
        self.assertEqual(self.client.get(self.url + "/threads/" + other["id"] + "/turns" + tail).status_code, 404)
        canceled = self.post(resource + tail + "/cancel", {}, match=f'"{accepted["version"]}"')
        data = self.assert_response(canceled, "post", spec + "/{turnId}/cancel", 200)
        self.assertEqual(data["state"], "canceled")
        self.assertEqual(self.client.get(self.url + resource + tail + "/evidence").status_code, 409)
        self.assertEqual(before, self.financial_state())

    def test_worker_exact_native_answer_bound_citation_and_stale_revision(self):
        from apps.assistant.models import AssistantJob
        from apps.assistant.tasks import process_assistant_job

        token = self.client.cookies["csrftoken"].value

        def create_account(overrides=None):
            data = {**self.payload, **(overrides or {})}
            r = self.client.post(self.base, data, content_type="application/json",
                                 HTTP_X_CSRFTOKEN=token, HTTP_IDEMPOTENCY_KEY=str(uuid4()))
            self.assertEqual(r.status_code, 201)
            return r.json()

        account = create_account()
        before = self.financial_state()
        caps = self.assert_response(self.client.get(self.url + "/capabilities"), "get", "/capabilities", 200)
        prompt = next(x["prompt"] for x in caps["intents"] if x["id"] == "cash_position")
        thread = self.assert_response(self.post("/threads", {}), "post", "/threads", 201)
        route = f"/threads/{thread['id']}/turns"
        wire = "/threads/{threadId}/turns"
        with patch("apps.assistant.tasks.dispatch"):
            request = self.post(route, {"guided_intent": "cash_position", "question": prompt, "scope": {
                "from": "2024-04-01", "to_exclusive": "2024-05-01", "account_id": [account["id"]], "display": "native",
            }})
        accepted = self.assert_response(request, "post", wire, 202)
        job = AssistantJob.objects.get(organization=self.org, turn_id=accepted["id"])
        process_assistant_job(str(self.org.pk), str(job.pk))
        resource = route + "/" + accepted["id"]
        actual = self.assert_response(self.client.get(self.url + resource), "get", wire + "/{turnId}", 200)
        self.assertEqual(actual["state"], "ready", actual.get("error_code"))
        self.assertEqual(actual["mode"], "deterministic")
        close = next(f for f in actual["answer"]["facts"] if f["metric"] == "closing")
        self.assertEqual((close["unit"], close["value"]), ("USD", "1000.00"))
        self.assertNotIn("reference", close)
        rr = self.client.get(self.url + resource + "/evidence", {"handle": close["handle"]})
        selected = self.assert_response(rr, "get", wire + "/{turnId}/evidence", 200)["items"]
        self.assertEqual(len(selected), 1)
        self.assertTrue(selected[0]["href"].startswith(f"/o/{self.org.pk}/"))
        self.assertEqual(before, self.financial_state())
        create_account({"name": "Synthetic later opening"})
        status_after = self.client.get(self.url + resource)
        self.assertEqual(status_after.status_code, 200)
        self.assertEqual(status_after.json()["error_code"], "REPORT_EVIDENCE_CHANGED")
        self.assertIsNone(status_after.json()["answer"])
        stale = self.client.get(self.url + resource + "/evidence", {"handle": close["handle"]})
        self.assertIn(stale.status_code, {409, 412})
