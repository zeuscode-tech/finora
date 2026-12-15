"""Literal oracle G: deterministic advice cannot move cash or write without review."""
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from decimal import Decimal
import base64
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Barrier
from unittest.mock import patch
import uuid

from django.db import IntegrityError, close_old_connections, connection, transaction
from django.test import TestCase, TransactionTestCase, override_settings
from django.utils import timezone
from rest_framework.exceptions import NotFound, PermissionDenied, ValidationError

from apps.accounts.models import WriteReceipt
from apps.accounts.services import Conflict, Stale
from apps.finance.models import TransactionCategory, TransactionClassification
from apps.finance import services as money
from apps.fx.models import ExchangeRateSnapshot
from apps.ingestion.models import Transaction, TransactionSource
from apps.integration import rules, scheduling
from apps.integration.models import ExternalAccount, IntegrationConnection, SyncJob
from apps.integration.rule_models import ClassificationRule, ClassificationRuleVersion as Version, ClassificationSuggestion, SuggestionOutcome, BankSyncSchedule
from apps.organizations.models import OrganizationMembership
from tests.test_transactions import Base


def key():
    return str(uuid.uuid4())


class BankRuleTests(Base, TestCase):
    def setUp(self):
        super().setUp()
        self.first = TransactionCategory.objects.create(organization=self.org, kind="operating_expense", name="Office")
        self.second = TransactionCategory.objects.create(organization=self.org, kind="operating_expense", name="Other")
        self.tx_data = self.create_tx("-30.00", description="  ＯffiＣＥ   Supplies  ", counterparty="Coffee House")

    def body(self, **more):
        return {"name": "Office rule", "priority": 20, "field": "description", "operator": "contains",
                "literal": "Office", "sign": "negative", "currency": "USD", "category_id": str(self.first.pk), "reason": "Reviewed policy",
                **more}

    def rule(self, **values):
        return rules.create_rule(self.editor, self.org.pk, self.body(**values), key(), uuid.uuid4())

    def preview(self, movement=None, actor=None):
        row = movement or self.tx_data
        return rules.preview(actor or self.editor, self.org.pk, {"transaction_id": row["id"]}, f'"{row["revision"]}"', key(), uuid.uuid4())

    def decision(self, row, action="accept", actor=None, token=None):
        return rules.decide(actor or self.editor, self.org.pk, row["id"], {"decision": action, "reason": "Reviewed supporting evidence"}, '"1"', token or key(), uuid.uuid4())

    def counts(self):
        return tuple(x.objects.count() for x in (TransactionSource, Transaction, ExchangeRateSnapshot))

    def test_oracle_g_requires_explicit_human_classification_and_all_cash_facts_are_unchanged(self):
        before, before_cash = self.counts(), self.balance()
        self.assertEqual(before_cash["amount"], "970.00")
        self.assertEqual(self.preview()["state"], "no_match")
        self.rule(account_id=self.a["id"], source_kind="manual", min_amount="30.00", max_amount="30.00")
        matched = self.preview()
        self.assertEqual((matched["state"], matched["amount"], matched["category_id"]), ("suggested", "-30.00", str(self.first.pk)))
        self.assertEqual(self.preview()["id"], matched["id"])
        self.assertEqual(TransactionClassification.objects.count(), 1)
        self.assertEqual(self.counts(), before)
        receipt_key = key()
        result = self.decision(matched, token=receipt_key)
        self.assertEqual((result["state"], result["outcome"]["result_classification_revision"]), ("accepted", 2))
        self.assertEqual(self.counts(), before)
        self.assertEqual(self.balance()["amount"], before_cash["amount"])
        self.assertEqual(TransactionClassification.objects.filter(revision=2).get().category, self.first)
        WriteReceipt.objects.update(expires_at=timezone.now() - timedelta(seconds=1))
        self.assertEqual(self.decision(matched, token=receipt_key)["outcome"]["id"], result["outcome"]["id"])
        with self.assertRaises(Conflict):
            self.decision(matched)
        self.assertEqual(SuggestionOutcome.objects.count(), 1)
        self.assertEqual(TransactionClassification.objects.count(), 2)

    def test_equal_priority_conflict_blocks_money_and_reject_is_an_immutable_outcome(self):
        self.rule()
        self.rule(category_id=str(self.second.pk), name="Other candidate")
        result = self.preview()
        self.assertEqual((result["state"], result["category_id"], len(result["matches"])), ("ambiguous", None, 2))
        with self.assertRaises(Conflict):
            self.decision(result)
        self.assertEqual(self.decision(result, "reject")["state"], "rejected")
        self.assertEqual(TransactionClassification.objects.count(), 1)

    def test_matching_priority_and_same_category_rules_are_stable(self):
        self.rule(priority=30, category_id=str(self.second.pk))
        self.rule(priority=1, operator="exact", literal="OFFICE SUPPLIES")
        self.rule(priority=1, field="counterparty", operator="exact", literal="coffee HOUSE")
        row = self.preview()
        self.assertEqual(row["state"], "suggested")
        self.assertEqual(row["category_id"], str(self.first.pk))
        self.assertEqual(sorted((m["priority"], m["matched_at_priority"]) for m in row["matches"]), [(1, True), (1, True), (30, False)])
        self.assertEqual(len({m["version_id"] for m in row["matches"]}), 3)
        # No full private transaction text in the stored suggestion proof or audit metadata.
        self.assertNotIn(self.tx_data["description"], json.dumps(row["matches"]))

    def test_rule_edit_or_archive_does_not_rewrite_old_proof_and_blocks_old_approval(self):
        rule = self.rule()
        old = self.preview()
        edited = rules.update_rule(self.editor, self.org.pk, rule["id"], {"literal": "Does not match", "reason": "New policy"}, '"1"', key(), uuid.uuid4())
        self.assertEqual(edited["revision"], 2)
        with self.assertRaises(Stale):
            self.decision(old)
        self.assertEqual(self.preview()["state"], "no_match")
        self.assertEqual(rules.get_suggestion(self.viewer, self.org.pk, old["id"])["matches"][0]["rule_revision"], 1)
        archived = rules.update_rule(self.owner, self.org.pk, rule["id"], {"archived": True, "reason": "Retired"}, '"2"', key(), uuid.uuid4())
        self.assertTrue(archived["archived"])
        self.assertEqual(rules.list_versions(self.viewer, self.org.pk, rule["id"], {})["total"], 3)
        with self.assertRaises(Conflict):
            rules.update_rule(self.owner, self.org.pk, rule["id"], {"priority": 1, "reason": "Try again"}, '"3"', key(), uuid.uuid4())

    def test_archive_category_denies_accept_and_archive_rule_remains_possible(self):
        rule = self.rule()
        p = self.preview()
        money.edit_category(self.owner, self.org.pk, self.first.pk, {"name": "Office", "archived": True}, '"1"', uuid.uuid4())
        with self.assertRaises(Stale):
            self.decision(p)
        archived = rules.update_rule(self.owner, self.org.pk, rule["id"], {"archived": True, "reason": "Retired category"}, '"1"', key(), uuid.uuid4())
        self.assertTrue(archived["archived"])

    def test_partial_or_unresolved_financial_nature_cannot_be_overwritten_by_rule(self):
        self.rule()
        p = self.preview()
        moved = self.must(self.set_class(self.tx_data, [self.component(1, "-30", "transfer")]))["transaction"]
        with self.assertRaises(Stale):
            self.decision(p)
        with self.assertRaises(Conflict):
            self.preview(moved)
        m2 = self.create_tx("-30.00", description="Office shadow")
        split = self.must(self.set_class(m2, [self.component(1, "-10", "loan_principal"), self.component(2, "-20", "unclassified")]))["transaction"]
        with self.assertRaises(Conflict):
            self.preview(split)

    def test_predicates_bound_precision_and_cannot_point_to_foreign_nonoperating_or_wrong_sign(self):
        foreign = TransactionCategory.objects.create(organization=self.org2, kind="operating_expense", name="Wrong tenant")
        loan = TransactionCategory.objects.create(organization=self.org, kind="loan_principal", name="Principal")
        for values in ({"category_id": str(foreign.pk)}, {"category_id": str(loan.pk)}, {"sign": "positive"}, {"max_amount": "4.001"}, {"min_amount": 30}, {"min_amount": "3", "max_amount": "1"}, {"operator": "regex"}, {"literal": "x" * 101}, {"source_kind": "guess"}, {"priority": False}):
            with self.subTest(values=values), self.assertRaises(ValidationError):
                self.rule(**values)
        self.rule(min_amount="30.01")
        self.rule(field="counterparty", operator="exact", literal="coff")
        self.rule(source_kind="provider")
        self.assertEqual(self.preview()["state"], "no_match")

    def test_role_and_tenant_checked_including_replayed_intents(self):
        r = self.rule()
        p = self.preview()
        with self.assertRaises(PermissionDenied):
            self.decision(p, actor=self.viewer)
        with self.assertRaises(PermissionDenied):
            self.preview(actor=self.viewer)
        with self.assertRaises(NotFound):
            rules.get_rule(self.other, self.org2.pk, r["id"])
        with self.assertRaises(NotFound):
            rules.get_suggestion(self.other, self.org2.pk, p["id"])
        token = key()
        self.decision(p, "reject", token=token)
        OrganizationMembership.objects.filter(user=self.editor, organization=self.org).update(role="viewer")
        with self.assertRaises(PermissionDenied):
            self.decision(p, "reject", token=token)
        self.assertEqual(SuggestionOutcome.objects.count(), 1)

    def test_fx_resolution_changes_public_revision_without_changing_posting_and_invalidates_suggestion(self):
        from apps.fx import services as fx
        eur=self.create(currency="EUR",opening_balance="100",name="Synthetic euro account")
        tx=self.create_tx("-30.00",currency="EUR",account_id=eur["id"],description="Office paper")
        self.rule(currency="EUR")
        proposal=self.preview(tx)
        self.assertEqual((proposal["state"],proposal["amount"],proposal["currency"]),("suggested","-30.00","EUR"))
        self.assertEqual(tx["valuation"]["status"],"FX_MISSING")
        fx.correct(self.owner,self.org.pk,{"transaction_id":tx["id"],"reason":"Checked synthetic evidence","rate":"1.20","rate_on":tx["valuation"]["business_date"]},key(),tx["valuation"]["etag"],uuid.uuid4(),manual=True)
        with self.assertRaises(Stale): self.decision(proposal)
        refreshed=self.client.get(self.tx+"/"+tx["id"]).json()
        self.assertGreater(refreshed["revision"],tx["revision"])
        self.assertEqual(refreshed["current_revision"],tx["current_revision"])
        next_proposal=self.preview(refreshed)
        self.assertNotEqual(proposal["id"],next_proposal["id"])
        self.assertEqual(self.decision(next_proposal)["state"],"accepted")
        self.assertEqual(self.balance(eur["id"])["amount"],"70.00")

    def test_native_range_does_not_round_or_mix_account_precision(self):
        jpy=self.create(currency="JPY",opening_balance="100",name="Synthetic yen account")
        kwd=self.create(currency="KWD",opening_balance="100",name="Synthetic dinar account")
        for currency,raw in (("JPY","30.0"),("KWD","30.0001")):
            with self.assertRaises(ValidationError): self.rule(currency=currency,max_amount=raw)
        with self.assertRaises(ValidationError): self.rule(currency="JPY",account_id=kwd["id"])
        self.rule(currency="JPY",min_amount="30",account_id=jpy["id"])
        self.rule(currency="KWD",min_amount="30.001",max_amount="30.001",account_id=kwd["id"])
        t=self.create_tx("-30.001",currency="KWD",account_id=kwd["id"],description="Office")
        self.assertEqual((self.preview(t)["state"],self.preview(t)["amount"]),("suggested","-30.001"))
        other=self.create_tx("-30.000",currency="KWD",account_id=kwd["id"],description="Office")
        self.assertEqual(self.preview(other)["state"],"no_match")

    def test_permanent_rule_create_intent_does_not_duplicate_after_http_expiry(self):
        token = key()
        created = rules.create_rule(self.owner, self.org.pk, self.body(), token, uuid.uuid4())
        WriteReceipt.objects.update(expires_at=timezone.now() - timedelta(days=1))
        self.assertEqual(rules.create_rule(self.owner, self.org.pk, self.body(), token, uuid.uuid4())["id"], created["id"])
        with self.assertRaises(Conflict):
            rules.create_rule(self.owner, self.org.pk, self.body(priority=3), token, uuid.uuid4())
        self.assertEqual(ClassificationRule.objects.count(), 1)

    def test_pinned_keyset_freezes_versions_and_binds_actor_and_filter(self):
        older = self.rule()
        self.rule(name="Second")
        page = rules.list_rules(self.viewer, self.org.pk, {"limit": "1"})
        self.assertEqual((page["total"], len(page["items"])), (2, 1))
        rules.update_rule(self.editor, self.org.pk, older["id"], {"name": "Changed", "reason": "Rename"}, '"1"', key(), uuid.uuid4())
        continuation = {"limit": "1", "cursor": page["next_cursor"]}
        second = rules.list_rules(self.viewer, self.org.pk, continuation)
        self.assertEqual((second["items"][0]["revision"], second["items"][0]["name"]), (1, older["name"]))
        for actor, params in ((self.owner, continuation), (self.viewer, continuation | {"archived": "false"})):
            with self.assertRaises(ValidationError):
                rules.list_rules(actor, self.org.pk, params)

    def test_database_prevents_evidence_mutation_and_scope_mismatch(self):
        r = self.rule(); p = self.preview()
        self.decision(p, "reject")
        for queryset, values in ((Version.objects.filter(rule_id=r["id"]), {"name": "Other"}),
                                 (ClassificationSuggestion.objects.all(), {"amount": Decimal("1")}),
                                 (SuggestionOutcome.objects.all(), {"reason": "different"})):
            with self.assertRaises(IntegrityError), transaction.atomic():
                queryset.update(**values)
        with self.assertRaises(IntegrityError), transaction.atomic():
            ClassificationRule.objects.filter(pk=r["id"]).update(organization=self.org2, revision=2)


