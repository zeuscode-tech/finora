"""Control-plane acceptance on PostgreSQL and isolated synthetic provider Redis.

No real credentials, network provider or money. Only dispatch timing / injected faults
are controlled here. The hosted Compose job separately drives independent worker + Beat.
"""
import base64
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
import json
import os
import secrets
import tempfile
from unittest.mock import patch
from uuid import uuid4

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.db import IntegrityError, close_old_connections, connection as db, transaction
from django.test import Client, TransactionTestCase, override_settings
from django.utils import timezone

from apps.accounts.models import FinancialAccount
from apps.ingestion.models import Transaction
from apps.integration import lifecycle, sync, tasks
from apps.integration.common import ctx
from apps.integration.models import (BankMutation,CleanupCredential,ConnectionCredential,ConsentAttempt,
    ExternalAccount,IntegrationConnection,SyncJob,SyncPage,SyncRound,WebhookReceipt)
from apps.integration.providers import ProviderError, get_provider
from apps.integration.providers.synthetic import Synthetic
from apps.organizations.models import OrganizationMembership
from tests.test_accounts import FinancialFixture


@override_settings(BANK_MODE="synthetic_test")
class BankingLifecycle(FinancialFixture,TransactionTestCase):
    def setUp(self):
        super().setUp()
        cache.clear()
        tmp=tempfile.TemporaryDirectory();self.addCleanup(tmp.cleanup)
        def private_key():return base64.b64encode(secrets.token_bytes(32)).decode()
        fp=tmp.name+"/ring"
        with open(fp,"x") as stream:json.dump({"active":"ephemeral","keys":{"ephemeral":private_key()},"lookup":private_key()},stream)
        self.enterContext(patch.dict(os.environ,{"FINORA_BANK_MODE":"synthetic_test","FINORA_BANK_ISOLATED_TEST":"1","FINORA_BANK_KEYRING_FILE":fp}))
        self.wake=self.enterContext(patch.object(tasks,"dispatch"))
        self.cleanup_wake=self.enterContext(patch.object(tasks,"dispatch_cleanup"))
        self.password=secrets.token_urlsafe(28);self.owner.set_password(self.password);self.owner.save()
        self.client.force_login(self.owner)
        self.root=f"/api/v1/organizations/{self.org.pk}/integrations/"
        self.post("reauthenticate",{"password":self.password},200)

    def post(self,path,data,status,*,etag=None,key=None,client=None):
        opts={"HTTP_IDEMPOTENCY_KEY":str(key or uuid4())}
        if etag is not None:opts["HTTP_IF_MATCH"]=etag
        r=(client or self.client).post(self.root+path,data,content_type="application/json",**opts)
        # No secret in assertion/log even if the desired status fails.
        self.assertEqual(r.status_code,status,(path,r.status_code,r.json().get("code")))
        return r.json()

    def begin(self,**data):
        return self.post("consent/start",data,201)
    def approve(self,a,key=None):
        return self.post("consent/complete",self.reply(a),201,key=key)
    def reply(self,a):
        return {"attempt_id":a["id"],"state":a["state"],"public_token":a["link_token"]}
    def connect(self,**data):
        return self.approve(self.begin(**data))
    def map(self,c):
        account=self.create()
        a=ExternalAccount.objects.get(connection_id=c["id"],account_kind="depository",currency="USD")
        self.post(f"connections/{c['id']}/account-mappings",{"external_account_id":str(a.pk),"financial_account_id":account["id"],"reason":"Review USD account"},200,etag=c["etag"])
        return self.client.get(self.root+"connections/"+c["id"]).json()
    def queue(self,c):
        j=self.post(f"connections/{c['id']}/sync",{},202,etag=c["etag"])
        return SyncJob.objects.get(pk=j["id"])

    def test_disabled_capability_never_falls_back(self):
        with override_settings(BANK_MODE="disabled"):
            dto=self.client.get(self.root+"capabilities").json()
            self.assertEqual((dto["available"],dto["mode"]),(False,"disabled"))
            self.post("consent/start",{},503)
            self.assertEqual(ConsentAttempt.objects.count(),0)

    def test_consent_replay_only_same_bound_session_and_intent(self):
        key=uuid4();a=self.post("consent/start",{"delegated_sync":True},201,key=key)
        self.assertEqual(a,self.post("consent/start",{"delegated_sync":True},201,key=key))
        self.post("consent/start",{},409,key=key)
        second=Client();second.force_login(self.owner);self.post("reauthenticate",{"password":self.password},200,client=second)
        self.post("consent/complete",self.reply(a),403,client=second)
        k=uuid4();c=self.approve(a,key=k)
        self.assertEqual(c,self.approve(a,key=k))
        self.post("consent/complete",self.reply(a),409)
        row=ConsentAttempt.objects.get(pk=a["id"])
        self.assertIsNone(row.link_envelope)
        self.assertNotEqual(row.state_digest,a["state"])
        self.assertEqual((IntegrationConnection.objects.count(),ConnectionCredential.objects.count()),(1,1))
        self.assertNotIn("access_token",c);self.assertNotIn("cursor",c)
        accounts=self.client.get(self.root+f"connections/{c['id']}/accounts").json()["items"]
        self.assertEqual(len(accounts),3)
        self.assertFalse(next(x for x in accounts if x["account_kind"]=="credit")["supported"])
        for x in accounts:self.assertNotIn("identity_digest",x)

    def test_cancel_and_expiry_consume_no_item(self):
        a=self.begin();k=uuid4();path=f"consent/{a['id']}/cancel"
        self.assertEqual(self.post(path,{},200,key=k),self.post(path,{},200,key=k))
        self.post("consent/complete",self.reply(a),409)
        b=self.begin()
        ConsentAttempt.objects.filter(pk=b["id"]).update(expires_at=timezone.now()-timedelta(seconds=1))
        self.post("consent/complete",self.reply(b),409)
        tasks.recover()
        row=ConsentAttempt.objects.get(pk=b["id"])
        self.assertEqual((row.phase,row.link_envelope),("expired",None))
        self.assertFalse(ConnectionCredential.objects.exists())

    def test_revoked_during_remote_call_escrows_then_removes_grant(self):
        a=self.begin()
        original=Synthetic.list_accounts
        def changed(adapter,token):
            self.assertFalse(db.in_atomic_block)
            accounts=original(adapter,token)
            OrganizationMembership.objects.filter(user=self.owner,organization=self.org).update(state="revoked")
            return accounts
        with patch.object(Synthetic,"list_accounts",changed):
            self.post("consent/complete",self.reply(a),404)
        self.assertFalse(ConnectionCredential.objects.exists());self.assertFalse(IntegrationConnection.objects.exists())
        row=CleanupCredential.objects.get();self.assertEqual(row.state,"queued");self.assertTrue(row.envelope)
        tasks.revoke(str(row.pk));row.refresh_from_db()
        self.assertEqual((row.state,row.envelope),("confirmed",None))

    def test_mapping_exclusivity_scope_and_stale_etag(self):
        c=self.connect()
        a=ExternalAccount.objects.get(connection_id=c["id"],account_kind="depository",currency="USD")
        account=self.create()
        data={"external_account_id":str(a.pk),"financial_account_id":account["id"],"reason":"Reviewed native mapping"}
        path=f"connections/{c['id']}/account-mappings"
        key=uuid4()
        self.post(path,data,412,etag='"0"')
        self.post(path,data,200,etag=c["etag"],key=key)
        self.post(path,data,200,etag=c["etag"],key=key)
        self.post(path,data|{"reason":"Changed scope"},409,etag=c["etag"],key=key)
        a.refresh_from_db();self.assertEqual(str(a.financial_account_id),account["id"])
        # DB currency+org composite anchor rejects a financial mapping outside this tenant.
        foreign=FinancialAccount.objects.create(organization=self.org2,name="Foreign bank",type="bank",source_kind="manual",
                         currency_id="USD",opened_at="2020-01-01")
        with self.assertRaises(IntegrityError),transaction.atomic():
            ExternalAccount.objects.filter(pk=a.pk).update(financial_account=foreign)
            with db.cursor() as cur:cur.execute("SET CONSTRAINTS ALL IMMEDIATE")

    def test_viewer_editor_current_permissions_and_foreign_cursor(self):
        c=self.map(self.connect(delegated_sync=True))
        path=f"connections/{c['id']}/sync"
        self.client.force_login(self.viewer)
        p=self.client.get(self.root+f"connections/{c['id']}/accounts",{"limit":1})
        self.assertEqual(p.status_code,200);cursor=p.json()["next_cursor"];self.assertTrue(cursor)
        self.post(path,{},403,etag=c["etag"])
        self.post("consent/start",{},403)
        self.client.force_login(self.editor)
        self.assertEqual(self.client.get(self.root+f"connections/{c['id']}/accounts",{"cursor":cursor}).status_code,400)
        j=self.post(path,{},202,etag=c["etag"])
        OrganizationMembership.objects.filter(user=self.editor,organization=self.org).update(state="revoked")
        tasks.execute(str(self.org.pk),j["id"])
        self.assertEqual(SyncJob.objects.get(pk=j["id"]).state,"stale")
        self.client.force_login(self.other);self.assertEqual(self.client.get(self.root+f"connections/{c['id']}").status_code,404)

    def test_new_evidence_does_not_post_and_replay_does_not_duplicate(self):
        c=self.map(self.connect());j=self.queue(c); self.assertEqual(self.wake.call_count,1)
        tasks.execute(str(self.org.pk),str(j.pk));j.refresh_from_db()
        self.assertEqual((j.state,j.fetched,j.new_facts),("success",4,4),j.error_code)
        self.assertEqual(Transaction.objects.count(),0)
        self.assertIsNotNone(SyncRound.objects.get(job=j).sealed_at)
        self.assertIsNone(SyncPage.objects.get(round__job=j).envelope)
        tasks.execute(str(self.org.pk),str(j.pk))
        self.assertEqual(SyncRound.objects.filter(job=j).count(),1)
        next_job=self.queue(c);tasks.execute(str(self.org.pk),str(next_job.pk));next_job.refresh_from_db()
        self.assertEqual((next_job.state,next_job.new_facts),("success",0))
        self.assertEqual(Transaction.objects.count(),0)

    def test_bounded_pagination_restart_from_original_cursor(self):
        c=self.map(self.connect());j=self.queue(c)
        original=Synthetic.fetch_changes;seen=[]
        def modified(adapter,token,cursor,*,count):
            self.assertFalse(db.in_atomic_block)
            seen.append(cursor)
            if len(seen)==2:raise ProviderError("mutation","provider_page_mutated")
            return original(adapter,token,cursor,count=2)
        with patch.object(Synthetic,"fetch_changes",modified):tasks.execute(str(self.org.pk),str(j.pk))
        j.refresh_from_db();conn=IntegrationConnection.objects.get(pk=c["id"])
        self.assertEqual((j.state,conn.cursor_digest),("retry_wait",""));self.assertEqual(SyncRound.objects.get(job=j).state,"abandoned")
        self.assertIsNone(SyncPage.objects.get(round__job=j).envelope)
        from apps.integration.event_models import ProviderEvent
        self.assertEqual(ProviderEvent.objects.count(),0)
        SyncJob.objects.filter(pk=j.pk).update(next_try_at=timezone.now())
        with patch.object(Synthetic,"fetch_changes",modified):tasks.execute(str(self.org.pk),str(j.pk))
        self.assertIsNone(seen[0]);self.assertIsNone(seen[2])
        j.refresh_from_db()
        self.assertEqual((j.state,j.new_facts,ProviderEvent.objects.count()),("success",4,4))

    def test_expired_lease_cannot_commit_after_second_claim(self):
        c=self.map(self.connect());j=self.queue(c)
        lease=sync.claim(self.org.pk,j.pk);self.assertTrue(lease)
        self.assertIsNone(sync.claim(self.org.pk,j.pk))
        SyncJob.objects.filter(pk=j.pk).update(lease_until=timezone.now()-timedelta(seconds=1))
        replacement=sync.claim(self.org.pk,j.pk);self.assertNotEqual(replacement,lease)
        from apps.accounts.services import Stale
        with self.assertRaises(Stale):sync._before(self.org.pk,j.pk,lease)
        sync.fail(self.org.pk,j.pk,lease,"invalid","OUTDATED_FAILURE")
        j.refresh_from_db();self.assertEqual((j.state,j.lease_id),("running",replacement))

    def test_simultaneous_claim_has_one_fence(self):
        c=self.map(self.connect());j=self.queue(c)
        def try_claim(_):
            close_old_connections()
            try:return sync.claim(self.org.pk,j.pk)
            finally:close_old_connections()
        with ThreadPoolExecutor(max_workers=2) as pool:result=list(pool.map(try_claim,range(2)))
        self.assertEqual(sum(x is not None for x in result),1)
        self.assertEqual(SyncRound.objects.filter(job=j).count(),1)

    def test_disconnect_revokes_locally_before_remote_cleanup(self):
        c=self.map(self.connect());j=self.queue(c)
        lease=sync.claim(self.org.pk,j.pk)
        key=uuid4()
        path=f"connections/{c['id']}/disconnect"
        data={"confirm":True,"reason":"Owner stopped read access"}
        r=self.post(path,data,200,key=key,etag=c["etag"]);self.assertEqual((r["state"],r["remote_revocation"]),("revoked","pending"))
        self.assertFalse(ConnectionCredential.objects.exists())
        self.assertEqual(SyncJob.objects.get(pk=j.pk).state,"stale")
        cleanup=CleanupCredential.objects.get(disconnect=True)
        with patch.object(Synthetic,"revoke",side_effect=ProviderError("transient","provider_outage")):tasks.revoke(str(cleanup.pk))
        cleanup.refresh_from_db();self.assertEqual((cleanup.state,cleanup.attempts),("queued",1))
        self.assertEqual(self.post(path,data,200,key=key,etag=c["etag"])["remote_revocation"],"pending")
        CleanupCredential.objects.filter(pk=cleanup.pk).update(next_try_at=timezone.now())
        tasks.revoke(str(cleanup.pk))
        c2=self.client.get(self.root+f"connections/{c['id']}").json()
        self.assertEqual(c2["remote_revocation"],"confirmed")
        start=self.post("consent/start",{"connection_id":c["id"]},201,etag=c2["etag"])
        new=self.approve(start);self.assertEqual(new["id"],c["id"])
        self.assertGreater(new["generation"],c2["generation"])
        self.assertEqual(ExternalAccount.objects.filter(connection_id=c["id"]).count(),3)
        self.assertEqual(Transaction.objects.count(),0)
        self.assertTrue(lease)

    def test_real_verified_hint_is_coalesced_and_never_posts(self):
        c=self.map(self.connect());conn=IntegrationConnection.objects.get(pk=c["id"])
        provider=get_provider("synthetic_test")
        data={"environment":"synthetic_test","webhook_type":"TRANSACTIONS","webhook_code":"SYNC_UPDATES_AVAILABLE","item_id":lifecycle.item_identity(conn)}
        raw=json.dumps(data,separators=(",",":")).encode()
        path="/api/v1/banking/webhooks/synthetic_test"
        for _ in range(2):
            r=self.client.generic("POST",path,raw,content_type="application/json",HTTP_X_FINORA_SYNTHETIC_SIGNATURE=provider.sign_fixture_hint(raw))
            self.assertEqual(r.status_code,202)
        self.assertEqual((WebhookReceipt.objects.count(),SyncJob.objects.count(),Transaction.objects.count()),(1,1,0))
        self.assertEqual(self.client.generic("POST",path,raw,content_type="application/json").status_code,400)

    def test_fresh_role_check_on_read_after_verification_removed(self):
        c=self.connect()
        get_user_model().objects.filter(pk=self.owner.pk).update(verified_at=None)
        self.assertEqual(self.client.get(self.root+"connections/"+c["id"]).status_code,403)


    def test_missing_initial_checkpoint_never_advances_cursor_or_certifies_empty(self):
        from apps.integration.providers import Page
        c=self.map(self.connect());j=self.queue(c)
        with patch.object(Synthetic,"fetch_changes",return_value=Page((),"",False,"NOT_READY")):
            tasks.execute(str(self.org.pk),str(j.pk))
        j.refresh_from_db();conn=IntegrationConnection.objects.get(pk=c["id"])
        self.assertEqual((j.state,j.error_code),("retry_wait","provider_history_not_ready"))
        self.assertEqual((conn.last_success_at,conn.cursor_envelope,conn.cursor_digest),(None,None,""))
        self.assertFalse(SyncRound.objects.filter(state="sealed").exists())

    def test_rate_response_bounded_and_external_revocation_requires_reconnect(self):
        c=self.map(self.connect());j=self.queue(c);before=timezone.now()
        with patch.object(Synthetic,"fetch_changes",side_effect=ProviderError("transient","provider_rate_limited",86400)):
            tasks.execute(str(self.org.pk),str(j.pk))
        j.refresh_from_db()
        self.assertEqual((j.state,j.error_code),("retry_wait","provider_rate_limited"))
        self.assertTrue(299<=(j.next_try_at-before).total_seconds()<310)
        SyncJob.objects.filter(pk=j.pk).update(next_try_at=timezone.now())
        with patch.object(Synthetic,"fetch_changes",side_effect=ProviderError("revoked","provider_reauthorization_required")):
            tasks.execute(str(self.org.pk),str(j.pk))
        j.refresh_from_db();conn=IntegrationConnection.objects.get(pk=c["id"])
        self.assertEqual((j.state,conn.state,conn.last_success_at),("failed","reconnect_required",None))
        self.post(f"connections/{c['id']}/sync",{},412,etag=f'"{conn.revision}"')

    def test_scope_changed_during_io_cannot_seal_or_advance(self):
        import threading
        c=self.map(self.connect());j=self.queue(c)
        entered,release=threading.Event(),threading.Event()
        original=Synthetic.fetch_changes
        def paused(adapter,token,cursor,*,count):
            result=original(adapter,token,cursor,count=count)
            entered.set()
            if not release.wait(10):raise RuntimeError("Timed out waiting for authorized mapping change")
            return result
        def worker():
            close_old_connections()
            try:tasks.execute(str(self.org.pk),str(j.pk))
            finally:close_old_connections()
        with patch.object(Synthetic,"fetch_changes",paused),ThreadPoolExecutor(max_workers=1) as pool:
            work=pool.submit(worker)
            try:
                self.assertTrue(entered.wait(10))
                ext=ExternalAccount.objects.get(connection_id=c["id"],financial_account__isnull=False)
                self.post(f"connections/{c['id']}/account-mappings",{"external_account_id":str(ext.pk),"financial_account_id":None,"reason":"Owner removed mapping"},200,etag=c["etag"])
            finally:release.set()
            work.result(timeout=10)
        j.refresh_from_db();conn=IntegrationConnection.objects.get(pk=c["id"])
        self.assertEqual((j.state,conn.cursor_digest,conn.last_success_at),("stale","",None))
        self.assertFalse(SyncRound.objects.filter(state="sealed").exists())
        self.assertEqual(Transaction.objects.count(),0)
        change=BankMutation.objects.get(operation="mapping",private_evidence__new_account_id__isnull=False,private_evidence__mapping_revision=2)
        self.assertEqual(change.private_evidence["reason"],"Review USD account")

    def test_local_disconnection_still_fences_when_key_file_unavailable(self):
        c=self.connect();path=f"connections/{c['id']}/disconnect"
        with patch.dict(os.environ,{"FINORA_BANK_KEYRING_FILE":"/no-bank-key-in-this-disposable-environment"}):
            result=self.post(path,{"confirm":True,"reason":"Owner stopped local access"},200,etag=c["etag"])
            self.assertEqual((result["state"],result["remote_revocation"]),("revoked","pending"))
        self.assertFalse(ConnectionCredential.objects.exists())
        row=CleanupCredential.objects.get(disconnect=True)
        self.assertEqual(row.credential_context,"detached")
        tasks.revoke(str(row.pk));row.refresh_from_db();self.assertEqual((row.state,row.envelope),("confirmed",None))

    def test_rotation_dry_run_and_limited_apply_conserve_identity_and_cash(self):
        from django.core.management import call_command
        from io import StringIO
        from pathlib import Path
        c=self.connect();conn=IntegrationConnection.objects.get(pk=c["id"])
        original=(conn.item_digest,conn.routing_digest,lifecycle.item_identity(conn))
        path=Path(os.environ["FINORA_BANK_KEYRING_FILE"]);ring=json.loads(path.read_text())
        ring["keys"]["next"]=base64.b64encode(secrets.token_bytes(32)).decode();ring["active"]="next";path.write_text(json.dumps(ring))
        def cmd(*args):
            out=StringIO();call_command("bank_rewrap",*args,stdout=out);return json.loads(out.getvalue())
        first=cmd()
        self.assertGreaterEqual(first["candidate_count"],5);self.assertEqual(first["rewrapped"],0)
        applied=cmd("--apply","--limit","1");self.assertEqual(applied["rewrapped"],1)
        while (d:=cmd())["candidate_count"]:
            self.assertGreater(cmd("--apply")["rewrapped"],0)
        ring["keys"].pop("ephemeral");path.write_text(json.dumps(ring))
        conn.refresh_from_db()
        self.assertEqual((conn.item_digest,conn.routing_digest,lifecycle.item_identity(conn)),original)
        self.assertEqual(len(get_provider("synthetic_test").list_accounts(lifecycle.access(conn))),3)
        self.assertEqual(Transaction.objects.count(),0)
        out=StringIO();call_command("bank_outbox",stdout=out)
        self.assertTrue(json.loads(out.getvalue())["dry_run"])
        self.assertNotIn(original[2],out.getvalue())

    def test_round_size_failure_abandons_instead_of_truncating(self):
        c=self.map(self.connect());j=self.queue(c)
        with patch.object(sync,"MAX_EVENTS",1):
            tasks.execute(str(self.org.pk),str(j.pk))
        j.refresh_from_db();r=SyncRound.objects.get(job=j);conn=IntegrationConnection.objects.get(pk=c["id"])
        self.assertEqual((j.state,r.state,conn.cursor_digest,conn.last_success_at),("blocked","abandoned","",None))

    def test_verified_hint_with_ambiguous_tenant_identity_cannot_route(self):
        c=self.connect();one=IntegrationConnection.objects.get(pk=c["id"])
        # Distinct tenant-scoped identity, same provider routing digest. No choice of tenant by caller.
        IntegrationConnection.objects.create(organization=self.org2,authorized_by=self.other,provider_mode=one.provider_mode,
                item_digest="d"*64,routing_digest=one.routing_digest,item_envelope=one.item_envelope)
        p=get_provider("synthetic_test");raw=json.dumps({"environment":"synthetic_test","webhook_type":"TRANSACTIONS","webhook_code":"SYNC_UPDATES_AVAILABLE","item_id":lifecycle.item_identity(one)}).encode()
        r=self.client.generic("POST","/api/v1/banking/webhooks/synthetic_test",raw,content_type="application/json",HTTP_X_FINORA_SYNTHETIC_SIGNATURE=p.sign_fixture_hint(raw))
        self.assertEqual(r.status_code,202)
        self.assertFalse(WebhookReceipt.objects.exists());self.assertFalse(SyncJob.objects.exists())

    def sandbox_transport(self):
        """Only documented provider HTTP responses are simulated; adapter and service are real."""
        from unittest.mock import MagicMock
        self.enterContext(override_settings(BANK_MODE="plaid_sandbox"))
        self.enterContext(patch.dict(os.environ,{"FINORA_BANK_MODE":"plaid_sandbox"}))
        owner=self
        class Fixture:
            def __init__(self):
                self.calls=[];self.delayed=0;self.mismatch=False;self.during_accounts=None
                self.public="public-"+"sandbox-"+uuid4().hex
                self.access="access-"+"sandbox-"+uuid4().hex
                self.item="fixture-"+uuid4().hex
                self.external="account-"+uuid4().hex
                self.link_session=uuid4().hex
                self.updated=False;self.exchange_uncertain=False
            def post(self,path,body):
                owner.assertFalse(db.in_atomic_block)
                self.calls.append(path)
                now=timezone.now()
                if path=="/link/token/create":
                    self.updated="access_token" in body
                    if self.updated:
                        owner.assertEqual(body["access_token"],self.access)
                        owner.assertNotIn("products",body)
                    return {"link_token":"link-"+"sandbox-"+uuid4().hex,"expiration":(now+timedelta(minutes=30)).isoformat()}
                if path=="/link/token/get":
                    if self.delayed:
                        self.delayed-=1;sessions=[]
                    elif self.updated:
                        sessions=[{"link_session_id":self.link_session,"finished_at":now.isoformat(),"events":[{"event_name":"HANDOFF","timestamp":now.isoformat()}]}]
                    else:
                        sessions=[{"finished_at":now.isoformat(),"results":{"item_add_results":[{"public_token":self.public}]}}]
                    return {"link_token":body["link_token"],"link_sessions":sessions}
                if path=="/item/public_token/exchange":
                    owner.assertFalse(self.updated)
                    if self.exchange_uncertain:raise ProviderError("transient","provider_temporarily_unavailable")
                    return {"access_token":self.access,"item_id":self.item}
                if path=="/accounts/get":
                    owner.assertEqual(body["access_token"],self.access)
                    if self.during_accounts:self.during_accounts()
                    return {"item":{"item_id":"other-fixture-item" if self.mismatch else self.item,"error":None,
                        "consent_expiration_time":None if self.updated else (now+timedelta(days=10)).isoformat()},
                        "accounts":[{"account_id":self.external,"type":"depository","subtype":"checking","mask":"1273","balances":{"iso_currency_code":"USD"}}]}
                if path=="/item/remove":return {"request_id":uuid4().hex}
                if path=="/transactions/sync":
                    return {"added":[],"modified":[],"removed":[],"has_more":False,"next_cursor":"recordedcursor",
                        "transactions_update_status":"INITIAL_UPDATE_COMPLETE"}
                raise AssertionError("Undocumented provider test route")
        transport=Fixture()
        self.enterContext(patch("apps.integration.providers.plaid.SandboxTransport",return_value=transport))
        return transport

    def plaid_create(self,p,*,delayed=False):
        start=self.begin()
        self.assertEqual(start["link_mode"],"create")
        reply={"attempt_id":start["id"],"state":start["state"],"public_token":p.public}
        key=uuid4()
        if delayed:
            p.delayed=1
            detail=self.post("consent/complete",reply,409,key=key)
            self.assertEqual(detail["code"],"bank_consent_pending")
            self.assertEqual(p.calls.count("/item/public_token/exchange"),0)
            self.post("consent/complete",reply|{"public_token":"public-"+"sandbox-"+uuid4().hex},409,key=key)
            # Advance only the disposable read-only verification retry deadline.
            ConsentAttempt.objects.filter(pk=start["id"]).update(next_verify_at=timezone.now())
        c=self.post("consent/complete",reply,201,key=key)
        self.post("consent/complete",reply,201,key=key)
        self.assertEqual(p.calls.count("/item/public_token/exchange"),1)
        return c

    def begin_update(self,c):
        conn=IntegrationConnection.objects.get(pk=c["id"])
        conn.state="reconnect_required";conn.revision+=1;conn.save()
        start=self.post("consent/start",{"connection_id":c["id"]},201,etag=f'"{conn.revision}"')
        self.assertEqual(start["link_mode"],"update")
        return start

    def test_sandbox_update_uses_verified_original_item_and_never_reexchanges(self):
        p=self.sandbox_transport()
        c=self.map(self.plaid_create(p,delayed=True));j=self.queue(c)
        tasks.execute(self.org.pk,j.pk)
        first=IntegrationConnection.objects.get(pk=c["id"])
        self.assertIsNotNone(first.last_success_at);self.assertIsNotNone(first.consent_expires_at)
        old_cursor=first.cursor_digest
        start=self.begin_update(c)
        reply={"attempt_id":start["id"],"state":start["state"],"link_session_id":p.link_session};key=uuid4()
        self.post("consent/complete",reply|{"public_token":p.public},400,key=key)
        p.delayed=1;self.assertEqual(self.post("consent/complete",reply,409,key=key)["code"],"bank_consent_pending")
        ConsentAttempt.objects.filter(pk=start["id"]).update(next_verify_at=timezone.now())
        done=self.post("consent/complete",reply,201,key=key);self.assertEqual(done["id"],c["id"])
        self.assertEqual(self.post("consent/complete",reply,201,key=key),done)
        current=IntegrationConnection.objects.get(pk=c["id"])
        self.assertEqual(current.generation,first.generation+1)
        self.assertEqual((current.state,current.consent_expires_at,current.last_success_at),("active",None,first.last_success_at))
        self.assertNotEqual(current.cursor_digest,old_cursor)
        from apps.integration.providers.vault import unseal
        self.assertEqual(unseal(current.cursor_envelope,sync._cursor_ctx(current)),"recordedcursor")
        self.assertEqual(p.calls.count("/item/public_token/exchange"),1);self.assertNotIn("/item/remove",p.calls)
        self.assertEqual(ExternalAccount.objects.filter(connection=current,financial_account__isnull=False).count(),1)
        self.assertEqual(Transaction.objects.count(),0)

    def test_sandbox_different_item_or_removed_item_never_inherits(self):
        p=self.sandbox_transport();c=self.plaid_create(p);a=self.begin_update(c);p.mismatch=True
        self.post("consent/complete",{"attempt_id":a["id"],"state":a["state"],"link_session_id":p.link_session},409)
        obj=IntegrationConnection.objects.get(pk=c["id"])
        self.assertEqual((obj.state,obj.generation),("reconnect_required",c["generation"]))
        self.assertEqual(p.calls.count("/item/public_token/exchange"),1);self.assertNotIn("/item/remove",p.calls)
        self.post(f"connections/{c['id']}/disconnect",{"reason":"Fixture provider removal","confirm":True},200,etag=f'"{obj.revision}"')
        tasks.revoke(CleanupCredential.objects.get(disconnect=True).pk)
        obj.refresh_from_db();self.assertEqual(obj.remote_revocation,"confirmed")
        before=p.calls.count("/link/token/create")
        self.post("consent/start",{"connection_id":c["id"]},409,etag=f'"{obj.revision}"')
        self.assertEqual(p.calls.count("/link/token/create"),before)

    def test_sandbox_update_finished_after_owner_revocation_stays_quarantined(self):
        p=self.sandbox_transport();c=self.plaid_create(p);a=self.begin_update(c)
        def demote():
            OrganizationMembership.objects.filter(organization=self.org,user=self.owner).update(role="viewer")
        p.during_accounts=demote
        self.post("consent/complete",{"attempt_id":a["id"],"state":a["state"],"link_session_id":p.link_session},403)
        obj=IntegrationConnection.objects.get(pk=c["id"])
        self.assertEqual((obj.state,obj.last_error,obj.generation),("reconnect_required","UPDATE_REVIEW_REQUIRED",c["generation"]))
        self.assertEqual(ConsentAttempt.objects.get(pk=a["id"]).phase,"failed")
        self.assertEqual(p.calls.count("/item/public_token/exchange"),1);self.assertNotIn("/item/remove",p.calls)

    def test_sandbox_uncertain_exchange_never_retried(self):
        p=self.sandbox_transport();p.exchange_uncertain=True;a=self.begin()
        reply={"attempt_id":a["id"],"state":a["state"],"public_token":p.public};key=uuid4()
        self.post("consent/complete",reply,409,key=key)
        self.post("consent/complete",reply,409,key=key)
        self.assertEqual(p.calls.count("/item/public_token/exchange"),1)
        self.assertFalse(ConnectionCredential.objects.exists())
        self.assertEqual(ConsentAttempt.objects.get(pk=a["id"]).phase,"ambiguous")

    def test_failed_first_grant_escrow_attempts_immediate_remote_cleanup(self):
        p=self.sandbox_transport();a=self.begin()
        reply={"attempt_id":a["id"],"state":a["state"],"public_token":p.public};key=uuid4()
        with patch.object(lifecycle,"_escrow",side_effect=ProviderError("unavailable","bank_vault_unavailable")):
            self.post("consent/complete",reply,503,key=key)
        self.assertEqual(p.calls.count("/item/remove"),1)
        self.assertFalse(ConnectionCredential.objects.exists())
        self.post("consent/complete",reply,409,key=key)
        self.assertEqual(p.calls.count("/item/public_token/exchange"),1)

    def test_disabled_installation_purges_only_expired_local_secrets(self):
        c=self.connect()
        pending=self.begin()
        self.post(f"connections/{c['id']}/disconnect",{"reason":"Local cleanup fixture","confirm":True},200,etag=c["etag"])
        row=CleanupCredential.objects.get(disconnect=True)
        CleanupCredential.objects.filter(pk=row.pk).update(deadline=timezone.now()-timedelta(seconds=1))
        ConsentAttempt.objects.filter(pk=pending["id"]).update(expires_at=timezone.now()-timedelta(seconds=1))
        with override_settings(BANK_MODE="disabled"),patch.dict(os.environ,{"FINORA_BANK_MODE":"disabled"}),patch.object(tasks,"adapter",side_effect=AssertionError("No outbound provider access during local expiry")):
            tasks.purge_local()
        row.refresh_from_db();a=ConsentAttempt.objects.get(pk=pending["id"]);conn=IntegrationConnection.objects.get(pk=c["id"])
        self.assertEqual((row.state,row.envelope,conn.remote_revocation),("unconfirmed",None,"unconfirmed"))
        self.assertEqual((a.phase,a.link_envelope),("expired",None))
        self.assertEqual(Transaction.objects.count(),0)
