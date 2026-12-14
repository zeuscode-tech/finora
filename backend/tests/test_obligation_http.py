"""Stage 05.6: validate real, session-authenticated PostgreSQL responses against OpenAPI."""

import json
from datetime import timedelta
from uuid import uuid4

from django.db import connection
from django.test import Client, TestCase
from django.test.utils import CaptureQueriesContext
from django.utils import timezone
from jsonschema import Draft202012Validator, FormatChecker, RefResolver

from apps.accounts.models import WriteReceipt
from tests.test_contract import SPEC
from tests.test_transactions import Base


class ObligationContracts(Base, TestCase):
    path = "/organizations/{orgId}/obligations"

    def setUp(self):
        super().setUp()
        self.register = self.prefix + "/obligations"
        # Standard session with *real* CSRF enforcement, not force_authenticate.
        self.client = Client(enforce_csrf_checks=True)
        self.client.force_login(self.owner)
        self.client.get("/api/v1/auth/csrf")
        self.client.defaults["HTTP_X_CSRFTOKEN"] = self.client.cookies[
            "csrftoken"
        ].value

    def check(self, method, name, response, expected):
        self.assertEqual(response.status_code, expected, response.content)
        self.assertIn("private", response.headers["Cache-Control"])
        self.assertIn("no-store", response.headers["Cache-Control"])
        rule = SPEC["paths"][self.path + name][method]["responses"][str(expected)]
        result = response.json()
        Draft202012Validator(
            rule["content"]["application/json"]["schema"],
            resolver=RefResolver.from_schema(SPEC),
            format_checker=FormatChecker(),
        ).validate(result)
        return result

    def save(self, method, suffix, body, revision=None, key=None):
        h = {"HTTP_IDEMPOTENCY_KEY": key or str(uuid4())}
        if revision is not None:
            h["HTTP_IF_MATCH"] = f'"{revision}"'
        wire = json.dumps(body)
        response = getattr(self.client, method)(
            self.register + suffix, wire, content_type="application/json", **h
        )
        if 200 <= response.status_code < 300:
            name = (
                "/{id}/settlements/{settlementId}/release"
                if suffix.endswith("/release")
                else (
                    "/{id}/settlements"
                    if suffix.endswith("/settlements")
                    else "/{id}" if suffix else ""
                )
            )
            rule = SPEC["paths"][self.path + name][method]["requestBody"]["content"][
                "application/json"
            ]["schema"]
            Draft202012Validator(
                rule,
                resolver=RefResolver.from_schema(SPEC),
                format_checker=FormatChecker(),
            ).validate(json.loads(wire))
        return response

    def new(self, **kw):
        body = (
            dict(
                direction="receivable",
                counterparty="Example counterparty",
                currency="USD",
                total_amount="120.00",
                issued_on="2024-02-01",
                due_on="2024-03-01",
                description="Synthetic commitment",
            )
            | kw
        )
        return self.check("post", "", self.save("post", "", body), 201)

    def payment(self, amount="70.00"):
        tx = self.create_tx(amount)
        self.must(self.set_class(tx, [self.component(1, amount, "operating_revenue")]))
        tx = self.client.get(self.tx + "/" + tx["id"]).json()
        return tx, {
            "transaction_id": tx["id"],
            "classification_revision": tx["current_revision"],
            "classification_component_no": 1,
            "valuation_revision": tx["valuation"]["current"]["revision"],
            "amount_native": "40.00",
            "amount_obligation_currency": "40.00",
        }

    def test_six_operations_real_schemas_etags_and_durable_replay(self):
        o = self.new()
        suffix = "/" + o["id"]
        self.assertEqual((o["status"], o["outstanding_amount"]), ("open", "120.00"))
        edit = self.check(
            "patch",
            "/{id}",
            self.save(
                "patch",
                suffix,
                {"due_on": None, "reason": "Documented due-date correction"},
                o["revision"],
            ),
            200,
        )
        self.assertIsNone(edit["due_on"])
        tx, data = self.payment()
        key = str(uuid4())
        response = self.save(
            "post", suffix + "/settlements", data, edit["revision"], key
        )
        result = self.check("post", "/{id}/settlements", response, 201)
        current, settlement = result["obligation"], result["settlement"]
        self.assertEqual(response.headers["ETag"], f'"{current["revision"]}"')
        self.assertEqual(
            (current["settled_amount"], current["outstanding_amount"]),
            ("40.00", "80.00"),
        )
        self.assertEqual(
            (settlement["source"]["id"], settlement["component_available_native"]),
            (tx["source_id"], "30.00"),
        )
        now = self.check("get", "/{id}", self.client.get(self.register + suffix), 200)
        self.assertEqual(now["settlements"], current["settlements"])
        history_url = self.register + suffix
        weak = self.client.get(
            history_url, {"known_at": current["known_at"], "as_of": "2024-04-01"}
        )
        self.check("get", "/{id}", weak, 200)
        self.assertTrue(weak["ETag"].startswith('W/"historical:'))
        from tests.test_contract import ImplementedContractTests

        tx_response = self.client.get(self.tx + "/" + tx["id"])
        tx_spec = "/organizations/{orgId}/transactions/{id}"
        ImplementedContractTests.check(self, "GET", tx_spec, tx_response, 200)
        frozen_tx = tx_response.json()
        self.assertEqual(
            frozen_tx["obligation_links_meta"], {"total": 1, "has_more": False}
        )
        self.assertIs(type(frozen_tx["obligation_links_meta"]["total"]), int)
        # The source is protected even by a partial allocation. A reviewed correction
        # returns the same authorized evidence without fabricating a second movement.
        dependency = self.post(
            self.tx + "/" + tx["id"] + "/void",
            {"reason": "Reviewed synthetic source correction"},
            rev=frozen_tx["revision"],
        )
        ImplementedContractTests.check(self, "POST", tx_spec + "/void", dependency, 409)
        self.assertEqual(
            dependency.json()["blocking_links_meta"], {"total": 1, "has_more": False}
        )
        self.assertNotIn("blocking_links_next", dependency.json())
        self.assertEqual(
            dependency.json()["blocking_links"][0]["settlement_id"], settlement["id"]
        )
        self.assertTrue(frozen_tx["obligation_protected"])
        self.assertEqual(
            frozen_tx["settlement_components"][0]["available_native"], "30.00"
        )
        self.assertEqual(frozen_tx["obligation_links"][0]["obligation_id"], o["id"])
        rel_data = {
            "classification_revision": data["classification_revision"],
            "valuation_revision": data["valuation_revision"],
            "reason": "Correction: wrong commitment",
        }
        release_url = suffix + "/settlements/" + settlement["id"] + "/release"
        freed = self.check(
            "post",
            "/{id}/settlements/{settlementId}/release",
            self.save("post", release_url, rel_data, now["revision"]),
            200,
        )
        self.assertEqual(
            (
                freed["settlement"]["state"],
                freed["obligation"]["outstanding_amount"],
                freed["settlement"]["component_available_native"],
            ),
            ("released", "120.00", "70.00"),
        )
        self.assertEqual(freed["settlement"]["release_reason"], rel_data["reason"])
        cleared = self.client.get(self.tx + "/" + tx["id"])
        ImplementedContractTests.check(self, "GET", tx_spec, cleared, 200)
        self.assertEqual(
            (
                cleared.json()["obligation_links"],
                cleared.json()["obligation_links_meta"],
            ),
            ([], {"total": 0, "has_more": False}),
        )
        corrected = self.check(
            "get", "/{id}", self.client.get(history_url, {"as_of": "2024-04-01"}), 200
        )
        before = self.check(
            "get",
            "/{id}",
            self.client.get(
                history_url, {"as_of": "2024-04-01", "known_at": current["known_at"]}
            ),
            200,
        )
        self.assertEqual(
            (before["settled_amount"], corrected["settled_amount"]), ("40.00", "0.00")
        )
        WriteReceipt.objects.update(expires_at=timezone.now() - timedelta(days=2))
        replay = self.check(
            "post",
            "/{id}/settlements",
            self.save("post", suffix + "/settlements", data, edit["revision"], key),
            201,
        )
        self.assertEqual(replay["settlement"]["id"], settlement["id"])
        self.assertEqual(replay["settlement"]["state"], "released")
        self.assertEqual(
            replay["obligation"]["revision"], freed["obligation"]["revision"]
        )
        self.assertEqual(self.balance()["net"], "70.00")

    def test_filter_date_boundaries_cancel_and_native_totals_before_page(self):
        first = self.new(due_on="2024-04-02", total_amount="13.80")
        self.new(due_on="2024-04-04", total_amount="9.20")
        self.new(due_on="2024-04-05", total_amount="999.00")
        self.new(due_on=None, currency="JPY", total_amount="2000", direction="payable")
        gone = self.new(counterparty="Excluded", total_amount="100")
        cancelled = self.check(
            "patch",
            "/{id}",
            self.save(
                "patch",
                "/" + gone["id"],
                {"status": "cancelled", "reason": "Duplicate commitment, no payment"},
                gone["revision"],
            ),
            200,
        )
        self.assertEqual(
            (
                cancelled["status"],
                cancelled["outstanding_amount"],
                cancelled["settled_amount"],
            ),
            ("cancelled", None, "0.00"),
        )
        query = {
            "limit": 1,
            "direction": "receivable",
            "search": "COUNTER",
            "currency": "USD",
            "status": "open",
            "as_of": "2024-04-06",
            "overdue": "true",
            "from": "2024-04-02",
            "to_exclusive": "2024-04-05",
        }
        with CaptureQueriesContext(connection) as count:
            page = self.check("get", "", self.client.get(self.register, query), 200)
        self.assertEqual(len(page["items"]), 1)
        self.assertEqual(
            page["totals"],
            [
                {
                    "currency": "USD",
                    "direction": "receivable",
                    "count": 2,
                    "face_amount": "23.00",
                    "settled_amount": "0.00",
                    "outstanding_amount": "23.00",
                }
            ],
        )
        # A new matching item does not shift the next page or its pinned totals.
        self.new(due_on="2024-04-03", total_amount="700")
        next_page = self.check(
            "get",
            "",
            self.client.get(
                self.register, query | {"cursor": page["meta"]["next_cursor"]}
            ),
            200,
        )
        self.assertNotEqual(next_page["items"][0]["id"], page["items"][0]["id"])
        self.assertEqual(page["meta"]["known_at"], next_page["meta"]["known_at"])
        self.assertEqual(page["totals"], next_page["totals"])
        self.assertNotIn("next_cursor", next_page["meta"])
        all_rows = self.check("get", "", self.client.get(self.register), 200)
        self.assertEqual(
            {(g["currency"], g["direction"]) for g in all_rows["totals"]},
            {("USD", "receivable"), ("JPY", "payable")},
        )
        with CaptureQueriesContext(connection) as many:
            self.check(
                "get", "", self.client.get(self.register, query | {"limit": 100}), 200
            )
        self.assertEqual(
            len(count), len(many), "Register query count must not grow per commitment"
        )
        today = self.check(
            "get",
            "/{id}",
            self.client.get(self.register + "/" + first["id"], {"as_of": "2024-04-02"}),
            200,
        )
        self.assertFalse(today["overdue"], "Due today is not overdue")

    def test_bounds_mutually_exclusive_patch_and_stale_review(self):
        one = self.new()
        suf = "/" + one["id"]
        self.check(
            "patch",
            "/{id}",
            self.save(
                "patch",
                suf,
                {"due_on": None, "status": "cancelled", "reason": "Ambiguous"},
                one["revision"],
            ),
            400,
        )
        self.check(
            "patch",
            "/{id}",
            self.save(
                "patch",
                suf,
                {"due_on": None, "reason": "Stale form"},
                one["revision"] + 1,
            ),
            412,
        )
        for query in [
            {"from": "2024-02-02", "to_exclusive": "2024-02-01"},
            {"limit": "0"},
            {"search": " "},
            {"status": "overdue"},
            {"known_at": "2024-01-01"},
            {"as_of": "2099-12-01"},
        ]:
            with self.subTest(query=query):
                self.check("get", "", self.client.get(self.register, query), 400)
        self.check(
            "get",
            "/{id}",
            self.client.get(self.register + suf, {"as_of": "2024-01-01"}),
            404,
        )
        tx, data = self.payment()
        self.check(
            "post",
            "/{id}/settlements",
            self.save(
                "post",
                suf + "/settlements",
                data | {"valuation_revision": data["valuation_revision"] + 1},
                one["revision"],
            ),
            412,
        )
        current = self.check("get", "/{id}", self.client.get(self.register + suf), 200)
        self.assertEqual(
            (current["revision"], current["settlements"]), (one["revision"], [])
        )

    def test_pinned_history_page_and_replay_of_settlement_outside_page(self):
        o = self.new()
        suffix = "/" + o["id"]
        tx, data = self.payment()
        key = str(uuid4())
        attached = self.check(
            "post",
            "/{id}/settlements",
            self.save("post", suffix + "/settlements", data, o["revision"], key),
            201,
        )
        revision = attached["obligation"]["revision"]
        for number in range(52):
            updated = self.save(
                "patch",
                suffix,
                {
                    "due_on": ("2025-02-25" if number % 2 else "2025-03-01"),
                    "reason": "Synthetic revision " + str(number),
                },
                revision,
            )
            self.assertEqual(updated.status_code, 200, updated.content)
            revision = updated.json()["revision"]
        url = self.register + suffix
        default_page = self.check("get", "/{id}", self.client.get(url), 200)
        self.assertEqual(len(default_page["history"]), 50)
        self.assertEqual(default_page["settlements"], [])
        self.assertEqual(
            [x["revision"] for x in default_page["history"]], list(range(54, 4, -1))
        )
        marker = default_page["history_meta"]["next_cursor"]
        newer = self.save(
            "patch", suffix, {"due_on": None, "reason": "After page snapshot"}, revision
        )
        self.assertEqual(newer.status_code, 200, newer.content)
        page_two = self.check(
            "get", "/{id}", self.client.get(url, {"history_cursor": marker}), 200
        )
        self.assertEqual(page_two["known_at"], default_page["known_at"])
        self.assertEqual([x["revision"] for x in page_two["history"]], [4, 3, 2, 1])
        self.assertNotIn("next_cursor", page_two["history_meta"])
        self.assertEqual(
            [x["id"] for x in page_two["settlements"]], [attached["settlement"]["id"]]
        )
        WriteReceipt.objects.update(expires_at=timezone.now() - timedelta(days=2))
        replay = self.check(
            "post",
            "/{id}/settlements",
            self.save("post", suffix + "/settlements", data, o["revision"], key),
            201,
        )
        self.assertEqual(
            (replay["settlement"]["id"], replay["settlement"]["state"]),
            (attached["settlement"]["id"], "active"),
        )
        self.assertEqual(replay["obligation"]["settlements"], [])
        self.assertEqual(replay["obligation"]["settled_amount"], "40.00")
        self.assertEqual(
            self.client.get(self.tx + "/" + tx["id"]).json()["settlement_components"][
                0
            ]["allocated_native"],
            "40.00",
        )

    def test_explicit_actual_execution_and_viewer_read_typed_responses(self):
        o = self.new(total_amount="110.00")
        eur = self.create(currency="EUR", name="Synthetic foreign currency account")
        tx = self.create_tx("100.00", account_id=eur["id"], currency="EUR")
        self.must(
            self.set_class(tx, [self.component(1, "100.00", "operating_revenue")])
        )
        source = self.client.get(self.tx + "/" + tx["id"]).json()
        body = dict(
            transaction_id=tx["id"],
            classification_revision=source["current_revision"],
            classification_component_no=1,
            valuation_revision=source["valuation"]["current"]["revision"],
            amount_native="100.00",
            amount_obligation_currency="110.00",
            actual_rate="1.10",
            execution_on=source["valuation"]["business_date"],
            execution_reason="Separately confirmed synthetic terms",
            execution_reference="DEMO-EXAMPLE-001",
        )
        self.client.force_login(self.editor)
        self.client.get("/api/v1/auth/csrf")
        self.client.defaults["HTTP_X_CSRFTOKEN"] = self.client.cookies[
            "csrftoken"
        ].value
        saved = self.check(
            "post",
            "/{id}/settlements",
            self.save("post", "/" + o["id"] + "/settlements", body, o["revision"]),
            201,
        )
        entry = saved["settlement"]
        self.assertEqual(
            (
                entry["native_currency"],
                entry["obligation_currency"],
                entry["amount_native"],
                entry["amount_obligation_currency"],
                entry["actual_rate"],
                entry["execution_kind"],
            ),
            ("EUR", "USD", "100.00", "110.00", "1.10000000000000", "user_actual"),
        )
        self.assertEqual(
            (entry["valuation"]["kind"], entry["valuation"]["base_amount"]),
            ("missing", None),
        )
        self.assertEqual(saved["obligation"]["status"], "settled")
        self.client.force_login(self.viewer)
        read = self.check(
            "get", "/{id}", self.client.get(self.register + "/" + o["id"]), 200
        )
        self.assertEqual(
            (read["outstanding_amount"], read["settlements"][0]["id"]),
            ("0.00", entry["id"]),
        )

    def test_request_money_schema_matches_exact_http_boundary(self):
        spec = SPEC["components"]["schemas"]["ObligationPositiveAmount"]
        guard = Draft202012Validator(spec)
        positive_kwargs = dict(
            direction="payable", counterparty="Synthetic supplier", currency="USD"
        )
        for invalid in [
            1,
            0.5,
            True,
            "0",
            "-1",
            "1e2",
            "1,25",
            "1.00\n",
            "10000000000000000",
        ]:
            with self.subTest(invalid=invalid):
                self.assertFalse(guard.is_valid(invalid))
                response = self.save(
                    "post", "", positive_kwargs | {"total_amount": invalid}
                )
                self.check("post", "", response, 400)
        # The generic wire shape permits up to 8 decimals; native exponent must also be checked by the server.
        self.assertTrue(guard.is_valid("1.234"))
        self.check(
            "post",
            "",
            self.save("post", "", positive_kwargs | {"total_amount": "1.234"}),
            400,
        )
