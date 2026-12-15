"""Stage 05.7: real session requests against PostgreSQL, not mock financial responses."""

import re
from datetime import timedelta
from uuid import uuid4

from django.db import connection
from django.test import Client, SimpleTestCase, TestCase, TransactionTestCase
from django.test.utils import CaptureQueriesContext
from django.utils import timezone
from jsonschema import Draft202012Validator, FormatChecker, RefResolver

from apps.accounts.models import AccountBalanceSnapshot, WriteReceipt
from apps.finance.models import Reconciliation
from apps.ingestion.models import Transaction
from apps.organizations.models import OrganizationMembership
from tests.test_contract import SPEC
from tests.test_transactions import Base

BASE = "/organizations/{orgId}/reconciliations"
CLAIM = {
    "reason": "Synthetic bank closing, independently read at the stated boundary",
    "boundary_claim": "before_exclusive_end",
}


def validate(rule, value):
    checker = Draft202012Validator(
        rule["content"]["application/json"]["schema"],
        resolver=RefResolver.from_schema(SPEC),
        format_checker=FormatChecker(),
    )
    for error in checker.iter_errors(value):
        # Do not put financial bodies, cursors or keys in test logs.
        raise AssertionError(f"Schema mismatch at {error.json_path}: {error.validator}")


def validate_response(method, route, response, expected):
    assert response.status_code == expected, (
        method,
        route,
        expected,
        response.status_code,
        response.json().get("code"),
    )
    assert "private" in response.headers["Cache-Control"]
    assert "no-store" in response.headers["Cache-Control"]
    operation = SPEC["paths"][BASE + route][method]
    rule = operation["responses"][str(expected)]
    result = response.json()
    validate(rule, result)
    if "ETag" in rule.get("headers", {}):
        assert response.headers["ETag"] == f'"{result["fingerprint"]}"'
    return result


class Requests:
    def login_as(self, actor):
        self.client = Client(enforce_csrf_checks=True)
        self.client.force_login(actor)
        self.client.get("/api/v1/auth/csrf")
        self.client.defaults["HTTP_X_CSRFTOKEN"] = self.client.cookies[
            "csrftoken"
        ].value
        self.assertIn(
            SPEC["components"]["securitySchemes"]["sessionCookie"]["name"],
            self.client.cookies,
        )

    def scope_for(self, account):
        self.register = self.base.rsplit("/", 1)[0] + "/reconciliations"
        self.scope = {
            "account_id": account["id"],
            "period_start": "2024-04-01",
            "period_end": "2024-05-01",
        }

    def read(self, route="", *, pk="", params=None, code=200):
        path = self.register + route.replace("{id}", pk)
        return validate_response(
            "get", route, self.client.get(path, params or {}), code
        )

    def submit(self, route, body, fingerprint, *, pk="", key=None, code=201):
        headers = {"HTTP_IDEMPOTENCY_KEY": key or str(uuid4())}
        if fingerprint is not None:
            headers["HTTP_IF_MATCH"] = f'"{fingerprint}"'
        if 200 <= code < 300:
            validate(SPEC["paths"][BASE + route]["post"]["requestBody"], body)
        path = self.register + route.replace("{id}", pk)
        response = self.client.post(
            path, body, content_type="application/json", **headers
        )
        return validate_response("post", route, response, code)

    def calculate(self, **scope):
        return self.read("/preview", params=self.scope | scope)

    def coverage_for(self, **scope):
        return self.read("/coverage", params=self.scope | scope)

    def record(self, value=None, **extra):
        body = self.scope | {"observed_closing": value}
        if value is not None or "snapshot_id" in extra:
            body.update(CLAIM)
        return self.submit("", body | extra, self.calculate()["fingerprint"])


