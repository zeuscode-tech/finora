"""Stage 07 provider contracts: literal synthetic source facts; no external provider traffic."""

import base64
import hashlib
import io
import json
import os
import secrets
import ssl
import tempfile
import time
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

from apps.integration.providers import ProviderError, get_provider, vault, webhooks
from apps.integration.providers.format import (
    Number,
    canonical,
    normalize,
    read_accounts,
    strict_json,
)
from apps.integration.providers.plaid import PlaidSandbox
from apps.integration.providers.transport import (
    SandboxTransport,
    retry_delay,
    status_error,
)
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature


def b64(blob):
    return base64.urlsafe_b64encode(blob).decode().rstrip("=")


def token(prefix):
    return prefix + "-sandbox-" + secrets.token_hex(16)


def key():
    return base64.b64encode(secrets.token_bytes(32)).decode()


class Isolated(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.dir = Path(temp.name)
        self.path = self.dir / "ring"
        self.ring = {"active": "v1", "keys": {"v1": key()}, "lookup": key()}
        self.write_ring()
        env = patch.dict(
            os.environ,
            {
                "FINORA_BANK_KEYRING_FILE": str(self.path),
                "FINORA_BANK_ISOLATED_TEST": "1",
                "FINORA_BANK_MODE": "synthetic_test",
                "DJANGO_SETTINGS_MODULE": "config.settings.ci",
            },
        )
        env.start()
        self.addCleanup(env.stop)

    def write_ring(self):
        self.path.write_text(json.dumps(self.ring))

    def error(self, kind, fn, *args, **kwargs):
        with self.assertRaises(ProviderError) as ex:
            fn(*args, **kwargs)
        self.assertEqual(ex.exception.kind, kind)
        return ex.exception


class ConfigurationVaultTests(Isolated):
    def test_disabled_and_nonisolated_make_no_connection(self):
        with patch("http.client.HTTPSConnection", side_effect=AssertionError):
            for env in (
                {"FINORA_BANK_MODE": "disabled"},
                {"FINORA_BANK_ISOLATED_TEST": "0"},
                {"DJANGO_SETTINGS_MODULE": "config.settings.production"},
                {"FINORA_BANK_MODE": "production"},
            ):
                with self.subTest(env=env), patch.dict(os.environ, env):
                    self.error("unavailable", get_provider, "synthetic_test")

    def test_requested_mode_never_falls_back(self):
        self.error("unavailable", get_provider, "plaid_sandbox")
        with patch.dict(
            os.environ,
            {
                "FINORA_BANK_MODE": "plaid_sandbox",
                "FINORA_PLAID_SANDBOX_SECRET_FILE": str(self.dir / "absent"),
            },
        ):
            self.error("unavailable", get_provider, "plaid_sandbox")

    def test_authenticated_context_and_random_envelopes(self):
        c = {
            "tenant": "org-a",
            "connection": "1",
            "purpose": "cursor",
            "environment": "synthetic_test",
        }
        secret = secrets.token_urlsafe(30)
        a, b = vault.seal(secret, c), vault.seal(secret, c)
        self.assertNotEqual(a, b)
        self.assertNotIn(secret, json.dumps(a))
        self.assertEqual(vault.unseal(a, c), secret)
        for k in c:
            with self.subTest(field=k):
                self.error("unavailable", vault.unseal, a, {**c, k: "another"})

    def test_rotation_reads_old_data_and_preserves_index(self):
        c = {"tenant": "a", "purpose": "external_id"}
        old = vault.seal("value", c)
        dig = vault.lookup("value", c)
        self.ring["keys"]["v2"] = key()
        self.ring["active"] = "v2"
        self.write_ring()
        self.assertEqual(vault.unseal(old, c), "value")
        self.assertEqual(vault.seal("value", c)["kid"], "v2")
        self.assertEqual(vault.lookup("value", c), dig)
        self.assertNotEqual(vault.lookup("value", {**c, "tenant": "b"}), dig)
        self.assertEqual(
            vault.lookup_many(["value", "other"], c), [dig, vault.lookup("other", c)]
        )
        del self.ring["keys"]["v1"]
        self.write_ring()
        self.error("unavailable", vault.unseal, old, c)

    def test_wrong_key_or_swapped_ciphertext_fails(self):
        c = {"tenant": "a", "purpose": "token"}
        a, b = vault.seal("one", c), vault.seal("two", c)
        self.error("unavailable", vault.unseal, {**a, "data": b["data"]}, c)
        self.ring["keys"]["v1"] = key()
        self.write_ring()
        self.error("unavailable", vault.unseal, a, c)
        self.ring["lookup"] = self.ring["keys"]["v1"]
        self.write_ring()
        self.error("unavailable", vault.seal, "one", c)


class Fixture:
    def __init__(self):
        self.replies = {}
        self.sent = []

    def post(self, path, data):
        self.sent.append((path, data))
        r = self.replies[path]
        if isinstance(r, Exception):
            raise r
        return r


class PlaidTests(Isolated):
    def setUp(self):
        super().setUp()
        self.io = Fixture()
        self.a = PlaidSandbox(_test_transport=self.io)
        self.link, self.public, self.access = (
            token(p) for p in ("link", "public", "access")
        )

    def test_fixed_transaction_scopes_and_link_expiry(self):
        self.io.replies["/link/token/create"] = {
            "link_token": self.link,
            "expiration": "2100-01-01T00:00:00Z",
        }
        c = self.a.start_consent("opaque-synthetic-user")
        self.assertEqual(c.link_token, self.link)
        self.assertEqual(self.io.sent[0][1]["products"], ["transactions"])
        self.assertNotIn(self.link, repr(c))
        self.io.replies["/link/token/create"]["expiration"] = "2001-01-01T00:00:00Z"
        self.error("revoked", self.a.start_consent, "opaque-user")

    def linkage(self, public):
        self.io.replies["/link/token/get"] = {
            "link_token": self.link,
            "link_sessions": [
                {
                    "finished_at": "2025-01-01T03:01:00Z",
                    "results": {"item_add_results": [{"public_token": public}]},
                }
            ],
        }
        self.io.replies["/item/public_token/exchange"] = {
            "access_token": self.access,
            "item_id": "fixture-item",
        }

    def test_link_session_requires_server_evidence_before_exchange(self):
        self.linkage(token("public"))
        self.error("invalid", self.a.complete_consent, self.link, self.public)
        self.assertEqual([p for p, _ in self.io.sent], ["/link/token/get"])
        self.linkage(self.public)
        grant = self.a.complete_consent(self.link, self.public)
        self.assertEqual(
            (grant.item_id, grant.access_token), ("fixture-item", self.access)
        )
        self.assertNotIn(self.access, repr(grant))

    def test_link_events_unavailable_then_published_no_double_exchange(self):
        self.io.replies["/link/token/get"] = {
            "link_token": self.link,
            "link_sessions": [],
        }
        e = self.error("transient", self.a.verify_initial, self.link, self.public)
        self.assertEqual(e.code, "link_session_evidence_pending")
        self.assertEqual([x[0] for x in self.io.sent], ["/link/token/get"])
        self.linkage(self.public)
        self.assertIsNone(self.a.verify_initial(self.link, self.public))
        self.assertEqual(
            [x[0] for x in self.io.sent], ["/link/token/get", "/link/token/get"]
        )
        self.a.exchange_verified(self.public)
        self.assertEqual(
            [x[0] for x in self.io.sent].count("/item/public_token/exchange"), 1
        )

    def update_session(self):
        session = {
            "link_session_id": "fixture-session",
            "finished_at": "2025-01-01T03:02:00Z",
            "events": [{"event_name": "HANDOFF", "timestamp": "2025-01-01T03:01:58Z"}],
        }
        self.io.replies["/link/token/get"] = {
            "link_token": self.link,
            "link_sessions": [session],
        }
        self.io.replies["/accounts/get"] = {
            "item": {"item_id": "original-item", "error": None},
            "accounts": [
                {
                    "account_id": "fixture-account",
                    "type": "depository",
                    "subtype": "checking",
                    "mask": "0001",
                    "balances": {"iso_currency_code": "USD"},
                }
            ],
        }
        return session

    def update(self):
        return self.a.complete_update(
            self.link, "fixture-session", self.access, "original-item"
        )

    def test_update_link_is_for_original_credential_not_new_products(self):
        self.io.replies["/link/token/create"] = {
            "link_token": self.link,
            "expiration": "2100-01-01T00:00:00Z",
        }
        c = self.a.start_update("opaque-subject", self.access)
        self.assertEqual(c.link_token, self.link)
        path, body = self.io.sent[0]
        self.assertEqual(path, "/link/token/create")
        self.assertEqual(body["access_token"], self.access)
        self.assertEqual(
            set(body),
            {"user", "language", "country_codes", "client_name", "access_token"},
        )

    def test_update_requires_server_success_and_original_healthy_item(self):
        self.update_session()
        accounts = self.update()
        self.assertEqual(
            [(a.external_id, a.currency) for a in accounts],
            [("fixture-account", "USD")],
        )
        self.assertEqual(
            self.io.sent,
            [
                ("/link/token/get", {"link_token": self.link}),
                ("/accounts/get", {"access_token": self.access}),
            ],
        )
        # No /item/public_token/exchange, no revoke, no issuance of a new grant.

    def test_update_refuses_other_session_or_exit_even_when_item_is_healthy(self):
        session = self.update_session()
        for edits in (
            {"link_session_id": "another-session"},
            {"on_exit": {}},
            {"exit": {"error": None}},
            {"events": [{"event_name": "EXIT", "timestamp": "2025-01-01T03:01:58Z"}]},
        ):
            with self.subTest(edits=edits), patch.dict(session, edits):
                self.error("invalid", self.update)
        self.assertTrue(all(path == "/link/token/get" for path, _ in self.io.sent))

    def test_update_missing_or_delayed_handoff_is_retryable_and_never_exchanges(self):
        session = self.update_session()
        for edits in (
            {"finished_at": None},
            {"events": []},
            {"events": [{"event_name": "OPEN"}]},
        ):
            with self.subTest(edits=edits), patch.dict(session, edits):
                e = self.error("transient", self.update)
                self.assertEqual(e.code, "link_session_evidence_pending")
        self.update()
        self.assertEqual([p for p, _ in self.io.sent].count("/accounts/get"), 1)
        self.assertNotIn("/item/public_token/exchange", [p for p, _ in self.io.sent])

    def test_update_never_grants_different_or_restricted_item(self):
        self.update_session()
        item = self.io.replies["/accounts/get"]["item"]
        with patch.dict(item, {"item_id": "different-id"}):
            self.assertEqual(
                self.error("invalid", self.update).code, "incompatible_provider_item"
            )
        with patch.dict(item, {"error": {"error_code": "ITEM_LOGIN_REQUIRED"}}):
            self.error("revoked", self.update)
        self.assertNotIn("/item/remove", [p for p, _ in self.io.sent])

    def test_update_not_yet_available_provider_read_is_not_ambiguous_exchange(self):
        self.io.replies["/link/token/get"] = ProviderError(
            "transient", "provider_rate_limited", 40
        )
        e = self.error("transient", self.update)
        self.assertEqual((e.code, e.retry_after), ("link_session_evidence_pending", 40))
        self.assertEqual(len(self.io.sent), 1)

    def test_ambiguous_exchange_not_retried_and_orphan_cleanup(self):
        self.linkage(self.public)
        self.io.replies["/item/public_token/exchange"] = ProviderError(
            "transient", "provider_transport_failure"
        )
        self.error("ambiguous", self.a.complete_consent, self.link, self.public)
        self.assertEqual(len(self.io.sent), 2)
        self.io.replies["/item/public_token/exchange"] = {"access_token": self.access}
        self.io.replies["/item/remove"] = {"request_id": "cleanup-confirmation"}
        self.error("invalid", self.a.complete_consent, self.link, self.public)
        self.assertEqual(self.io.sent[-1][0], "/item/remove")
        self.io.replies["/item/remove"] = ProviderError(
            "transient", "provider_transport_failure"
        )
        e = self.error("ambiguous", self.a.complete_consent, self.link, self.public)
        self.assertEqual(e.cleanup_token, self.access)
        self.assertNotIn(self.access, str(e))

    def test_reject_non_sandbox_tokens_before_io(self):
        self.error("invalid", self.a.list_accounts, "access-" + secrets.token_hex(16))
        self.error(
            "invalid",
            self.a.complete_consent,
            self.link,
            "wrong-" + secrets.token_hex(16),
        )
        self.assertFalse(self.io.sent)

    def test_server_accounts_no_balance_number_or_name_disclosure(self):
        rs = [
            {
                "account_id": "abc",
                "name": "private 123456789",
                "type": "depository",
                "subtype": "checking",
                "mask": "0001",
                "balances": {"iso_currency_code": "USD", "current": 123456},
            },
            {
                "account_id": "def",
                "type": "credit",
                "balances": {"iso_currency_code": "USD"},
            },
            {
                "account_id": "xyz",
                "type": "depository",
                "mask": "123456789",
                "balances": {"unofficial_currency_code": "ABC"},
            },
        ]
        self.io.replies["/accounts/get"] = {
            "accounts": rs,
            "item": {"consent_expiration_time": "2027-02-01T04:00:00Z"},
        }
        accounts = self.a.list_accounts(self.access)
        self.assertEqual([a.supported for a in accounts], [True, False, False])
        self.assertEqual(accounts[0].consent_expires_at, "2027-02-01T04:00:00Z")
        self.assertNotIn("123456789", accounts[0].label)
        self.assertIsNone(accounts[2].mask)
        self.error("ambiguous", read_accounts, [*rs, rs[0]], None)

    def row(self, amount="12.30", currency="USD", **fields):
        return {
            "account_id": "a1",
            "transaction_id": "t1",
            "amount": Number(amount),
            "iso_currency_code": currency,
            "pending": False,
            "date": "2024-02-29",
            "name": "Sample",
            **fields,
        }

    def test_description_masks_identifiers_without_affecting_amount(self):
        raw = self.row(name="Synthetic rent 123456789 4321 example@example.test")
        event = normalize(raw, "added")
        self.assertNotIn("123456789", event["description"])
        self.assertNotIn("@", event["description"])
        self.assertIn("Synthetic rent", event["description"])
        self.assertEqual(event["signed_amount"], "-12.30")

    def test_unrecognized_depository_subtype_requires_manual_alternative(self):
        for subtype in ("money market", None):
            row = {
                "account_id": "unique",
                "type": "depository",
                "subtype": subtype,
                "balances": {"iso_currency_code": "USD"},
            }
            self.assertFalse(read_accounts([row], None)[0].supported)

    def test_exact_sign_precision_date_only_and_normalized_hash(self):
        for raw, ccy, expected in [
            ("-100.00", "USD", "100.00"),
            ("30", "USD", "-30.00"),
            ("71", "JPY", "-71"),
            ("-9.125", "KWD", "9.125"),
            ("9999999999999999.99", "USD", "-9999999999999999.99"),
        ]:
            e = normalize(self.row(raw, ccy), "added")
            self.assertEqual((e["source_amount"], e["signed_amount"]), (raw, expected))
            self.assertIsNone(e["effective_timestamp"])
            self.assertIsNone(e["provider_revision"])
        self.assertEqual(
            normalize(self.row("30"), "added")["digest"],
            normalize(self.row("30.00"), "added")["digest"],
        )
        self.assertNotEqual(
            normalize(self.row("30"), "added")["digest"],
            normalize(self.row("30", transaction_id="other"), "added")["digest"],
        )

    def test_invalid_money_does_not_round_or_guess(self):
        for amount, ccy in [
            ("71.10", "JPY"),
            ("9.1256", "KWD"),
            ("12.100", "USD"),
            ("10000000000000000", "USD"),
            ("1e20", "USD"),
            ("10", "XYZ"),
        ]:
            with self.subTest(amount=amount, ccy=ccy), self.assertRaises(ProviderError):
                normalize(self.row(amount, ccy), "added")
        for v in ("12.30", 12.3, True, None):
            self.error("invalid", normalize, {**self.row(), "amount": v}, "added")
        self.error("invalid", normalize, self.row(date="2024-02-30"), "added")
        self.error(
            "invalid", normalize, self.row(datetime="2024-02-01T09:00:00"), "added"
        )
        self.assertEqual(
            normalize(self.row(datetime="2024-02-29T09:20:00-05:00"), "added")[
                "effective_timestamp"
            ],
            "2024-02-29T09:20:00-05:00",
        )

    def test_strict_json_exact_lexical_and_collision_refusal(self):
        r = strict_json(b'{"amount":9999999999999999.99,"integer":-0}', numbers=True)
        self.assertIs(type(r["amount"]), Number)
        self.assertEqual(r["amount"], "9999999999999999.99")
        self.assertEqual(r["integer"], "-0")
        for raw in (b'{"x":1,"x":2}', b'{"x":NaN}', b"[]", b'{"x":"\xff"}', b"x" * 500):
            self.error("invalid", strict_json, raw, limit=300)

    def test_pending_to_posted_and_removal_are_different_evidence(self):
        self.io.replies["/transactions/sync"] = {
            "added": [
                self.row(pending=True),
                self.row(transaction_id="final", pending_transaction_id="t1"),
            ],
            "modified": [],
            "removed": [{"account_id": "a1", "transaction_id": "t1"}],
            "has_more": False,
            "next_cursor": "fixture_c1",
        }
        p = self.a.fetch_changes(self.access, None)
        self.assertEqual([r["change"] for r in p.events], ["added", "added", "removed"])
        self.assertTrue(p.events[0]["pending"])
        self.assertEqual(p.events[1]["pending_transaction_id"], "t1")
        self.assertIsNone(p.events[2]["signed_amount"])
        self.assertIsNone(p.coverage_from)
        self.assertNotIn("cursor", self.io.sent[-1][1])

    def test_deferred_empty_history_and_size_errors_are_not_complete(self):
        r = {
            "added": [],
            "modified": [],
            "removed": [],
            "next_cursor": "",
            "has_more": False,
            "transactions_update_status": "NOT_READY",
        }
        self.io.replies["/transactions/sync"] = r
        page = self.a.fetch_changes(self.access, None)
        self.assertEqual(
            (page.events, page.update_status, page.coverage_to_exclusive),
            ((), "NOT_READY", None),
        )
        self.error("invalid", self.a.fetch_changes, self.access, "prior_cursor")
        self.error("invalid", self.a.fetch_changes, self.access, "now")
        r.update({"next_cursor": "same", "has_more": True})
        self.error("invalid", self.a.fetch_changes, self.access, "same")
        r.update({"added": [self.row(), self.row()]})
        self.error("invalid", self.a.fetch_changes, self.access, None, count=1)

    def test_error_taxonomy_and_capped_retry(self):
        self.assertEqual(
            status_error(
                400,
                {"error_code": "TRANSACTIONS_SYNC_MUTATION_DURING_PAGINATION"},
                None,
            ).kind,
            "mutation",
        )
        self.assertEqual(
            status_error(
                400, {"error_code": "TRANSACTIONS_SYNC_ITEM_LIMIT_EXCEEDED"}, None
            ).kind,
            "unsupported",
        )
        for status in (401, 403):
            self.assertEqual(status_error(status, {}, None).kind, "revoked")
        self.assertEqual(
            status_error(
                429, {"display_message": "never log provider errors"}, "9999"
            ).retry_after,
            300,
        )
        self.assertIsNone(retry_delay("not a date"))
        self.assertEqual(
            retry_delay(
                "Tue, 15 Dec 2026 12:00:42 GMT",
                datetime(2026, 12, 15, 12, tzinfo=timezone.utc),
            ),
            42,
        )

    def test_revoke_requires_provider_confirmation(self):
        self.io.replies["/item/remove"] = {}
        self.error("invalid", self.a.revoke, self.access)
        self.io.replies["/item/remove"] = {"request_id": "ack"}
        self.assertIsNone(self.a.revoke(self.access))


class WebhookTests(Isolated):
    def setUp(self):
        super().setUp()
        self.now = int(time.time())
        self.private = ec.generate_private_key(ec.SECP256R1())
        pt = self.private.public_key().public_numbers()
        self.kid = "fixture-key"
        self.jwk = {
            "alg": "ES256",
            "kty": "EC",
            "crv": "P-256",
            "kid": self.kid,
            "use": "sig",
            "created_at": Number(str(self.now - 3600)),
            "expired_at": None,
            "x": b64(pt.x.to_bytes(32)),
            "y": b64(pt.y.to_bytes(32)),
        }
        self.raw = b'{"item_id":"fixture-item","environment":"sandbox","webhook_type":"TRANSACTIONS","webhook_code":"SYNC_UPDATES_AVAILABLE"}'
        self.calls = []

    def sign(self, body=None, at=None, header=None):
        h = b64(canonical(header or {"alg": "ES256", "kid": self.kid}))
        payload = {
            "iat": self.now if at is None else at,
            "request_body_sha256": hashlib.sha256(
                self.raw if body is None else body
            ).hexdigest(),
        }
        p = b64(canonical(payload))
        r, s = decode_dss_signature(
            self.private.sign((h + "." + p).encode(), ec.ECDSA(hashes.SHA256()))
        )
        return h + "." + p + "." + b64(r.to_bytes(32) + s.to_bytes(32))

    def post(self, path, data):
        self.calls.append((path, data))
        return {"key": self.jwk}

    def verify(self, raw, token, cache=None):
        return webhooks.verify(
            raw,
            token,
            self.post,
            cache=cache or webhooks.KeyCache(),
            clock=lambda: self.now,
        )

    def test_raw_body_signature_yields_only_scoped_hint(self):
        c = webhooks.KeyCache()
        h = self.verify(self.raw, self.sign(), c)
        self.assertEqual(
            (h.item_id, h.code, h.digest),
            (
                "fixture-item",
                "SYNC_UPDATES_AVAILABLE",
                hashlib.sha256(self.raw).hexdigest(),
            ),
        )
        self.assertEqual(self.verify(self.raw, self.sign(), c).digest, h.digest)
        self.assertEqual(
            self.calls, [("/webhook_verification_key/get", {"key_id": self.kid})]
        )

    def test_raw_body_and_replay_window_require_exact_match(self):
        self.error("invalid", self.verify, self.raw + b" ", self.sign())
        self.error("invalid", self.verify, self.raw, self.sign(at=self.now - 301))
        self.error("invalid", self.verify, self.raw, self.sign(at=self.now + 5))
        self.assertFalse(self.calls)
        self.verify(self.raw, self.sign(at=self.now - 300))

    def test_key_identity_algorithm_and_expiry_are_checked(self):
        for field, value in [
            ("kty", "other"),
            ("use", "enc"),
            ("alg", "other"),
            ("kid", "different"),
            ("crv", "other"),
            ("created_at", self.now + 1),
            ("expired_at", self.now),
        ]:
            with self.subTest(field=field), patch.dict(self.jwk, {field: value}):
                self.error("invalid", self.verify, self.raw, self.sign())
        for hdr in (
            {"alg": "other", "kid": self.kid},
            {"alg": "ES256", "kid": self.kid, "jku": "not-accepted"},
        ):
            self.error("invalid", self.verify, self.raw, self.sign(header=hdr))

    def test_signature_and_environment_are_not_interchangeable(self):
        other = ec.generate_private_key(ec.SECP256R1())
        with patch.object(self, "private", other):
            self.error("invalid", self.verify, self.raw, self.sign())
        raw = self.raw.replace(b'"sandbox"', b'"synthetic_test"')
        self.error("invalid", self.verify, raw, self.sign(body=raw))
        self.error("invalid", self.verify, self.raw, "s1:1:invalid")


class TransportTests(Isolated):
    def setUp(self):
        super().setUp()
        a, b = self.dir / "client", self.dir / "sandbox"
        a.write_text(secrets.token_hex(12))
        b.write_text(secrets.token_hex(20))
        env = patch.dict(
            os.environ,
            {
                "FINORA_BANK_MODE": "plaid_sandbox",
                "FINORA_PLAID_CLIENT_ID_FILE": str(a),
                "FINORA_PLAID_SANDBOX_SECRET_FILE": str(b),
            },
        )
        env.start()
        self.addCleanup(env.stop)
        self.transport = SandboxTransport()

    def response(self, *, status=200, raw=b'{"ok":true}', headers=None):
        class Response:
            def __init__(self):
                self.status = status
                self.f = io.BytesIO(raw)

            def getheader(self, k, default=None):
                return (headers or {}).get(k, default)

            def read1(self, n):
                return self.f.read(n)

        return Response()

    def test_fixed_no_redirect_or_generic_endpoint(self):
        with patch("http.client.HTTPSConnection") as make:
            conn = make.return_value
            conn.sock = None
            conn.getresponse.return_value = self.response(
                status=302, headers={"Location": "https://example.invalid"}
            )
            self.error("unsupported", self.transport.post, "/accounts/get", {})
            make.assert_called_once()
            args, kwargs = make.call_args
            self.assertEqual(args, ("sandbox.plaid.com", 443))
            self.assertTrue(kwargs["context"].check_hostname)
            self.assertEqual(kwargs["context"].verify_mode, ssl.CERT_REQUIRED)
            self.assertEqual(conn.request.call_args.args[:2], ("POST", "/accounts/get"))
            self.error("unsupported", self.transport.post, "/transactions/refresh", {})
            self.assertEqual(make.call_count, 1)

    def test_finite_read_errors_and_redaction(self):
        from apps.integration.providers.format import MAX_BODY

        with patch("http.client.HTTPSConnection") as make:
            c = make.return_value
            c.sock = None
            for reply in (
                self.response(raw=b"x" * (MAX_BODY + 1)),
                self.response(headers={"Content-Length": str(MAX_BODY + 1)}),
                self.response(headers={"Content-Encoding": "gzip"}),
                self.response(raw=b"{"),
            ):
                c.getresponse.return_value = reply
                self.error("invalid", self.transport.post, "/accounts/get", {})
            c.getresponse.return_value = self.response(
                status=429,
                raw=b'{"error_message":"PRIVATE-TEST"}',
                headers={"Retry-After": "42"},
            )
            e = self.error("transient", self.transport.post, "/accounts/get", {})
            self.assertEqual(e.retry_after, 42)
            self.assertNotIn("PRIVATE", str(e))
            c.connect.side_effect = TimeoutError
            self.error("transient", self.transport.post, "/accounts/get", {})
            c.connect.side_effect = ssl.SSLError("test")
            self.error("unavailable", self.transport.post, "/accounts/get", {})

    def test_success_boundary_preserves_decimal_lexeme(self):
        with patch("http.client.HTTPSConnection") as make:
            c = make.return_value
            c.sock = None
            c.getresponse.return_value = self.response(
                raw=b'{"amount":9007199254740992.99}'
            )
            self.assertIs(
                type(self.transport.post("/transactions/sync", {})["amount"]), Number
            )


class SyntheticContractTests(Isolated):
    """Real Redis service used by project CI; no fake broker or network provider."""

    def setUp(self):
        super().setUp()
        self.subject = "fixture-" + secrets.token_hex(12)
        self.provider = get_provider("synthetic_test")
        self.addCleanup(self.provider.db.close)

    def open(self, subject=None):
        c = self.provider.start_consent(subject or self.subject)
        return self.provider.complete_consent(c.link_token, c.link_token)

    def test_single_use_bound_consent_and_cross_instance_revocation(self):
        c = self.provider.start_consent(self.subject)
        other = self.provider.start_consent(self.subject + "-other")
        self.error(
            "invalid", self.provider.complete_consent, c.link_token, other.link_token
        )
        g = self.provider.complete_consent(c.link_token, c.link_token)
        self.error(
            "revoked", self.provider.complete_consent, c.link_token, c.link_token
        )
        p = get_provider("synthetic_test")
        self.addCleanup(p.db.close)
        self.assertEqual(
            [a.supported for a in p.list_accounts(g.access_token)], [True, True, False]
        )
        p.revoke(g.access_token)
        self.provider.revoke(g.access_token)
        self.error("revoked", self.provider.fetch_changes, g.access_token, None)
        self.assertNotIn(g.access_token, repr(g))

    def test_initial_evidence_no_posting_and_repeatability(self):
        g = self.open()
        p = self.provider.fetch_changes(g.access_token, None, count=2)
        self.assertTrue(p.has_more)
        q = self.provider.fetch_changes(g.access_token, p.next_cursor, count=2)
        self.assertFalse(q.has_more)
        all_rows = p.events + q.events
        self.assertEqual(
            [r["signed_amount"] for r in all_rows], ["100.00", "100.00", None, "-30.00"]
        )
        self.assertEqual([r["pending"] for r in all_rows], [True, False, None, False])
        same = self.provider.fetch_changes(g.access_token, None, count=8)
        self.assertEqual(
            [r["digest"] for r in all_rows], [r["digest"] for r in same.events]
        )
        self.assertIsNone(same.coverage_from)
        self.assertEqual(
            self.provider.fetch_changes(g.access_token, q.next_cursor).events, ()
        )
        g2 = self.open()
        self.assertEqual(g.item_id, g2.item_id)
        self.error("revoked", self.provider.list_accounts, g.access_token)
        self.assertEqual(
            self.provider.fetch_changes(g2.access_token, q.next_cursor).events, ()
        )

    def test_append_mid_page_restarts_instead_of_skipping(self):
        g = self.open()
        p = self.provider.fetch_changes(g.access_token, None, count=2)
        aid = self.provider.list_accounts(g.access_token)[0].external_id
        raw = {
            "change": "modified",
            "account_id": aid,
            "transaction_id": "syn-final-100",
            "date": "2025-01-15",
            "pending": False,
            "currency": "USD",
            "amount": "-90",
            "description": "Synthetic correction",
        }
        self.assertEqual(self.provider.append_fixture(g.item_id, [raw]), 5)
        self.error(
            "mutation",
            self.provider.fetch_changes,
            g.access_token,
            p.next_cursor,
            count=2,
        )
        again = self.provider.fetch_changes(g.access_token, None, count=5)
        self.assertEqual(again.events[-1]["signed_amount"], "90.00")
        self.assertEqual(again.events[-1]["change"], "modified")
        self.assertFalse(again.has_more)

    def test_empty_fixture_cross_item_cursor_and_unknown_mapping(self):
        a = self.open("fixture-empty:" + self.subject)
        p = self.provider.fetch_changes(a.access_token, None)
        self.assertTrue(p.next_cursor)
        self.assertFalse(p.events)
        b = self.open(self.subject + "-second")
        self.error(
            "invalid", self.provider.fetch_changes, b.access_token, p.next_cursor
        )
        self.error(
            "invalid",
            self.provider.append_fixture,
            a.item_id,
            [{"transaction_id": "none", "account_id": "foreign"}],
        )

    def test_synthetic_hint_protocol_and_no_ledger_truth(self):
        g = self.open()
        raw = canonical(
            {
                "environment": "synthetic_test",
                "item_id": g.item_id,
                "webhook_type": "TRANSACTIONS",
                "webhook_code": "SYNC_UPDATES_AVAILABLE",
            }
        )
        s = self.provider.sign_fixture_hint(raw)
        self.assertEqual(self.provider.verify_webhook(raw, s).item_id, g.item_id)
        self.error("invalid", self.provider.verify_webhook, raw + b" ", s)
        self.error(
            "invalid",
            self.provider.verify_webhook,
            raw,
            self.provider.sign_fixture_hint(raw, issued_at=int(time.time()) - 301),
        )
        self.error("invalid", self.provider.verify_webhook, raw, "not-signed")