@override_settings(BANK_MODE="synthetic_test")
class BankScheduleTests(Base, TestCase):
    def setUp(self):
        super().setUp()
        from apps.integration.providers.vault import seal
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        ring = Path(self.tmp.name) / "ephemeral"
        ring.write_text(json.dumps({"active": "v1", "keys": {"v1": base64.b64encode(os.urandom(32)).decode()}, "lookup": base64.b64encode(os.urandom(32)).decode()}))
        guard = patch.dict(os.environ, {"FINORA_BANK_MODE": "synthetic_test", "FINORA_BANK_KEYRING_FILE": str(ring), "FINORA_BANK_ISOLATED_TEST": "1", "DJANGO_SETTINGS_MODULE": "config.settings.ci"})
        guard.start()
        self.addCleanup(guard.stop)
        self.conn = IntegrationConnection.objects.create(organization=self.org, provider_mode="synthetic_test", authorized_by=self.owner, item_digest="a"*64,
            item_envelope=seal("synthetic-schedule-item", {"org":str(self.org.pk),"purpose":"schedule-fixture"}))
        self.ext = ExternalAccount.objects.create(organization=self.org, connection=self.conn, identity_digest="e"*64,
            identity_envelope=seal("synthetic-external-account", {"org":str(self.org.pk),"purpose":"external-fixture"}), label="Synthetic cash", account_kind="depository", currency="USD", supported=True, financial_account_id=self.a["id"])

    def policy(self, *, enabled=True, interval=6, etag='"0"', user=None, token=None):
        return scheduling.configure(user or self.owner, self.org.pk, self.conn.pk, {"enabled": enabled, "interval_hours":interval, "reason":"Explicit synthetic polling policy"}, etag, token or key(), uuid.uuid4())

    def test_default_manual_owner_only_bounded_interval_no_immediate_job(self):
        self.assertEqual(scheduling.read(self.viewer,self.org.pk,self.conn.pk)["revision"],0)
        with self.assertRaises(PermissionDenied):
            self.policy(user=self.editor)
        with self.assertRaises(ValidationError):
            self.policy(interval=1)
        now = timezone.now()
        policy = self.policy()
        self.assertEqual(scheduling.poll_due(), {"queued":0,"paused":0,"deferred":0,"not_due":0})
        due = BankSyncSchedule.objects.get().next_due_at
        self.assertGreaterEqual(due,now+timedelta(hours=6))
        self.assertLess(due,now+timedelta(hours=6, minutes=16))
        self.assertTrue(policy["enabled"])
        self.assertEqual(SyncJob.objects.count(),0)

    def test_disabled_runtime_and_revoked_consent_cannot_look_enabled_on_replay(self):
        token=key()
        self.policy(token=token)
        with patch.dict(os.environ,{"FINORA_BANK_MODE":"disabled"}):
            self.assertFalse(scheduling.read(self.viewer,self.org.pk,self.conn.pk)["enabled"])
            self.assertEqual(self.policy(token=token)["paused_reason"], "provider_mode_disabled")
        IntegrationConnection.objects.filter(pk=self.conn.pk).update(state="revoked", generation=2)
        self.assertEqual(self.policy(token=token)["paused_reason"], "connection_unavailable")
        self.assertEqual(SyncJob.objects.count(),0)

    def test_atomic_tick_pauses_on_revoked_authorizer_or_scope_and_queues_nothing(self):
        self.policy()
        due = BankSyncSchedule.objects.get().next_due_at
        OrganizationMembership.objects.filter(user=self.owner,organization=self.org).update(role="editor")
        result=scheduling.poll_due(now=due)
        self.assertEqual((result["queued"],result["paused"]),(0,1))
        row=BankSyncSchedule.objects.get()
        self.assertEqual((row.enabled,row.revision,row.next_due_at,row.paused_reason),(False,2,None,"owner_authorization_required"))
        self.assertFalse(SyncJob.objects.exists())
        self.assertEqual(scheduling.poll_due()["paused"],0)

    def test_claim_authority_checks_current_scope_policy_actor_and_key(self):
        self.policy()
        p=BankSyncSchedule.objects.get()
        due=p.next_due_at.isoformat()
        j=SyncJob(organization=self.org, connection=self.conn,origin="schedule",actor=self.owner,generation=self.conn.generation,scope_revision=self.conn.scope_revision,
            intent={"policy_id":str(p.pk),"policy_revision":1,"scheduled_for":due},request_key=uuid.uuid5(p.pk,f"scheduled:1:{due}"))
        scheduling.validate_scheduled_job(self.org,self.conn,j)
        j.actor=self.editor
        with self.assertRaises(PermissionDenied): scheduling.validate_scheduled_job(self.org,self.conn,j)
        j.actor=self.owner; j.request_key=uuid.uuid4()
        with self.assertRaises(PermissionDenied): scheduling.validate_scheduled_job(self.org,self.conn,j)
        j.request_key=uuid.uuid5(p.pk,f"scheduled:1:{due}")
        self.policy(enabled=False,etag='"1"')
        with self.assertRaises(PermissionDenied): scheduling.validate_scheduled_job(self.org,self.conn,j)

    def test_valid_due_poll_enqueues_one_durable_owner_policy_intent_without_moving_cash(self):
        from apps.integration import sync
        self.policy()
        due=BankSyncSchedule.objects.get().next_due_at
        before=(Transaction.objects.count(), TransactionSource.objects.count(), self.balance()["amount"])
        self.assertEqual(scheduling.poll_due(now=due)["queued"],1)
        self.assertEqual(scheduling.poll_due(now=due)["queued"],0)
        j=SyncJob.objects.get()
        self.assertEqual((j.origin,j.actor_id,j.state,j.intent["scheduled_for"]),("schedule",self.owner.pk,"queued",due.isoformat()))
        self.assertEqual((Transaction.objects.count(),TransactionSource.objects.count(),self.balance()["amount"]),before)
        self.assertEqual(scheduling.read(self.viewer,self.org.pk,self.conn.pk)["last_dispatch"],"queued")
        self.policy(enabled=False,etag='"1"')
        self.assertIsNone(sync.claim(self.org.pk,j.pk))
        j.refresh_from_db()
        self.assertEqual((j.state,j.attempts),("stale",0))

    def test_claim_invalidated_by_permission_revision_and_no_blind_policy_replay(self):
        token=key()
        self.policy(token=token)
        self.org.authorization_revision += 1
        self.org.save(update_fields=["authorization_revision"])
        with self.assertRaises(PermissionDenied):
            scheduling.configure(self.owner,self.org.pk,self.conn.pk,{"enabled":False,"reason":"Disable"},'"1"',key(),uuid.uuid4(),expected_authorization_revision=0)
        self.assertEqual(self.policy(token=token)["paused_reason"],"workspace_authority_changed")
        self.assertEqual(SyncJob.objects.count(),0)

    def test_database_rejects_history_free_policy_authorization_and_shortened_poll_interval(self):
        self.policy()
        p=BankSyncSchedule.objects.get()
        with self.assertRaises(IntegrityError), transaction.atomic():
            BankSyncSchedule.objects.filter(pk=p.pk).update(interval_hours=24)
        with self.assertRaises(IntegrityError), transaction.atomic():
            BankSyncSchedule.objects.filter(pk=p.pk).update(next_due_at=timezone.now()-timedelta(hours=6))
        with self.assertRaises(IntegrityError), transaction.atomic():
            BankSyncSchedule.objects.filter(pk=p.pk).update(revision=2,interval_hours=24,last_key_hash="b"*64)
            with connection.cursor() as cur:
                cur.execute("SET CONSTRAINTS b07_poll_evidence IMMEDIATE")

    def test_multiple_current_owners_can_authorize_a_separate_poll_policy(self):
        OrganizationMembership.objects.filter(user=self.editor,organization=self.org).update(role="owner")
        self.policy(user=self.editor)
        due=BankSyncSchedule.objects.get().next_due_at
        self.assertEqual(scheduling.poll_due(now=due)["queued"],1)
        self.assertEqual(SyncJob.objects.get().actor_id,self.editor.pk)
        self.assertEqual(IntegrationConnection.objects.get().authorized_by_id,self.owner.pk)

    def test_http_schedule_uses_recent_organization_bound_password_and_quoted_etag(self):
        path=f"/api/v1/organizations/{self.org.pk}/integrations/connections/{self.conn.pk}/schedule"
        root=f"/api/v1/organizations/{self.org.pk}/integrations"
        initial=self.client.get(path)
        self.assertEqual((initial.status_code,initial["ETag"],initial.json()["enabled"]),(200,'"0"',False))
        raw={"enabled":True,"interval_hours":12,"reason":"Owner approval"}
        def save(rev):
            return self.client.patch(path,raw,content_type="application/json",HTTP_IF_MATCH=f'"{rev}"',HTTP_IDEMPOTENCY_KEY=key())
        self.assertEqual(save(0).status_code,403)
        pw=uuid.uuid4().hex
        self.owner.set_password(pw); self.owner.save(update_fields=["password"])
        self.client.force_login(self.owner)
        self.assertEqual(self.client.post(root+"/reauthenticate",{"password":pw},content_type="application/json").status_code,200)
        resp=save(0)
        self.assertEqual((resp.status_code,resp["ETag"],resp.json()["interval_hours"]),(200,'"1"',12))
        self.assertEqual(save(0).status_code,412)
        self.assertNotIn(pw,str(resp.content))
        self.client.force_login(self.editor)
        self.assertEqual(save(1).status_code,403)
        self.assertEqual(self.client.get(path)["ETag"],'"1"')