class ReconciliationHTTP(Requests, Base, TestCase):
    def setUp(self):
        super().setUp()
        self.login_as(self.owner)
        self.scope_for(self.a)
        self.manual = self.scope | {
            "source_type": "manual",
            "source_reference": "Synthetic book 2024-04",
            "reason": "Reviewed each day including days without activity",
        }

    def test_record_observation_review_and_replay_all_eight_live_contracts(self):
        # Exercise ordinary login, including post-login CSRF rotation.
        self.client.logout()
        password = uuid4().hex
        self.owner.set_password(password)
        self.owner.save(update_fields=["password"])
        self.client.get("/api/v1/auth/csrf")
        self.client.defaults["HTTP_X_CSRFTOKEN"] = self.client.cookies[
            "csrftoken"
        ].value
        session = self.client.post(
            "/api/v1/auth/login",
            {"email": self.owner.email, "password": password},
            content_type="application/json",
        )
        self.assertEqual(session.status_code, 200)
        self.client.defaults["HTTP_X_CSRFTOKEN"] = self.client.cookies[
            "csrftoken"
        ].value
        self.create_tx("200.00")
        self.create_tx("-80.00", effective_at="2024-04-30T23:59:59.999999Z")
        snapshot = self.must(
            self.observe(
                self.a["id"], amount="1120.00", as_of="2024-04-30T23:59:59.999999Z"
            )
        )
        before = self.calculate()
        self.assertEqual(before["snapshot_candidates"][0]["id"], snapshot["id"])
        self.assertEqual(
            [
                before[k]
                for k in ("opening", "inflows", "outflows", "net", "expected_closing")
            ],
            ["1000.00", "200.00", "80.00", "120.00", "1120.00"],
        )
        self.assertEqual(self.read()["items"], [])
        self.assertEqual(self.coverage_for()["state"], "not_assessed")
        self.assertFalse(Reconciliation.objects.exists())
        self.assertEqual(AccountBalanceSnapshot.objects.count(), 1)
        self.login_as(self.editor)
        scope_hash = self.coverage_for()["fingerprint"]
        declaration = self.submit("/coverage", self.manual, scope_hash)
        coverage = self.coverage_for()
        self.assertEqual(coverage["state"], "attested")
        self.assertEqual(coverage["declarations"][0]["id"], declaration["id"])
        body = (
            self.scope
            | CLAIM
            | {"observed_closing": None, "snapshot_id": snapshot["id"]}
        )
        self.submit("", body, before["fingerprint"], code=412)
        current = self.calculate()
        key = str(uuid4())
        first = self.submit("", body, current["fingerprint"], key=key)
        self.assertEqual(
            (first["status"], first["arithmetic"], first["variance"]),
            ("incomplete", "matched", "0.00"),
        )
        self.assertFalse(first["reviewed"])
        loaded = self.read("/{id}", pk=first["id"])
        self.assertEqual(loaded["fingerprint"], first["fingerprint"])
        review_body = {"reason": "Both receipts checked against synthetic records"}
        review_key = str(uuid4())
        reviewed = self.submit(
            "/{id}/review",
            review_body,
            loaded["fingerprint"],
            pk=first["id"],
            key=review_key,
        )
        self.assertNotEqual(reviewed["id"], first["id"])
        self.assertEqual(reviewed["previous_id"], first["id"])
        self.assertEqual(
            (reviewed["reviewed"], reviewed["state"]), (True, "reconciled")
        )
        self.assertFalse(reviewed["stale"])
        self.assertEqual(self.read()["items"][0]["id"], reviewed["id"])
        evidence = self.read(
            "/{id}/evidence", pk=reviewed["id"], params={"kind": "posting"}
        )
        self.assertEqual(evidence["meta"]["total"], 2)
        self.assertEqual({e["amount"] for e in evidence["items"]}, {"200.00", "-80.00"})
        self.assertEqual(evidence["meta"]["fingerprint"], reviewed["fingerprint"])
        WriteReceipt.objects.update(expires_at=timezone.now() - timedelta(days=2))
        replay = self.submit("", body, current["fingerprint"], key=key)
        self.assertEqual(replay["id"], first["id"])
        self.assertTrue(replay["stale"])
        again = self.submit(
            "/{id}/review",
            review_body,
            loaded["fingerprint"],
            pk=first["id"],
            key=review_key,
        )
        self.assertEqual(again["id"], reviewed["id"])
        self.submit(
            "",
            body | {"reason": "Different claim"},
            current["fingerprint"],
            key=key,
            code=409,
        )
        self.assertEqual(Reconciliation.objects.count(), 2)
        self.assertEqual(AccountBalanceSnapshot.objects.count(), 1)
        self.assertEqual(Transaction.objects.count(), 2)
        self.assertEqual(self.balance()["amount"], "1120.00")

    def test_explicit_missing_zero_and_observation_correction_keep_original(self):
        missing = self.record()
        self.assertEqual(missing["arithmetic"], "unknown")
        for key in ("observed_closing", "variance", "snapshot_id"):
            self.assertIsNone(missing[key])
        self.assertEqual(missing["state"], "incomplete")
        self.assertFalse(AccountBalanceSnapshot.objects.exists())
        zero = self.record("0.00")
        self.assertEqual(
            (zero["variance"], zero["state"]), ("-1000.00", "unreconciled")
        )
        one_cent = self.record("999.99", corrects_snapshot_id=zero["snapshot_id"])
        self.assertEqual(
            (one_cent["variance"], one_cent["arithmetic"]), ("-0.01", "variance")
        )
        corrected = self.record("1000.00", corrects_snapshot_id=one_cent["snapshot_id"])
        self.assertEqual(
            (corrected["status"], corrected["arithmetic"]), ("incomplete", "matched")
        )
        self.assertEqual(corrected["coverage"], "not_assessed")
        self.assertEqual(corrected["previous_id"], one_cent["id"])
        original = self.read("/{id}", pk=zero["id"])
        self.assertEqual(
            (original["observed_closing"], original["variance"]), ("0.00", "-1000.00")
        )
        self.assertTrue(original["stale"])
        self.assertEqual(
            self.calculate()["snapshot_candidates"][0]["id"], corrected["snapshot_id"]
        )
        self.assertEqual(AccountBalanceSnapshot.objects.count(), 3)
        history = self.client.get(self.base + "/" + self.a["id"] + "/balance-snapshots")
        self.assertEqual(history.status_code, 200)
        validate(
            SPEC["paths"]["/organizations/{orgId}/accounts/{id}/balance-snapshots"][
                "get"
            ]["responses"]["200"],
            history.json(),
        )
        self.assertEqual(
            {e["version"]: e["amount"] for e in history.json()["items"]},
            {1: "0.00", 2: "999.99", 3: "1000.00"},
        )
        self.assertFalse(Transaction.objects.exists())

    def test_frozen_history_keysets_evidence_revisions_and_query_count(self):
        for i in range(3):
            self.create_tx(str(i + 1))
        old = self.record()
        new = self.record()
        newest = self.record()
        params = {
            "account_id": self.a["id"],
            "from": "2024-04-01",
            "to_exclusive": "2024-04-02",
            "limit": 1,
        }
        with CaptureQueriesContext(connection) as small:
            start = self.read(params=params)
        with CaptureQueriesContext(connection) as large:
            all_items = self.read(params=params | {"limit": 50})
        self.assertEqual(
            len(small), len(large), "History must not read dependencies per check"
        )
        self.assertEqual(
            [x["id"] for x in all_items["items"]], [newest["id"], new["id"], old["id"]]
        )
        self.assertNotIn("coverage_summary", start["items"][0])
        marker = start["meta"]["next_cursor"]
        q = params | {"cursor": marker}
        self.assertEqual(self.read(params=q)["items"][0]["id"], new["id"])
        self.read(params=q | {"limit": 2}, code=400)
        self.read(params=q | {"to_exclusive": "2024-05-01"}, code=400)
        self.assertFalse(self.read(params={"to_exclusive": "2024-04-01"})["items"])
        evidence_path = "/{id}/evidence"
        f = {"limit": 1, "kind": "posting"}
        page = self.read(evidence_path, pk=old["id"], params=f)
        self.assertEqual(page["meta"]["total"], 3)
        next_q = f | {"cursor": page["meta"]["next_cursor"]}
        next_page = self.read(evidence_path, pk=old["id"], params=next_q)
        self.assertLess(page["items"][0]["position"], next_page["items"][0]["position"])
        self.read(evidence_path, pk=new["id"], params=next_q, code=400)
        self.read(
            evidence_path, pk=old["id"], params=next_q | {"kind": "coverage"}, code=400
        )
        self.login_as(self.viewer)
        self.read(evidence_path, pk=old["id"], params=next_q, code=400)
        self.login_as(self.owner)
        self.create_tx("2.00")
        self.assertEqual(self.read(params=q, code=412)["code"], "stale_cursor")
        stale = self.read(evidence_path, pk=old["id"], params=next_q, code=412)
        self.assertEqual(stale["code"], "stale_cursor")
        restart = self.read(evidence_path, pk=old["id"], params=f)
        self.assertEqual(restart["items"], page["items"])
        self.assertEqual(restart["meta"]["fingerprint"], page["meta"]["fingerprint"])
        self.assertEqual(
            self.read("/{id}", pk=old["id"])["expected_closing"], "1006.00"
        )
        self.assertEqual(self.calculate()["expected_closing"], "1008.00")

    def test_relationship_chunks_are_scoped_and_survive_a_later_unmatch(self):
        # Both legs reference postings, but only the selected account's two
        # outgoing postings belong to this check. Event pins never add cash.
        bank = self.create(name="Synthetic destination", opening_balance="0")
        transfers = {}
        for value in ("50", "60"):
            source = self.create_tx("-" + value)
            destination = self.create_tx(value, account_id=bank["id"])
            for txn in (source, destination):
                self.must(
                    self.set_class(txn, [self.component(1, txn["amount"], "transfer")])
                )
            link = self.must(
                self.post(
                    self.prefix + "/transfers",
                    {
                        "from_transaction_id": source["id"],
                        "to_transaction_id": destination["id"],
                    },
                )
            )
            transfers[source["id"]] = link["id"]
        check = self.record("890.00")
        self.assertEqual((check["posting_count"], check["outflows"]), (2, "110.00"))
        path = "/{id}/evidence"
        filters = {"kind": "relationship", "limit": 1}
        first = self.read(path, pk=check["id"], params=filters)
        self.assertEqual(first["meta"]["total"], 2)
        query = filters | {"cursor": first["meta"]["next_cursor"]}
        self.read(path, pk=check["id"], params=query | {"kind": "posting"}, code=400)
        last = self.read(path, pk=check["id"], params=query)
        items = first["items"] + last["items"]
        self.assertEqual({i["transaction_id"] for i in items}, set(transfers))
        self.assertNotIn("next_cursor", last["meta"])
        for item in items:
            self.assertIsNone(item["amount"])
            self.assertEqual(
                item["details"]["events"],
                [
                    {
                        "id": transfers[item["transaction_id"]],
                        "revision": 1,
                        "kind": "transfer",
                        "state": "matched",
                    }
                ],
            )
        self.must(
            self.client.delete(
                self.prefix + "/transfers/" + next(iter(transfers.values())),
                {"reason": "Synthetic rematching required"},
                content_type="application/json",
                HTTP_IDEMPOTENCY_KEY=str(uuid4()),
                HTTP_IF_MATCH='"1"',
            ),
            200,
        )
        self.read(path, pk=check["id"], params=query, code=412)
        history = self.read(path, pk=check["id"], params={"kind": "relationship"})
        self.assertEqual(history["items"], items)
        detail = self.read("/{id}", pk=check["id"])
        self.assertTrue(detail["report_stale"])
        self.assertEqual(
            (detail["expected_closing"], self.balance()["amount"]), ("890.00", "890.00")
        )

    def test_scope_roles_csrf_revoked_replay_and_archived_history(self):
        self.login_as(self.editor)
        editor_client = self.client
        fp = self.calculate()["fingerprint"]
        body = self.scope | {"observed_closing": None}
        key = str(uuid4())
        csrf = self.client.defaults.pop("HTTP_X_CSRFTOKEN")
        self.submit("", body, fp, key=key, code=403)
        self.client.defaults["HTTP_X_CSRFTOKEN"] = csrf
        saved = self.submit("", body, fp, key=key)
        self.login_as(self.viewer)
        self.assertEqual(self.read("/{id}", pk=saved["id"])["id"], saved["id"])
        self.read("/{id}/evidence", pk=saved["id"])
        self.submit("", body, self.calculate()["fingerprint"], code=403)
        self.submit(
            "/coverage", self.manual, self.coverage_for()["fingerprint"], code=403
        )
        self.submit(
            "/{id}/review",
            {"reason": "Documented check"},
            saved["fingerprint"],
            pk=saved["id"],
            code=403,
        )
        self.login_as(self.other)
        self.read(code=404)
        self.register = f"/api/v1/organizations/{self.org2.pk}/reconciliations"
        self.read("/{id}", pk=saved["id"], code=404)
        self.read("/{id}/evidence", pk=saved["id"], code=404)
        self.read("/coverage", params=self.scope, code=404)
        self.read("/preview", params=self.scope, code=404)
        self.read(params={"account_id": self.a["id"]}, code=404)
        self.scope_for(self.a)
        self.login_as(self.owner)
        current = self.client.get(self.base + "/" + self.a["id"]).json()
        self.must(
            self.patch(self.a["id"], {"state": "archived"}, rev=current["revision"]),
            200,
        )
        self.login_as(self.viewer)
        self.assertEqual(
            self.read(params={"account_id": self.a["id"]})["items"][0]["id"],
            saved["id"],
        )
        self.read("/{id}", pk=saved["id"])
        self.read("/{id}/evidence", pk=saved["id"])
        self.login_as(self.owner)
        member = OrganizationMembership.objects.get(
            organization=self.org, user=self.editor
        )
        revoked = self.client.patch(
            f"{self.prefix}/memberships/{member.pk}",
            {"revoke": True},
            content_type="application/json",
        )
        self.assertEqual(revoked.status_code, 200)
        self.client = editor_client
        self.read("/{id}", pk=saved["id"], code=404)
        self.submit("", body, fp, key=key, code=404)
        self.assertEqual(Reconciliation.objects.count(), 1)

    def test_scope_corrections_are_versioned_and_never_automatic_adjustments(self):
        first_fp = self.coverage_for()["fingerprint"]
        key = str(uuid4())
        first = self.submit("/coverage", self.manual, first_fp, key=key)
        replacement = self.manual | {
            "supersedes_id": first["id"],
            "reason": "Attestation review repeated",
        }
        self.submit("/coverage", replacement, first_fp, code=412)
        new = self.submit("/coverage", replacement, self.coverage_for()["fingerprint"])
        self.assertNotEqual(new["id"], first["id"])
        WriteReceipt.objects.update(expires_at=timezone.now() - timedelta(days=2))
        replay = self.submit("/coverage", self.manual, first_fp, key=key)
        self.assertEqual(replay["id"], first["id"])
        current = self.coverage_for()
        self.assertEqual([r["id"] for r in current["declarations"]], [new["id"]])
        self.submit(
            "/coverage",
            replacement
            | {
                "supersedes_id": new["id"],
                "withdrawal": True,
                "reason": "Reference is not valid for the designated month",
            },
            current["fingerprint"],
        )
        self.assertNotEqual(self.coverage_for()["state"], "attested")
        self.assertFalse(Transaction.objects.exists())

    def test_exact_money_shape_unsupported_inputs_and_half_open_scope(self):
        self.create_tx("5", effective_at="2024-04-01T00:00:00Z")
        self.create_tx("-1", effective_at="2024-05-01T00:00:00Z")
        preview = self.calculate()
        self.assertEqual(preview["expected_closing"], "1005.00")
        explicit = self.calculate(
            period_start="2024-04-01T06:00:00+06:00", period_end="2024-05-01T00:00:00Z"
        )
        self.assertEqual(explicit["expected_closing"], "1005.00")
        self.assertEqual(
            self.calculate(
                period_start="2024-05-01",
                period_end="2024-05-02",
            )["expected_closing"],
            "1004.00",
        )
        for params in (
            {"limit": "0"},
            {"limit": "51"},
            {"unknown": "x"},
            {"from": "2024-04-01", "to_exclusive": "2024-04-01"},
            {"account_id": [self.a["id"], self.a["id"]]},
        ):
            self.read(params=params, code=400)
        self.read(
            "/preview", params=self.scope | {"period_end": "2024-04-01"}, code=400
        )
        self.read("/coverage", params=self.scope | {"limit": 51}, code=400)
        body = self.scope | CLAIM | {"observed_closing": "1005.00"}
        self.submit("", body, None, code=412)
        self.submit(
            "", body | {"expected_closing": "1005.00"}, preview["fingerprint"], code=400
        )
        self.submit(
            "",
            self.scope | {"observed_closing": "1005.00"},
            preview["fingerprint"],
            code=400,
        )
        for invalid in [True, 0, "1.001", "1e3", "0.00\n", "10000000000000000"]:
            self.submit(
                "",
                body | {"observed_closing": invalid},
                preview["fingerprint"],
                code=400,
            )
        self.assertFalse(Reconciliation.objects.exists())
        self.assertFalse(AccountBalanceSnapshot.objects.exists())


