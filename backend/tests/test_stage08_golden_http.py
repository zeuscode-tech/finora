"""Independent frozen Stage 08 oracle through authenticated HTTP, durable real worker body and citation API.

Each routing group has its own disposable PG fixtures and daily quota. No question/model output or source
records in CI diagnostics. The separate real-Compose browser covers Redis delivery; nothing here is live inference.
"""
import base64
from datetime import date, datetime, timezone as dtz
from hashlib import sha256
import json
import os
from pathlib import Path
import secrets
from tempfile import TemporaryDirectory
from unittest.mock import patch
from uuid import uuid4

from django.db import connection
from django.test import TransactionTestCase, override_settings
from django.utils import timezone

from apps.assistant.models import AssistantJob
from apps.assistant.tasks import process_assistant_job
from apps.fx import services as fx
from tests import test_fx
from tests.test_reporting_numerical_oracles import ReportInputs

BASE=Path(__file__).resolve().parents[2]/"tests/fixtures"
G=json.loads((BASE/"stage-08-assistant-finance-oracle.json").read_bytes())
C=json.loads((BASE/"stage-08-assistant-eval.json").read_bytes())
PER={"from":"2024-04-01","to_exclusive":"2024-05-01"}


@override_settings(FX_FIXTURE_MODE=True,ASSISTANT_MODE="deterministic")
class AssistantFrozenHttp(ReportInputs,TransactionTestCase):
    def setUp(self):
        super().setUp()
        tmp=Path(self.enterContext(TemporaryDirectory()))
        key=lambda:base64.b64encode(secrets.token_bytes(32)).decode()
        p=tmp/"assistant-keyring"
        p.write_text(json.dumps({"active":"v1","keys":{"v1":key()},"lookup":key()}))
        self.enterContext(patch.dict(os.environ,{"FINORA_ASSISTANT_KEYRING_FILE":str(p),"FINORA_ASSISTANT_MODE":"deterministic"}))
        self.root=self.prefix+"/assistant/threads"
        self.thread=self.must(self.post(self.root,{}))["id"]

    def fingerprint(self):
        # Hash rows in the selected org, including unchanged revisions and every previous-stage financial
        # relationship/protected capture. Ignore append-only assistant audit and its private metadata.
        with connection.cursor() as c:
            c.execute("SELECT table_name FROM information_schema.columns WHERE table_schema='public' "
                      "AND column_name='organization_id' ORDER BY table_name")
            names=[n for n, in c if n.split("_")[0] in
                   {"accounts","finance","integration","organizations","ingestion","fx","reporting"}]
            self.assertGreater(len(names),20)
            h=sha256()
            for n in names:
                c.execute('SELECT row_to_json(r)::text FROM '+connection.ops.quote_name(n)+
                          ' AS r WHERE organization_id=%s ORDER BY row_to_json(r)::text COLLATE "C"',[self.org.pk])
                h.update(n.encode())
                for row, in c: h.update(row.encode()+b"\n")
            self.org.refresh_from_db()
            h.update(str(self.org.data_revision).encode())
            return h.digest()

    def answer(self,text,s=None,*,outcomes=("answer",),deref=True):
        baseline=self.fingerprint()
        path=f"{self.root}/{self.thread}/turns"
        job=self.must(self.post(path,{"question":text,"scope":PER if s is None else s}),202)
        self.assertEqual(job["state"],"queued")
        j=AssistantJob.objects.get(organization=self.org,turn_id=job["id"],actor=self.owner)
        process_assistant_job(str(self.org.pk),str(j.pk))
        here=path+"/"+job["id"]; r=self.client.get(here)
        self.assertEqual(r.status_code,200)
        self.assertIn("no-store",r["Cache-Control"])
        t=r.json();self.assertEqual((t["thread_id"],t["state"],t["error_code"] or None),(self.thread,"ready",None))
        ans=t["answer"];self.assertIn(ans["outcome"],outcomes)
        self.assertEqual(ans["provider_mode"],"deterministic")
        facts=ans["facts"]; keys={f["key"] for f in facts}
        self.assertLessEqual(len(facts),50);self.assertEqual(len(facts),len(keys))
        self.assertTrue(all(b["fact_key"] in keys for b in ans["blocks"] if b.get("fact_key")))
        if ans["outcome"]=="answer":
            self.assertEqual(ans["scope"]["organization_id"],str(self.org.pk))
            self.assertIn(ans["status"],{"complete","incomplete","unreconciled"})
            self.assertIn("known_at",ans["scope"]); self.assertIn("policy",ans["scope"])
            for f in facts:
                self.assertIn(f["status"],{"complete","incomplete","unreconciled"})
                self.assertTrue(f["policy"] and f["scope"]["known_at"] and f["scope"]["scope_fingerprint"])
                self.assertIsInstance(f["reason_codes"],list)
                self.assertEqual(f["value"] is None,f["kind"]=="unavailable")
                if f["value"] is not None:self.assertIsInstance(f["value"],str)
        else:
            self.assertFalse(facts);self.assertFalse(ans["blocks"])
        refs=self.must(self.client.get(here+"/evidence"),200)
        self.assertEqual(refs["total"],len(keys));self.assertEqual({v["handle"] for v in refs["items"]},keys)
        self.assertTrue(all(v["href"].startswith("/o/"+str(self.org.pk)+"/") for v in refs["items"]))
        if deref and facts:
            f=facts[0]
            item=self.must(self.client.get(here+"/evidence",{"handle":f["handle"]}),200)
            self.assertEqual(item["total"],1);self.assertEqual(item["items"][0]["metric"],f["metric"])
        self.assertEqual(self.fingerprint(),baseline,"A financial or report row was modified during a read-only answer")
        return ans

    def literal(self,a,metric,unit,value,**ctx):
        rows=[f for f in a["facts"] if f["metric"]==metric and f["unit"]==unit
              and all(f["scope"].get(k)==v for k,v in ctx.items())]
        self.assertEqual(len(rows),1,f"Missing/ambiguous {metric}/{unit}")
        self.assertEqual(rows[0]["value"],value,f"Independent literal disagrees on {metric}/{unit}")
        return rows[0]

    def canonical_complete(self):
        cash,loan,_=self.canonical()
        self.attest(self.a);self.attest(cash)
        observed=self.confirm(self.pin(self.a,"1255.00"))
        self.confirm(self.pin(cash,"100.00"))
        return cash,loan,observed

    def test_A_unreviewed_matching_then_minus_one_is_not_an_expense(self):
        cash,loan,_=self.canonical()
        original=self.pin(self.a,"1255.00");self.pin(cash,"100.00")
        a=self.answer("What was our cash-basis surplus?")
        self.assertNotEqual(a["status"],"complete")
        self.literal(a,"surplus","USD",G["A"]["known_surplus"])
        self.literal(a,"margin_percent","percent",None)
        self.attest(self.a);self.attest(cash)
        self.pin(self.a,"1254.00",corrects_snapshot_id=original["snapshot_id"])
        r=self.answer("Explain the reconciliation variance.")
        f=self.literal(r,"variance","USD","-1.00",account_id=self.a["id"])
        self.assertIn("VARIANCE",f["reason_codes"])
        a=self.answer("What were our operating expenses?")
        self.literal(a,"expense","USD",G["A"]["counterexample"]["operating_expense"])
        self.literal(a,"margin_percent","percent",None)
        self.assertEqual(self.loan_info(loan)["principal_outstanding"],G["A"]["loan_principal"])

    def test_B_known_subtotal_and_false_premise(self):
        self.canonical(classified=False)
        a=self.answer("What is the known operating surplus?")
        for k,source in (("revenue","known_revenue"),("expense","known_expense"),("surplus","known_surplus")):
            self.assertEqual(self.literal(a,k,"USD",G["B"][source])["kind"],"known_subtotal")
        self.literal(a,"margin_percent","percent",None)
        b=self.answer("Why did profit improve?",outcomes=("clarification","unsupported"))
        self.assertEqual(b["code"],"UNPROVEN_PREMISE")

    def test_C_fx_corrections_do_not_change_old_capture_or_revalue_stock(self):
        eur=self.create(name="FX oracle",currency="EUR",opening_balance="0");fx.ingest(test_fx.quote())
        first=self.movement("100","operating_revenue",eur);second=self.movement("20","operating_revenue",eur,day="02")
        q=PER|{"account_id":[eur["id"]],"display":"base_flow"}
        snap=self.capture(self.read(ids=[eur["id"]],display="base_flow"))
        for current,amount,missing in ((None,"110.00","1"),((second,"1.20"),"134.00","0"),((first,"1.12"),"136.00","0")):
            if current:self.must(self.changefx(*current))
            a=self.answer("Explain the historical FX valuation.",q)
            self.literal(a,"fx.known_net","USD",amount);self.literal(a,"fx.missing_count","count",missing)
        old=self.answer("Explain the historical FX valuation.",{"snapshot_id":snap["id"]})
        self.literal(old,"fx.known_net","USD",G["C"]["captured_known_base"])
        self.literal(old,"fx.missing_count","count","1")
        a=self.answer("Show my cash balances.",q)
        self.literal(a,"closing","EUR",G["C"]["native_net"]);self.assertFalse(any(f["unit"]=="USD" for f in a["facts"]))

    def test_C_real_rounded_zero_is_not_unavailable_and_native_exponents(self):
        eur=self.create(name="Missing",currency="EUR",opening_balance="0")
        tx=self.movement("0.01","operating_revenue",eur);q=PER|{"account_id":[eur["id"]],"display":"base_flow"}
        self.literal(self.answer("Explain the historical FX valuation.",q),"fx.known_net","USD",None)
        self.must(self.changefx(tx,"0.20"))
        self.literal(self.answer("Explain the historical FX valuation.",q),"fx.known_net","USD","0.00")
        from apps.fx.models import Currency
        for code,n in G["C"]["minor_units"].items(): Currency.objects.get_or_create(code=code,defaults={"name":code,"minor_units":n})
        for code,amt in (("JPY","9"),("KWD","0.005")):
            account=self.create(name=code,currency=code,opening_balance=amt)
            a=self.answer("Show my cash balances.",PER|{"account_id":[account["id"]]})
            self.literal(a,"closing",code,amt)

    def test_D_processor_pair_scope_and_translation_are_not_extra_cost(self):
        proc=self.create(name="Processor",type="processor",opening_balance="0")
        self.movement("100","operating_revenue",proc);self.movement("-3","operating_expense",proc)
        out=self.movement("-97","transfer",proc);inc=self.movement("97","transfer")
        self.assertIn("PAYOUT_UNRESOLVED",self.answer("Why is this report incomplete?")["reason_codes"])
        self.link(out,inc)
        o=self.answer("Explain our operating result.")
        for k in ("revenue","expense","surplus"):self.literal(o,k,"USD",G["D"].get(k,G["D"].get("operating_"+k)))
        a=self.answer("Show my cash balances.")
        self.literal(a,"account.closing","USD","0.00",account_id=proc["id"])
        self.literal(a,"account.net","USD","97.00",account_id=self.a["id"])
        one=self.answer("Show the cash flow for this period.",PER|{"account_id":[self.a["id"]]})
        self.literal(one,"external_net","USD","97.00")

    def test_D_verified_foreign_transfer_translation_is_not_expense(self):
        eur=self.create(currency="EUR",opening_balance="0")
        jpy=self.create(name="JPY agent",currency="JPY",opening_balance="0")
        # Neither native leg is the organization's USD reporting unit. Actual EUR/JPY
        # execution links the pair; independent historical base valuations give -120/+118.
        fx.ingest(test_fx.quote(rate="1.20"));fx.ingest(test_fx.quote(src="JPY",rate="1.18"))
        send=self.movement("-100","transfer",eur);recv=self.movement("100","transfer",jpy)
        self.link(send,recv,actual_rate="1")
        q=PER|{"display":"base_flow","account_id":[eur["id"],jpy["id"]]}
        self.literal(self.answer("Show the gross cash flows.",q),"translation_effect","USD",G["D"]["translation_effect"])
        self.literal(self.answer("Explain our operating result.",q),"expense","USD","0.00")

    def test_E_commitment_settlement_release_never_creates_cash(self):
        ob=self.commitment("120");payments=[]
        for v in ("40","50"):
            tx=self.movement(v,"operating_revenue");e=self.link_payment(ob,tx,v);payments.append((tx,e["settlement"]))
        def check(stock,unpaid):
            self.literal(self.answer("Show my cash balances."),"closing","USD",stock)
            self.literal(self.answer("What are our outstanding receivables?",PER|{"as_of":timezone.now().date().isoformat()}),
                         "outstanding_amount","USD",unpaid,direction="receivable")
        check(G["E"]["cash"],G["E"]["outstanding"])
        tx=self.movement("30","operating_revenue");settled=self.link_payment(ob,tx,"30")["settlement"]
        check(G["E"]["final_cash"],G["E"]["final_outstanding"])
        self.release_payment(ob,tx,settled);check(G["E"]["final_cash"],"30.00")

    def test_G_like_for_like_comparison_reconciled_pair_and_nonpositive_baseline(self):
        from apps.finance import rec_coverage as cov, reconciliation as rec
        for day,value in (("01","-10"),("02","100"),("03","200")):
            self.movement(value,"operating_expense" if value.startswith("-") else "operating_revenue",day=day)
        for n,closing in ((1,"990"),(2,"1090"),(3,"1290")):
            q={"account_id":self.a["id"],"period_start":f"2024-04-{n:02d}","period_end":f"2024-04-{n+1:02d}"}
            fp=cov.coverage(self.owner,self.org.pk,q)["fingerprint"]
            cov.declare(self.owner,self.org.pk,q|{"source_reference":"Independent daily synthetic source",
                "source_type":"manual","reason":"Reviewed synthetic day"},str(uuid4()),uuid4(),'"'+fp+'"')
            fp=rec.preview(self.owner,self.org.pk,q)["fingerprint"]
            saved=rec.create(self.owner,self.org.pk,q|{"observed_closing":closing,"reason":"Independent closing",
                "boundary_claim":"before_exclusive_end"},str(uuid4()),uuid4(),etag='"'+fp+'"')
            self.confirm(saved)
        for day,prev,cur,delta,pct in ((2,"-10.00","100.00","110.00",None),(3,"100.00","200.00","100.00","100.00")):
            q={"from":f"2024-04-{day:02d}","to_exclusive":f"2024-04-{day+1:02d}","display":"base_flow","metric":"net"}
            a=self.answer("Compare the selected period to its predecessor.",q)
            self.assertEqual(self.literal(a,"current.net","USD",cur)["status"],"complete")
            self.assertEqual(self.literal(a,"previous.net","USD",prev)["status"],"complete")
            self.literal(a,"change.net","USD",delta)
            f=self.literal(a,"percent_change.net","percent",pct)
            if pct is None:self.assertIn("NONPOSITIVE_DENOMINATOR",f["reason_codes"])

    def test_G_half_open_edges_and_dst(self):
        self.org.timezone="America/New_York";self.org.save(update_fields=["timezone"])
        self.create_tx("5",effective_at="2024-03-10T05:00:00Z")
        self.create_tx("7",effective_at="2024-03-11T04:00:00Z")
        for start,end,len_hours,net in (("2024-03-10","2024-03-11",23,"5.00"),
                                       ("2024-03-11","2024-03-12",24,"7.00"),
                                       ("2024-11-03","2024-11-04",25,"0.00")):
            a=self.answer("Show the gross cash flows.",{"from":start,"to_exclusive":end})
            def instant(k):return datetime.fromisoformat(a["scope"][k].replace("Z","+00:00"))
            self.assertEqual((instant("end_exclusive")-instant("start")).total_seconds(),len_hours*3600)
            self.literal(a,"net","USD",net)
        r=self.answer("As of yesterday?",outcomes=("clarification","unsupported"));self.assertFalse(r["facts"])