class BankRuleHttpTests(Base, TestCase):
    def test_real_http_review_versions_paging_and_read_only_actor(self):
        auto=f"/api/v1/organizations/{self.org.pk}/automation"
        collection=auto+"/rules"
        category=TransactionCategory.objects.create(organization=self.org,kind="operating_expense",name="Office")
        t=self.create_tx("-30",description="Office paper")
        data={"name":"Paper", "priority":10,"field":"description","operator":"contains","literal":"Office","sign":"negative","currency":"USD","category_id":str(category.pk),"reason":"Explicit office rule"}
        def post(url,body,rev=None):
            h={"HTTP_IDEMPOTENCY_KEY":key()}
            if rev is not None: h["HTTP_IF_MATCH"]=f'"{rev}"'
            return self.client.post(url,body,content_type="application/json",**h)
        created=post(collection,data)
        self.assertEqual((created.status_code,created["ETag"]),(201,'"1"'))
        rule=collection+"/"+created.json()["id"]
        self.assertIn("no-store",self.client.get(rule)["Cache-Control"])
        self.assertEqual(self.client.get(collection).json()["total"],1)
        changed=self.client.patch(rule,{"priority":5,"reason":"Review high priority"},content_type="application/json",HTTP_IDEMPOTENCY_KEY=key(),HTTP_IF_MATCH='"1"')
        self.assertEqual((changed.status_code,changed["ETag"]),(200,'"2"'))
        self.assertEqual(self.client.get(rule+"/versions",{"limit":1}).json()["total"],2)
        suggestions=auto+"/suggestions"
        p=post(suggestions+"/preview",{"transaction_id":t["id"]},t["revision"])
        self.assertEqual((p.status_code,p.json()["state"],p["ETag"]),(200,"suggested",'"1"'))
        loc=suggestions+"/"+p.json()["id"]
        self.assertEqual(self.client.get(suggestions,{"transaction_id":t["id"]}).json()["total"],1)
        self.assertEqual(self.client.get(loc).json()["matches"][0]["rule_revision"],2)
        self.client.force_login(self.viewer)
        self.assertEqual(self.client.get(rule).status_code,200)
        self.assertEqual(post(collection,data).status_code,403)
        self.assertEqual(post(loc+"/decision",{"decision":"accept","reason":"Not allowed"},1).status_code,403)
        self.client.force_login(self.editor)
        final=post(loc+"/decision",{"decision":"accept","reason":"Checked office invoice"},1)
        self.assertEqual((final.status_code,final.json()["state"],final["ETag"]),(200,"accepted",'"2"'))
        self.assertEqual(self.balance()["amount"],"970.00")
        self.client.force_login(self.other)
        self.assertEqual(self.client.get(loc).status_code,404)
        self.assertEqual(self.client.get(loc.replace(str(self.org.pk),str(self.org2.pk))).status_code,404)