class StatementHTTP(Requests, TransactionTestCase):
    def test_real_statement_outcomes_and_disposition_match_published_schemas(self):
        # Use 05.5's synthetic input and transport fixture, not another financial
        # implementation. Actual parsing, worker commands, PostgreSQL and HTTP;
        # only queue dispatch and object transport are local test doubles here.
        # Live encrypted MinIO + Celery are independently gated by browser CI.
        from tests.test_statement_import import StatementFlows

        fixture = StatementFlows()
        fixture.client = Client()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        batch = fixture.post_rows(fixture.preview())
        self.base = fixture.base
        self.scope_for(fixture.account)
        self.login_as(fixture.owner)
        scope = self.coverage_for()
        self.assertEqual(scope["state"], "partial")
        source = scope["sources"][0]
        self.assertEqual(
            (
                source["batch_id"],
                source["posted"],
                source["skipped"],
                source["invalid"],
            ),
            (str(batch.pk), 7, 1, 1),
        )
        matched = self.record("1255.00")
        self.assertEqual(
            (matched["variance"], matched["status"]), ("0.00", "incomplete")
        )
        assessed = self.coverage_for()
        self.submit(
            "/coverage",
            self.scope
            | {
                "source_type": "statement",
                "source_reference": "Synthetic statement from the imported monthly batch",
                "batch_id": str(batch.pk),
                "reason": "Confirmed complete dates and all known movements",
                "nonmovement_reason": "Synthetic invalid line H was deliberately included as a nonmovement",
            },
            assessed["fingerprint"],
        )
        self.assertEqual(self.coverage_for()["state"], "attested")
        split = {"period_start": "2024-04-01T06:00:00Z"}
        sliced = self.coverage_for(**split)
        self.assertEqual(sliced["state"], "partial")
        self.assertIn("DATE_ONLY_BOUNDARY", sliced["reason_codes"])
        self.assertIn("DATE_ONLY_BOUNDARY", self.calculate(**split)["report_reasons"])
        fresh = self.record(snapshot_id=matched["snapshot_id"])
        self.assertEqual((fresh["coverage"], fresh["reviewed"]), ("attested", False))
        # File retention can change without a financial revision. The register
        # conservatively requests detail, which rechecks current availability.
        self.assertTrue(self.read()["items"][0]["stale"])
        self.assertFalse(self.read("/{id}", pk=fresh["id"])["stale"])
        history = self.read("/{id}/evidence", pk=fresh["id"])["items"]
        self.assertEqual(sum(e["kind"] == "posting" for e in history), 7)
        self.assertIn("statement", [e["details"].get("kind") for e in history])
        self.assertEqual(fixture.balance()["amount"], "1255.00")