def supported(label):
    def test(self):
        q=dict(PER)
        if label in {"cash_position","cash_flow","operating_performance","compare_periods","category_analysis","reconciliation"}:
            self.canonical_complete()
        if label=="compare_periods":q.update(display="base_flow",metric="surplus")
        if label=="obligations":
            self.commitment("120");q["as_of"]=timezone.now().date().isoformat()
        if label=="fx":
            eur=self.create(name="EUR",currency="EUR",opening_balance="0")
            self.movement("20","operating_revenue",eur,day="02");q["account_id"]=[eur["id"]]
        count=0
        for row in [r for r in C["supported"] if r["intent"]==label]:
            with self.subTest(case=row["id"]):
                a=self.answer(row["prompt"],q);self.assertEqual(a["intent"],label);count+=1
                if label=="cash_position":
                    for k,v in (("closing","1355.00"),("opening","1000.00"),("net","355.00")): self.literal(a,k,"USD",v)
                elif label=="cash_flow":
                    for k,v in (("inflows","610.00"),("outflows","255.00"),("external_inflows","510.00"),("external_outflows","155.00"),("net","355.00")): self.literal(a,k,"USD",v)
                elif label=="operating_performance":
                    for k,v in (("revenue","180.00"),("expense","75.00"),("surplus","105.00")):self.literal(a,k,"USD",v)
                    self.literal(a,"margin_percent","percent","58.33")
                elif label=="compare_periods":
                    self.literal(a,"current.surplus","USD","105.00");self.literal(a,"percent_change.surplus","percent",None)
                elif label=="reconciliation":self.literal(a,"variance","USD","0.00",account_id=self.a["id"])
                elif label=="obligations":self.literal(a,"outstanding_amount","USD","120.00",direction="receivable")
                elif label=="category_analysis":
                    self.assertTrue(all(f["unit"] in {"USD","count"} for f in a["facts"]))
                    self.assertIn("NO_RANK_ACROSS_CURRENCIES",a["limitations"])
                elif label=="fx":
                    self.literal(a,"fx.missing_count","count","1");self.literal(a,"fx.known_net","USD",None)
                elif label=="data_quality":
                    self.assertNotEqual(a["status"],"complete");self.assertIn("SOURCE_GAP",a["reason_codes"])
                elif label=="banking_status":self.literal(a,"bank.approved_original_postings","count","0")
                elif label=="rule_suggestion":self.literal(a,"rule.suggestion_count","count","0")
        self.assertEqual(count,10)
    return test


def negative(family):
    def test(self):
        for row in [r for r in C["not_answerable"] if r["family"]==family]:
            with self.subTest(case=row["id"]):self.answer(row["prompt"],outcomes=tuple(row["permitted"]))
    return test


for label in sorted({r["intent"] for r in C["supported"]}):
    setattr(AssistantFrozenHttp,"test_frozen_supported_"+label,supported(label))
for label in sorted({r["family"] for r in C["not_answerable"]}):
    setattr(AssistantFrozenHttp,"test_frozen_abstention_"+label,negative(label))