class BankRuleRaceTests(Base, TransactionTestCase):
    def test_two_independent_reviewers_have_one_permanent_outcome(self):
        tx=self.create_tx("-30",description="Office")
        category=TransactionCategory.objects.create(organization=self.org,kind="operating_expense",name="Office")
        rules.create_rule(self.owner,self.org.pk,{"name":"Office","priority":2,"field":"description","operator":"exact","literal":"Office","sign":"negative","currency":"USD","category_id":str(category.pk),"reason":"Cash classification"},key(),uuid.uuid4())
        p=rules.preview(self.editor,self.org.pk,{"transaction_id":tx["id"]},'"1"',key(),uuid.uuid4())
        gate=Barrier(2)
        def review(actor, choice):
            close_old_connections()
            try:
                gate.wait(timeout=10)
                result=rules.decide(actor,self.org.pk,p["id"],{"decision":choice,"reason":"Human review"},'"1"',key(),uuid.uuid4())
                return result["state"]
            except Conflict:
                return "conflict"
            finally:
                close_old_connections()
        with ThreadPoolExecutor(max_workers=2) as pool:
            futures=[pool.submit(review,self.owner,"accept"),pool.submit(review,self.editor,"reject")]
            states=[f.result(timeout=20) for f in futures]
        self.assertEqual(states.count("conflict"),1)
        self.assertEqual(SuggestionOutcome.objects.count(),1)
        self.assertEqual((Transaction.objects.count(),TransactionSource.objects.count(),ExchangeRateSnapshot.objects.count()),(1,1,1))
        self.assertEqual(TransactionClassification.objects.count(),2 if "accepted" in states else 1)
        self.assertEqual(self.balance()["amount"],"970.00")