class ContractInventory(SimpleTestCase):
    def test_route_inventory_and_explicitly_deferred_public_operations(self):
        # Compare live Django methods, not a counter that includes metadata such
        # as the two 'servers' entries on the health paths.
        from config.urls import urlpatterns

        verbs = {"get", "post", "put", "patch", "delete"}
        declared = {
            (method, re.sub(r"\{[^}]+\}", "{}", path))
            for path, entry in SPEC["paths"].items()
            for method in verbs.intersection(entry)
        }
        from django.urls.resolvers import URLResolver

        def routes(patterns, prefix=""):
            for pattern in patterns:
                route = prefix + str(pattern.pattern)
                if isinstance(pattern, URLResolver):
                    yield from routes(pattern.url_patterns, route)
                else:
                    yield route, pattern.callback

        implemented = set()
        for raw_route, callback in routes(urlpatterns):
            path = "/" + raw_route.removeprefix("api/v1/")
            route = re.sub(r"<[^>]+>", "{}", path)
            view = getattr(callback, "cls", None)
            methods = {v for v in verbs if hasattr(view, v)} if view else {"get"}
            implemented.update((m, route) for m in methods)
        self.assertEqual(implemented - declared, set())
        # Stage 06 intentionally closes the six previously planned entries;
        # only the unrelated deletion-request remains deferred.
        self.assertEqual(declared - implemented, {("post", "/organizations/{}/deletion-request")})
        # Stage 09 adds exactly seven billing paths/operations; keep the
        # inherited route inventory and its deferred account deletion check.
        self.assertEqual((len(SPEC["paths"]), len(declared), len(implemented)), (111, 140, 139))
