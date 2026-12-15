"""Stage 08 on real PostgreSQL. Authorized service calls, durable receipts and data minimization."""
import base64
from concurrent.futures import ThreadPoolExecutor
import json
import os
import secrets
import tempfile
from threading import Barrier
from unittest.mock import patch
from uuid import uuid4

from django.contrib.auth import get_user_model
from django.db import close_old_connections, connection, DatabaseError, transaction
from django.test import TransactionTestCase, override_settings
from rest_framework.exceptions import NotFound, PermissionDenied, ValidationError

from apps.accounts.services import Conflict, Stale
from apps.assistant import jobs, lifecycle as life, privacy, tasks
from apps.assistant.models import AssistantJob as Job, AssistantReceipt as Receipt, AssistantThread as Thread, AssistantTurn as Turn, ExternalDay
from apps.audit.models import AuditLog
from apps.organizations.models import OrganizationMembership as Member
from tests.test_accounts import FinancialFixture


@override_settings(ASSISTANT_MODE="deterministic")
class PrivateLifecycle(FinancialFixture,TransactionTestCase):
    def setUp(self):
        super().setUp()
        td=self.enterContext(tempfile.TemporaryDirectory())
        self.path=td+"/assistant-test-ring"
        def key():return base64.b64encode(secrets.token_bytes(32)).decode()
        self.ring={"active":"one","keys":{"one":key()},"lookup":key()}
        with open(self.path,"x") as f:json.dump(self.ring,f)
        self.enterContext(patch.dict(os.environ,{"FINORA_ASSISTANT_KEYRING_FILE":self.path,
            "FINORA_ASSISTANT_MODE":"deterministic","FINORA_ASSISTANT_ISOLATED_TEST":"1"}))
        self.delivery=self.enterContext(patch.object(tasks,"dispatch"))

    def thread(self,user=None,org=None,**kwargs):
        return life.create_thread(user=user or self.owner,org_id=(org or self.org).pk,
            idempotency_key=kwargs.pop("key",uuid4()),**kwargs)[0]

    def submit(self,t,user=None,org=None,key=None,**extra):
        return life.submit_turn(user=user or self.owner,org_id=(org or self.org).pk,thread_id=t["id"],
            body={"question":"How much cash do we have by currency and account?","scope":{},**extra},
            idempotency_key=key or uuid4())

    def test_roles_private_both_paths_and_retained_key(self):
        for user in (self.owner,self.viewer,self.editor):
            t=self.thread(user);v,_=self.submit(t,user)
            j=Job.objects.get(turn_id=v["id"])
            self.assertEqual(self.delivery.call_args.args,(self.org.pk,j.pk))
            self.assertEqual(life.get_turn(org_id=self.org.pk,user=user,thread_id=t["id"],turn_id=v["id"])["state"],"queued")
            self.assertEqual(life.list_threads(org_id=self.org.pk,user=user)["total"],1)
            for org,actor,thread_id in ((self.org2,self.other,t["id"]),(self.org,self.other,t["id"]),
                                        (self.org,self.editor if user!=self.editor else self.owner,t["id"]),(self.org,user,uuid4())):
                with self.assertRaises(NotFound):
                    life.get_turn(org_id=org.pk,user=actor,thread_id=thread_id,turn_id=v["id"])
        self.assertEqual(Turn.objects.count(),3)

    def test_permanent_identity_after_cancel_cannot_start_new_work(self):
        key=uuid4();t=self.thread();v,_=self.submit(t,key=key)
        self.assertTrue(self.submit(t,key=key)[1])
        with self.assertRaises(Conflict):self.submit(t,key=key,question="Which obligations are outstanding or overdue?")
        ckey=uuid4()
        args=dict(user=self.owner,org_id=self.org.pk,thread_id=t["id"],turn_id=v["id"],expected_version=1,idempotency_key=ckey)
        self.assertEqual(life.cancel_turn(**args)["state"],"canceled")
        self.assertEqual(life.cancel_turn(**args)["state"],"canceled")
        self.assertEqual(self.submit(t,key=key)[0]["state"],"canceled")
        self.assertEqual(Job.objects.count(),1)
        with self.assertRaises(Conflict):life.cancel_turn(**dict(args,expected_version=8))

    def test_encryption_actor_context_rotation_integrity_and_no_plaintexts(self):
        marker="synthetic private marker 1234"
        t=self.thread(title=marker);v,_=self.submit(t,question=marker)
        rt=Thread.objects.get(pk=t["id"]);rv=Turn.objects.get(pk=v["id"])
        self.assertNotIn(marker.encode(), bytes(rt.title_box)+bytes(rv.request_box))
        self.assertEqual(privacy.unseal(rt.title_box,life._ctx(rt,"title")),marker)
        for ctx in (life._ctx(rv,"answer"),privacy.context(self.org2.pk,self.owner.pk,rt.pk,rv.pk,"request"),
                    privacy.context(self.org.pk,self.viewer.pk,rt.pk,rv.pk,"request"),privacy.context(self.org.pk,self.owner.pk,rt.pk,uuid4(),"request")):
            with self.assertRaises(privacy.VaultError):privacy.unseal(rv.request_box,ctx)
        bad=bytearray(rv.request_box);bad[-1]^=1
        with self.assertRaises(privacy.VaultError):privacy.unseal(bad,life._ctx(rv,"request"))
        self.ring["keys"]["two"]=base64.b64encode(secrets.token_bytes(32)).decode();self.ring["active"]="two"
        with open(self.path,"w") as f:json.dump(self.ring,f)
        self.assertEqual(privacy.unseal(rv.request_box,life._ctx(rv,"request"))["question"],marker)
        self.assertNotIn(marker,repr(list(AuditLog.objects.filter(subject_type="assistant").values())))
        self.assertNotIn(marker,repr(list(Receipt.objects.values())))

    def test_revoke_then_regrant_never_restores_threads_responses_or_replay(self):
        key=uuid4();t=self.thread(self.viewer,key=key);v,_=self.submit(t,self.viewer);j=Job.objects.get(turn_id=v["id"])
        lease=jobs.claim(self.org.pk,j.pk);self.assertTrue(lease)
        m=Member.objects.get(user=self.viewer,organization=self.org)
        m.state="revoked";m.save(update_fields=["state"]);m.state="active";m.save(update_fields=["state"])
        self.assertIsNone(jobs.input_boundary(self.org.pk,j.pk,lease))
        self.assertEqual(Turn.objects.get(pk=v["id"]).error_code,"ACCESS_REVOKED")
        with self.assertRaises(NotFound):self.thread(self.viewer,key=key)
        with self.assertRaises(NotFound):life.get_thread(user=self.viewer,org_id=self.org.pk,thread_id=t["id"])
        self.assertEqual(life.list_threads(user=self.viewer,org_id=self.org.pk)["items"],[])
        tasks.purge_assistant_content()
        rt=Thread.objects.get(pk=t["id"]);rv=Turn.objects.get(pk=v["id"]);self.assertIsNone(rt.title_box);self.assertIsNone(rv.request_box)
        self.assertNotEqual(self.thread(self.viewer)["id"],t["id"])

    def test_disabled_while_claimed_never_publishes_but_delete_still_available(self):
        t=self.thread();v,_=self.submit(t);j=Job.objects.get(turn_id=v["id"]);lease=jobs.claim(self.org.pk,j.pk)
        with self.settings(ASSISTANT_MODE="disabled"):
            self.assertFalse(life.capabilities(user=self.owner,org_id=self.org.pk)["enabled"])
            self.assertFalse(jobs.publish(self.org.pk,j.pk,lease,{}))
            with self.assertRaises(life.Disabled):life.get_turn(user=self.owner,org_id=self.org.pk,thread_id=t["id"],turn_id=v["id"])
            life.delete_thread(user=self.owner,org_id=self.org.pk,thread_id=t["id"],idempotency_key=uuid4(),expected_version=2)
        self.assertEqual(Turn.objects.get(pk=v["id"]).error_code,"ASSISTANT_DISABLED")

    def test_account_disabled_and_unverified_fences_generation(self):
        for field,off,on in (("is_active",False,True),("verified_at",None,self.owner.verified_at)):
            t=self.thread();get_user_model().objects.filter(pk=self.owner.pk).update(**{field:off})
            with self.assertRaises(PermissionDenied):life.get_thread(user=self.owner,org_id=self.org.pk,thread_id=t["id"])
            get_user_model().objects.filter(pk=self.owner.pk).update(**{field:on})
            with self.assertRaises(NotFound):life.get_thread(user=self.owner,org_id=self.org.pk,thread_id=t["id"])

    def test_delete_hides_fences_and_clears_without_touching_foreign_resources(self):
        a=self.thread();v,_=self.submit(a);j=Job.objects.get(turn_id=v["id"]);lease=jobs.claim(self.org.pk,j.pk)
        foreign=self.thread(self.other,self.org2)
        with self.assertRaises(Stale):life.delete_thread(user=self.owner,org_id=self.org.pk,thread_id=a["id"],expected_version=1,idempotency_key=uuid4())
        args={"user":self.owner,"org_id":self.org.pk,"thread_id":a["id"],"expected_version":2,"idempotency_key":uuid4()}
        life.delete_thread(**args);life.delete_thread(**args)
        with self.assertRaises(NotFound):life.get_turn(user=self.owner,org_id=self.org.pk,thread_id=a["id"],turn_id=v["id"])
        self.assertFalse(jobs.publish(self.org.pk,j.pk,lease,{}))
        tasks.purge_assistant_content(limit=1)
        self.assertIsNone(Turn.objects.get(pk=v["id"]).request_box)
        self.assertIsNotNone(Thread.objects.get(pk=foreign["id"]).title_box)
        self.org.refresh_from_db();self.assertEqual(self.org.data_revision,0)

    def test_scoped_keyset_cursor_and_bounded_inputs(self):
        ts=[self.thread() for _ in range(3)];self.thread(self.viewer)
        page=life.list_threads(user=self.owner,org_id=self.org.pk,limit=2)
        self.assertEqual(page["total"],3); cursor=page["next_cursor"];self.assertTrue(cursor)
        nextp=life.list_threads(user=self.owner,org_id=self.org.pk,limit=2,cursor=cursor)
        self.assertEqual(len(nextp["items"]),1);self.assertNotIn(nextp["items"][0]["id"],{i["id"] for i in page["items"]})
        with self.assertRaises(ValidationError):life.list_threads(user=self.viewer,org_id=self.org.pk,cursor=cursor)
        for value in (0,51,True):
            with self.assertRaises(ValidationError):life.list_threads(user=self.owner,org_id=self.org.pk,limit=value)
        for invalid in ("q"*2001,"a\x00b","\ud800",None):
            with self.assertRaises(ValidationError):self.submit(ts[0],question=invalid)

    def test_concurrent_actor_admission_across_two_orgs(self):
        Member.objects.create(organization=self.org2,user=self.owner,role="viewer")
        aa=self.thread();bb=self.thread(org=self.org2);gate=Barrier(2)
        def enter(spec):
            close_old_connections();t,org=spec
            try:
                gate.wait(timeout=10)
                try:self.submit(t,org=org);return "ok"
                except life.Quota:return "limited"
            finally:close_old_connections()
        with ThreadPoolExecutor(max_workers=2) as pool:self.assertCountEqual(list(pool.map(enter,[(aa,self.org),(bb,self.org2)])),["limited","ok"])
        self.assertEqual(Turn.objects.count(),1)

    def test_database_anchors_and_finished_answer_immutable(self):
        t=self.thread();v,_=self.submit(t);job=Job.objects.get(turn_id=v["id"])
        with self.assertRaises(DatabaseError),transaction.atomic():Job.objects.filter(pk=job.pk).update(organization=self.org2)
        lease=jobs.claim(self.org.pk,job.pk)
        packet={"public":{"outcome":"unsupported","summary":"No supported question.","facts":[]},"references":{},"current_revision":None}
        self.assertTrue(jobs.publish(self.org.pk,job.pk,lease,packet))
        with self.assertRaises(DatabaseError),transaction.atomic():Turn.objects.filter(pk=v["id"]).update(answer_box=b"modified",version=4)
        with self.assertRaises(DatabaseError),transaction.atomic():Receipt.objects.filter(operation="submit").delete()
        self.assertFalse(jobs.publish(self.org.pk,job.pk,lease,packet))
        dto=life.get_turn(user=self.owner,org_id=self.org.pk,thread_id=t["id"],turn_id=v["id"])
        self.assertEqual(dto["answer"]["summary"],"No supported question.")

    def test_atomic_budget_global_and_conservative_across_unknown_result(self):
        # No transport and no key values: exercise only the durable reservation.
        from apps.assistant.intents import intent_catalog
        sample=intent_catalog()[0];orgs=f"{self.org.pk},{self.org2.pk}"
        with self.settings(ASSISTANT_MODE="external"),patch.dict(os.environ,{
             "FINORA_ASSISTANT_MODE":"external","FINORA_ASSISTANT_NETWORK_PERMITTED":"1",
             "FINORA_ASSISTANT_SYNTHETIC_ORGS":orgs,"FINORA_ASSISTANT_GLOBAL_TOKEN_CAP":"150",
             "FINORA_ASSISTANT_GLOBAL_COST_CAP_MICROUSD":"20"}):
            a=self.thread();b=self.thread(self.other,self.org2)
            body={"guided_intent":sample["id"],"question":sample["prompt"],"provider_disclosure":True}
            v,_=self.submit(a,**body);w,_=self.submit(b,self.other,self.org2,**body)
            j=Job.objects.get(turn_id=v["id"]);k=Job.objects.get(turn_id=w["id"])
            l1=jobs.claim(self.org.pk,j.pk);l2=jobs.claim(self.org2.pk,k.pk)
            terms=dict(tokens=100,microusd=10,token_cap=10000,cost_cap=10000)
            self.assertTrue(jobs.reserve_external(self.org.pk,j.pk,l1,**terms))
            self.assertFalse(jobs.reserve_external(self.org.pk,j.pk,l1,**terms))
            self.assertFalse(jobs.reserve_external(self.org2.pk,k.pk,l2,**terms))
            jobs.fail(self.org.pk,j.pk,l1,"SERVICE_UNAVAILABLE",transient=True)
            self.assertEqual(Turn.objects.get(pk=v["id"]).error_code,"PROVIDER_RESULT_UNKNOWN")
            self.assertEqual(ExternalDay.objects.get().tokens,100)
            self.assertIsNone(jobs.claim(self.org.pk,j.pk))

    def test_changing_list_revision_refuses_old_cursor_without_foreign_results(self):
        self.thread();self.thread()
        q=dict(user=self.owner,org_id=self.org.pk,limit=1)
        old=life.list_threads(**q)["next_cursor"];self.thread()
        with self.assertRaises(Stale):life.list_threads(**q,cursor=old)
        self.assertEqual(life.list_threads(**q)["total"],3)

    def test_queued_worker_uses_actual_projection_and_signed_evidence_then_detects_stale(self):
        from apps.organizations.models import Organization
        from django.db.models import F
        account=self.create()
        t=self.thread()
        v,_=self.submit(t,scope={"from":"2020-01-01","to_exclusive":"2020-01-03","account_id":[account["id"]]})
        j=Job.objects.get(turn_id=v["id"])
        tasks.process_assistant_job(str(self.org.pk),str(j.pk))
        args=dict(user=self.owner,org_id=self.org.pk,thread_id=t["id"],turn_id=v["id"])
        dto=life.get_turn(**args)
        self.assertEqual(dto["state"],"ready",dto)
        answer=dto["answer"]
        self.assertEqual(answer["provider_mode"],"deterministic")
        self.assertTrue(answer["facts"])
        self.assertTrue(any(f["value"]=="1000.00" and f["unit"]=="USD" for f in answer["facts"]),answer["facts"])
        f=answer["facts"][0]
        self.assertNotIn("reference",f)
        resolved=life.get_turn_evidence(**args,handle=f["handle"])
        self.assertEqual(resolved["total"],1);self.assertEqual(resolved["items"][0]["metric"],f["metric"])
        self.assertTrue(resolved["items"][0]["href"].startswith("/o/"))
        Organization.objects.filter(pk=self.org.pk).update(data_revision=F("data_revision")+1)
        stale=life.get_turn(**args)
        self.assertIsNone(stale["answer"]);self.assertEqual(stale["error_code"],"REPORT_EVIDENCE_CHANGED")
        with self.assertRaises(Stale):life.get_turn_evidence(**args,handle=f["handle"])

    def test_supported_missing_account_and_foreign_scope_do_not_create_ghost_job(self):
        t=self.thread()
        with self.assertRaises(NotFound):self.submit(t,scope={"account_id":[str(uuid4())]})
        self.assertEqual((Job.objects.count(),Turn.objects.count()),(0,0))
        self.assertFalse(life.capabilities(user=self.owner,org_id=self.org.pk)["has_accounts"])

    def test_real_celery_process_loss_natural_lease_and_replacement_delivery(self):
        """Kill ONLY the disposable solo Celery PID launched below.

        A test-process instrumented *read* blocks after the real task's committed
        claim. Replacement runs the normal application without instrumentation;
        we do not set timestamps, perform financial writes, or inject a result.
        """
        import subprocess
        import sys
        import time
        from pathlib import Path
        backend=Path(__file__).resolve().parents[1]
        q="assistant-test-"+uuid4().hex
        t=self.thread();v,_=self.submit(t)
        j=Job.objects.get(turn_id=v["id"])
        tmp=Path(self.enterContext(tempfile.TemporaryDirectory()))
        marker=tmp/"claimed"
        env=dict(os.environ, POSTGRES_DB=connection.settings_dict["NAME"], FINORA_ASSISTANT_LEASE_SECONDS="8",
                 TEST_S08_QUEUE=q, TEST_S08_MARKER=str(marker), C_FORCE_ROOT="true")
        worker_src="""
import os, signal
import django
django.setup()
if os.environ["TEST_S08_BLOCK"]=="1":
    from apps.assistant import evidence
    def block_after_claim(*args, **kwargs):
        with open(os.environ["TEST_S08_MARKER"],"x") as f:f.write("claimed")
        signal.pause()
        raise RuntimeError("interrupted")
    evidence.build_catalog=block_after_claim
from config.celery import app
app.worker_main(["worker","--pool=solo","--concurrency=1","--without-gossip","--without-mingle",
                 "--without-heartbeat","--loglevel=ERROR","--queues="+os.environ["TEST_S08_QUEUE"],
                 "--hostname="+os.environ["TEST_S08_QUEUE"]+"@localhost"])
"""
        children=[]
        def start(block):
            proc=subprocess.Popen([sys.executable,"-c",worker_src],cwd=backend,env={**env,"TEST_S08_BLOCK":"1" if block else "0"},
                                  stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
            children.append(proc)
            return proc
        def cleanup():
            for child in children:
                if child.poll() is None:
                    child.terminate()
                    try:child.wait(timeout=4)
                    except subprocess.TimeoutExpired:child.kill();child.wait(timeout=4)
        self.addCleanup(cleanup)
        def until(check,seconds=35):
            stop=time.monotonic()+seconds
            while time.monotonic()<stop:
                if check():return
                time.sleep(.10)
            self.fail("Timed out waiting for the isolated Celery transition.")
        first=start(True)
        args=[str(self.org.pk),str(j.pk)]
        tasks.process_assistant_job.apply_async(args=args,queue=q,ignore_result=True,retry=False)
        until(marker.exists)
        j.refresh_from_db(); self.assertEqual((j.state,j.attempts),("processing",1))
        old=j.lease;deadline=j.lease_until
        first.kill();first.wait(timeout=5)
        self.assertEqual(first.returncode,-9)
        self.assertEqual(Job.objects.get(pk=j.pk).lease_until,deadline)
        second=start(False)
        from django.utils import timezone
        until(lambda: timezone.now()>=deadline,seconds=12)
        real_send=tasks.process_assistant_job.apply_async
        # Keep recovery isolated from unrelated tests' Redis queues. Only the
        # delivery route changes; actual recover/dispatch and broker are real.
        with patch.object(tasks,"dispatch",_REAL_DISPATCH),patch.object(
            tasks.process_assistant_job,"apply_async",side_effect=lambda *a,**kw:real_send(*a,queue=q,**kw)
        ) as sent:
            tasks.recover_assistant_jobs()
            self.assertEqual(sent.call_args.kwargs["args"],args)
        until(lambda:Job.objects.filter(pk=j.pk,state="ready").exists())
        j.refresh_from_db();self.assertEqual(j.attempts,2)
        self.assertIsNone(j.lease)
        self.assertEqual(Job.objects.filter(turn_id=v["id"]).count(),1)
        self.assertEqual(life.get_turn(user=self.owner,org_id=self.org.pk,thread_id=t["id"],turn_id=v["id"])["answer"]["provider_mode"],"deterministic")
        self.assertFalse(jobs.publish(self.org.pk,j.pk,old,{}))
        self.assertIsNone(second.poll())


    def test_logical_expiry_then_physical_cleanup_never_reuses_identity(self):
        from datetime import timedelta
        from django.utils import timezone
        t=self.thread(); key=uuid4();v,_=self.submit(t,key=key)
        old=Turn.objects.get(pk=v["id"]);snapshot=timezone.now()+timedelta(hours=25)
        with patch.object(timezone,"now",return_value=snapshot):
            with self.assertRaises(life.Expired):self.submit(t,key=key)
            self.assertEqual(life.list_threads(user=self.owner,org_id=self.org.pk)["total"],0)
            self.assertIsNotNone(old.request_box)
            tasks.purge_assistant_content()
            self.assertIsNone(Turn.objects.get(pk=v["id"]).request_box)
            with self.assertRaises(life.Expired):self.submit(t,key=key)
            self.assertEqual((Job.objects.count(),Turn.objects.count(),Receipt.objects.filter(operation="submit").count()),(1,1,1))

    def test_org_concurrency_limit_and_retry_after_does_not_create_fifth_job(self):
        from tests.test_accounts import user
        people=[self.owner,self.editor,self.viewer,user("s8-four"),user("s8-five")]
        for a in people[3:]:Member.objects.create(organization=self.org,user=a,role="viewer")
        for a in people[:4]:self.submit(self.thread(a),a)
        with self.assertRaises(life.Quota) as error:self.submit(self.thread(people[4]),people[4])
        self.assertGreater(error.exception.wait,0)
        self.assertEqual((Job.objects.count(),Turn.objects.count()),(4,4))

    def test_actor_daily_limit_is_across_tenants_and_across_deleted_threads(self):
        Member.objects.create(organization=self.org2,user=self.owner,role="viewer")
        t=self.thread()
        for i in range(20):
            v,_=self.submit(t)
            life.cancel_turn(user=self.owner,org_id=self.org.pk,thread_id=t["id"],turn_id=v["id"],
                             expected_version=v["version"],idempotency_key=uuid4())
        life.delete_thread(user=self.owner,org_id=self.org.pk,thread_id=t["id"],expected_version=21,idempotency_key=uuid4())
        tasks.purge_assistant_content()
        with self.assertRaises(life.Quota):self.submit(self.thread(org=self.org2),org=self.org2)
        self.assertEqual(Turn.objects.count(),20)
        self.assertFalse(Turn.objects.exclude(request_box=None).exists())


_REAL_DISPATCH=tasks.dispatch
