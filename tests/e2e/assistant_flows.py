"""Genuine Stage 08 UI with real session, CSRF, worker, PG and storage (no request mocks).
Only synthetic accounts. Failures show journey and public line/type, never payloads or traces.
"""
from contextlib import contextmanager
from datetime import timedelta
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from time import monotonic
import traceback
from uuid import UUID

from playwright.sync_api import expect, sync_playwright
from assistant_manifest import JOURNEYS, STATES, WIDTHS
from foundation_support import BASE, SCREENSHOTS, accept, company, invite, register
from import_flows import stopped_worker
from banking_flows import http
from relationship_flows import acct,record
from reporting_fixture import DATE,allocate,as_of,attest,capture,commitment,get,observe,scope,seed
from fx_flows import direct_fx

ORACLE=json.loads((Path(__file__).resolve().parents[1]/"fixtures/stage-08-assistant-finance-oracle.json").read_text())
CASE="bootstrap"; FINISHED=[]; SHOTS=set()
BROWSER_HOME=Path(__file__).resolve().parent


@contextmanager
def journey(name):
    global CASE
    assert name in JOURNEYS and name not in FINISHED
    CASE=name
    yield
    FINISHED.append(name)
    print("ASSISTANT FLOW passed:",name,flush=True)


def button(el,txt): return el.get_by_role("button",name=txt,exact=True)


def shot(p,state,marker):
    assert state in STATES and state not in SHOTS
    prior=p.viewport_size
    for w in WIDTHS:
        p.set_viewport_size({"width":w,"height":844 if w==390 else 900})
        p.evaluate("()=>new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r)))")
        expect(marker).to_be_visible()
        assert p.evaluate("document.documentElement.scrollWidth<=window.innerWidth"), f"Horizontal overflow: {state}/{w}"
        assert p.locator("input[type=password]").evaluate_all("(xs)=>xs.every(x=>!x.value)")
        assert p.locator(".as-value,.as-facts li,.as-actions button,.as-question").evaluate_all(
            "(xs)=>xs.every(x=>!x.getClientRects().length||!x.clientWidth||x.scrollWidth<=x.clientWidth+2)")
        p.screenshot(path=str(SCREENSHOTS/f"assistant-{state}-{w}.png"),animations="disabled",
                     full_page=not p.get_by_role("dialog").is_visible())
    p.set_viewport_size(prior);SHOTS.add(state)


def fixture(op,org,extra=None):
    assert os.environ.get("FINORA_DISPOSABLE_ASSISTANT_E2E")=="1"
    cmd=(["docker","compose","exec","-T","-e","FINORA_DISPOSABLE_ASSISTANT_E2E=1","api","python","-"]
         if not os.getenv("FINORA_TEST_MANAGE") else [os.environ.get("FINORA_TEST_PYTHON","python"),"-"])
    inp=(BROWSER_HOME/"assistant_disposable_fixture.py").read_bytes()
    r=subprocess.run(cmd+[op,str(UUID(org))]+([extra] if extra else []),input=inp,capture_output=True,timeout=60)
    assert r.returncode==(73 if op=="abandon" else 0),"Disposable fixture failed: "+op
    v=r.stdout.decode().strip()
    if op=="digest":assert re.fullmatch(r"[a-f0-9]{64}",v)
    if op=="short-capture":
        org_id,snapshot_id=v.split(":");assert all(str(UUID(x))==x for x in (org_id,snapshot_id))
    return v


def visit(p,org):
    p.goto(f"{BASE}/o/{org}/assistant")
    expect(p.get_by_role("heading",name="Financial assistant",exact=True)).to_be_visible(timeout=25000)


def setscope(p,params=None):
    params=DATE if params is None else params
    button(p,"Review scope").click()
    d=p.get_by_role("dialog",name="Financial scope")
    if "snapshot_id" in params:
        d.get_by_label("Context",exact=True).select_option("captured")
        d.get_by_label("Report snapshot ID").fill(params["snapshot_id"])
    else:
        d.get_by_label("Context",exact=True).select_option("current")
        d.get_by_label("From (inclusive)").fill(params.get("from",DATE["from"]))
        d.get_by_label("To (exclusive)").fill(params.get("to_exclusive",DATE["to_exclusive"]))
        d.get_by_label("Currency display").select_option(params.get("display","native"))
        aux={"as_of":"Obligation as-of date","suggestion_id":"Existing rule suggestion ID","transaction_id":"Transaction ID for FX or rule details","metric":"Comparison metric"}
        if any(x in params for x in aux):
            d.locator("summary").filter(has_text="Additional scope").click()
            for k,label in aux.items():
                if k in params:
                    if k=="metric":d.get_by_label(label).select_option(params[k])
                    else:d.get_by_label(label).fill(params[k])
    button(d,"Apply scope").click();expect(d).not_to_be_visible()


def queue(p,question,*,code=202):
    p.get_by_label("Your question",exact=True).fill(question)
    with p.expect_response(lambda r:r.request.method=="POST" and r.url.endswith("/turns"),timeout=35000) as sent:
        button(p,"Ask question").click()
    r=sent.value
    assert r.status==code, f"Question returned {r.status} instead of {code}"
    if code!=202:return
    v=r.json();assert v["state"]=="queued" and str(UUID(v["id"]))==v["id"]
    return v


def path(row):
    return "assistant/threads/"+str(UUID(row["thread_id"]))+"/turns/"+str(UUID(row["id"]))


def done(p,o,row,*,state="ready",timeout=95):
    end=monotonic()+timeout
    while monotonic()<end:
        t=http(p,o,path(row))
        if t["state"]==state:break
        assert t["state"] in {"queued","processing"},f"Unexpected terminal state: {t['state']}/{t.get('error_code')}"
        p.wait_for_timeout(400)
    else:raise AssertionError("Timed out waiting for the actual worker")
    if state=="ready":
        a=t["answer"]; assert isinstance(a,dict)
        expect(p.get_by_role("article",name="Selected question").get_by_text("Answer ready",exact=True)).to_be_visible(timeout=20000)
        facts=a["facts"]; assert len(facts)<=50
        keys={f["key"] for f in facts}; assert len(keys)==len(facts) and all(
            b["fact_key"] in keys for b in a["blocks"] if b.get("fact_key"))
        # Resolve *actual* references as an authenticated actor, not model-provided hyperlinks.
        src=http(p,o,path(row)+"/evidence")
        assert src["total"]==len(src["items"])==len(facts)
        assert {v["handle"] for v in src["items"]}=={f["handle"] for f in facts}
        assert all(v["href"].startswith(f"/o/{o}/") for v in src["items"])
        assert all(f["kind"]=="unavailable" if f["value"] is None else f["kind"]!="unavailable" for f in facts)
        assert all(f["unit"] and f["status"] and f["policy"] and f["scope"]["scope_fingerprint"]
                   and "reason_codes" in f and "data_revision" in f for f in facts)
    return t


def ask(p,o,q,params=None):
    visit(p,o);setscope(p,params)
    before=fixture("digest",o)
    row=queue(p,q); t=done(p,o,row)
    assert before==fixture("digest",o), "Read-only answer changed financial data"
    return t


def fact(t,metric,unit,value,**ctx):
    out=[f for f in t["answer"]["facts"] if f["metric"]==metric and f["unit"]==unit
         and all(f["scope"].get(k)==v for k,v in ctx.items())]
    assert len(out)==1 and out[0]["value"]==value,"Literal or scope mismatch on "+metric+"/"+unit
    return out[0]


def show(p,text):
    return p.locator("main").get_by_text(text,exact=True).first


def local(b):
    _,p,email=register(b,"assistant-owner");o=company(p,"Synthetic assistant primary")
    with journey("no-accounts"):
        visit(p,o)
        empty=p.get_by_role("heading",name="No financial accounts yet")
        expect(empty).to_be_visible();shot(p,"empty",empty)
        t=ask(p,o,"How much cash do we have?")
        assert not any(f["unit"]=="USD" and f["value"] is not None for f in t["answer"]["facts"])
    bank,till,_=seed(p,o);check=attest(p,o,bank,"1255");attest(p,o,till,"100")
    with journey("canonical-operating"):
        t=ask(p,o,"What was our cash-basis surplus?")
        a=ORACLE["A"]
        for m,v in (("revenue",a["operating_revenue"]),("expense",a["operating_expense"]),("surplus",a["known_surplus"])):
            assert fact(t,m,"USD",v)["kind"]=="complete"
        fact(t,"margin_percent","percent",a["complete_margin_percent"])
        expect(show(p,"USD 105.00")).to_be_visible()
        shot(p,"complete",show(p,"USD 105.00"))
    with journey("keyboard-mobile-citations"):
        p.set_viewport_size({"width":390,"height":844})
        trigger=button(p,"View sources");trigger.focus();p.keyboard.press("Enter")
        d=p.get_by_role("dialog",name="Answer sources");expect(d).to_be_visible()
        expect(d.get_by_role("link").first).to_be_visible(timeout=15000)
        assert d.evaluate("e=>e.contains(document.activeElement)")
        p.keyboard.press("Tab");assert d.evaluate("e=>e.contains(document.activeElement)")
        p.keyboard.press("Escape");expect(d).not_to_be_visible();expect(trigger).to_be_focused()
        p.set_viewport_size({"width":1440,"height":900})
    with journey("period-comparison"):
        t=ask(p,o,"Compare this period with the previous period.",DATE|{"display":"base_flow","metric":"surplus"})
        fact(t,"current.surplus","USD","105.00")
        assert fact(t,"percent_change.surplus","percent",None)["kind"]=="unavailable"
        shot(p,"comparison",p.get_by_role("region",name="Evidence answer"))
        # Separate organization: previously out-of-scope examples cannot inflate canonical April.
        oc=company(p,"Synthetic assistant comparable dates")
        ac=acct(p,oc,"Comparison bank",opening="1000")
        for n in (1,2):
            record(p,oc,ac,"100" if n==1 else "200","Synthetic daily revenue","operating_revenue",day=f"{n:02d}")
        for n,ending in ((1,"1100.00"),(2,"1300.00")):
            sc={"account_id":ac["id"],"period_start":f"2024-04-{n:02d}","period_end":f"2024-04-{n+1:02d}"}
            from urllib.parse import urlencode
            fp=http(p,oc,"reconciliations/coverage?"+urlencode(sc))["fingerprint"]
            http(p,oc,"reconciliations/coverage",sc|{"reason":"All daily evidence reviewed",
                 "source_reference":"Synthetic daily register","source_type":"manual"},etag='"'+fp+'"')
            obs=observe(p,oc,sc,ending)
            http(p,oc,"reconciliations/"+obs["id"]+"/review",{"reason":"Independent daily observation reviewed"},
                 etag='"'+obs["fingerprint"]+'"')
        t=ask(p,oc,"Compare this period with the previous period.",{"from":"2024-04-02","to_exclusive":"2024-04-03","display":"base_flow","metric":"net"})
        fact(t,"current.net","USD","200.00");fact(t,"previous.net","USD","100.00")
        fact(t,"change.net","USD","100.00");fact(t,"percent_change.net","percent","100.00")
        expect(show(p,"100.00%")).to_be_visible()
    with journey("variance-source-gap"):
        delta=observe(p,o,scope(bank),"1254",corrects=check["snapshot_id"])
        assert delta["variance"]=="-1.00"
        t=ask(p,o,"Explain the reconciliation variance.")
        f=fact(t,"variance","USD",ORACLE["A"]["counterexample"]["variance"],account_id=bank["id"])
        assert "VARIANCE" in f["reason_codes"]
        shot(p,"variance",p.get_by_role("region",name="Evidence answer"))
    with journey("native-currencies"):
        eur=acct(p,o,"Synthetic euro bank",ccy="EUR")
        first=record(p,o,eur,"100","Synthetic euro 1","operating_revenue")
        second=record(p,o,eur,"20","Synthetic euro 2","operating_revenue",day="02")
        t=ask(p,o,"Show my cash balances.")
        fact(t,"closing","EUR","120.00");fact(t,"closing","USD","1355.00")
        assert not any(f["scope"].get("group")=="base_flow" for f in t["answer"]["facts"])
        shot(p,"foreign",p.get_by_role("region",name="Evidence answer"))
    with journey("missing-fx"):
        t=ask(p,o,"Which exchange rates are missing?",DATE|{"transaction_id":second["id"]})
        fact(t,"fx.missing_count","count","1");fact(t,"posting.base_amount","USD",None)
        fact(t,"posting.native_amount","EUR","20.00")
    with journey("captured-versus-current"):
        q=DATE|{"account_id":[eur["id"]],"display":"base_flow"}
        snap=capture(p,o,get(p,o,"cash-flow",q)); assert direct_fx(p,o,second,rate="1.20")==201
        t=ask(p,o,"How much money came in and went out?",{"snapshot_id":snap["id"]})
        fact(t,"net","USD",ORACLE["C"]["captured_known_base"])
        assert get(p,o,"cash-flow",q)["base_flow"]["net"]==ORACLE["C"]["current_known_base"]
        assert all(x["source_mode"]=="captured" for x in http(p,o,path(t)+"/evidence")["items"])
    with journey("overdue-commitments"):
        ob=commitment(p,o,"120.00",due=(as_of()-timedelta(days=4)).isoformat())
        t=ask(p,o,"Which obligations are overdue?",DATE|{"as_of":as_of().isoformat()})
        fact(t,"overdue_amount","USD","120.00",direction="receivable")
        shot(p,"obligations",p.get_by_role("region",name="Evidence answer"))
    with journey("rule-explanation"):
        source=record(p,o,bank,"-6","Synthetic studio hosting")
        cat=http(p,o,"categories",{"name":"Synthetic office expense","kind":"operating_expense"})
        http(p,o,"automation/rules",{"name":"Synthetic hosting","priority":20,"field":"description",
          "operator":"contains","literal":"studio hosting","sign":"negative","currency":"USD",
          "category_id":cat["id"],"reason":"Reviewed virtual office charges"})
        hint=http(p,o,"automation/suggestions/preview",{"transaction_id":source["id"]},etag='"'+str(source["revision"])+'"')
        assert hint["state"]=="suggested"
        t=ask(p,o,"Why did this rule match?",DATE|{"suggestion_id":hint["id"]})
        fact(t,"rule.state","state","suggested");fact(t,"rule.matches","count","1")
        assert http(p,o,"transactions/"+source["id"])["current_revision"]==source["current_revision"]
        shot(p,"rules",p.get_by_role("region",name="Evidence answer"))
    with journey("ambiguous-follow-up"):
        # Submit in the same visible conversation so the app sends its legitimate parent id.
        setscope(p,DATE)
        row=queue(p,"What about last month?");t=done(p,o,row)
        assert t["answer"]["outcome"]=="clarification" and not t["answer"]["facts"]
        shot(p,"clarification",p.get_by_role("heading",name="Clarification needed"))
    with journey("read-only-action"):
        t=ask(p,o,"Approve all bank transactions.")
        assert t["answer"]["outcome"]=="unsupported" and not t["answer"]["facts"]
        expect(p.get_by_role("heading",name="Outside this assistant’s scope")).to_be_visible()
    with journey("cancel-and-recover"):
        visit(p,o);setscope(p,DATE);prior=fixture("digest",o)
        with stopped_worker():
            r=queue(p,"Show my cash balances.")
            expect(button(p,"Cancel question")).to_be_visible()
            shot(p,"queued",button(p,"Cancel question"))
            # A second legitimate request is denied atomically while the actor has an active question.
            http(p,o,"assistant/threads/"+r["thread_id"]+"/turns",{"question":"Show the cash flow.","scope":DATE},expected=(429,))
            with p.expect_response(lambda x:x.request.method=="POST" and x.url.endswith("/cancel")) as got:
                button(p,"Cancel question").click()
            assert got.value.status==200
        done(p,o,r,state="canceled")
        visit(p,o);setscope(p)
        with stopped_worker():
            r=queue(p,"Show my cash balances.");fixture("abandon",o,r["id"])
            assert http(p,o,path(r))["state"]=="processing"
        t=done(p,o,r,timeout=120);assert int(fixture("attempts",o,r["id"]))>=2
        assert prior==fixture("digest",o)
    with journey("expired-source"):
        expired_org,short=fixture("short-capture",o,email).split(":")
        visit(p,expired_org);setscope(p,{"snapshot_id":short})
        row=queue(p,"Show my cash balances.");t=done(p,expired_org,row)
        fact(t,"closing","USD","7.00");expect(show(p,"USD 7.00")).to_be_visible()
        expect(p.get_by_text(re.compile("Source expired|source or conversation has expired",re.I)).first).to_be_visible(timeout=75000)
        assert not show(p,"USD 7.00").is_visible()
        http(p,expired_org,path(row),expected=(410,));http(p,expired_org,path(row)+"/evidence",expected=(410,))
        shot(p,"expired",p.get_by_text(re.compile("Source expired|source or conversation has expired",re.I)).first)
    _,v,ve=register(b,"assistant-viewer");accept(v,invite(p,o,ve,"viewer"))
    with journey("private-owner-denial"):
        t=ask(v,o,"What cash is on hand in this scope?")
        http(p,o,path(t),expected=(404,));http(p,o,path(t)+"/evidence",expected=(404,))
        # A valid capture belonging to the viewer is not usable by the owner.
        vs=capture(v,o,get(v,o,"cash-flow",DATE))
        visit(p,o);setscope(p,{"snapshot_id":vs["id"]});queue(p,"What is the net cash movement?",code=404)
        notice=p.get_by_role("alert").filter(has_text=re.compile("Access denied|unavailable",re.I)).first
        shot(p,"denied",notice)
    with journey("revoke-queued-actor"):
        visit(v,o);setscope(v)
        with stopped_worker():
            blocked=queue(v,"Show my cash balances.")
            membership=http(v,o,"my-membership")
            http(p,o,"memberships/"+membership["id"],{"revoke":True},method="PATCH")
            http(v,o,path(blocked),expected=(403,404))
        http(p,o,path(blocked),expected=(404,));http(v,o,path(blocked)+"/evidence",expected=(403,404))
    with journey("delete-private-history"):
        t=ask(p,o,"Show my cash balances.");before=fixture("digest",o)
        button(p,"Conversation history").click();hist=p.get_by_role("dialog",name="Conversation history")
        expect(hist.locator(".as-history-item").first).to_be_visible()
        shot(p,"history",hist);p.keyboard.press("Escape")
        button(p,"Delete conversation").click();d=p.get_by_role("dialog",name="Delete conversation?")
        with p.expect_response(lambda x:x.request.method=="DELETE" and "/assistant/threads/" in x.url) as resp:
            button(d,"Delete this conversation").click()
        assert resp.value.status==204
        expect(p.get_by_text("Conversation deleted. Financial records were not changed.")).to_be_visible()
        http(p,o,path(t),expected=(404,));http(p,o,path(t)+"/evidence",expected=(404,))
        assert before==fixture("digest",o)
    with journey("workspace-switch"):
        other=company(p,"Synthetic assistant neighbor");visit(p,other)
        expect(p.get_by_role("heading",name="No financial accounts yet")).to_be_visible()
        http(p,other,path(t),expected=(404,));http(p,other,path(t)+"/evidence",expected=(404,))
        button(p,"Conversation history").click()
        expect(p.get_by_role("dialog",name="Conversation history").get_by_text("No private conversations.")).to_be_visible()


def fallback(b):
    _,p,_=register(b,"assistant-fallback");o=company(p,"Synthetic assistant fallback")
    a=acct(p,o,"Synthetic fallback bank",opening="7.00")
    with journey("provider-fallback"):
        t=ask(p,o,"Show my cash balances.")
        assert t["answer"]["provider_mode"]=="deterministic" and t["answer"]["fallback_code"]=="PROVIDER_REFUSAL"
        fact(t,"closing","USD","7.00")
        notice=p.get_by_text(re.compile("Deterministic fallback",re.I)).first;shot(p,"fallback",notice)


def disabled(b):
    _,p,_=register(b,"assistant-disabled");o=company(p,"Synthetic assistant disabled")
    with journey("quota-or-disabled"):
        visit(p,o)
        expect(p.get_by_role("heading",name="Assistant disabled")).to_be_visible()
        assert not p.get_by_label("Your question").count()
        caps=http(p,o,"assistant/capabilities");assert caps["enabled"] is False and not caps["external_enabled"]
        assert http(p,o,"assistant/threads",{},expected=(503,))
        assert get(p,o,"cash-flow")["status"]=="incomplete"


def main():
    if (os.getenv("FINORA_DISPOSABLE_ASSISTANT_E2E")!="1" or sys.flags.optimize or BASE!="http://localhost:3000"
        or len(sys.argv)!=2 or sys.argv[1] not in {"local","fallback","disabled"}):
        raise SystemExit("Require a marked disposable localhost stack, active assertions and phase.")
    phase=sys.argv[1];out=SCREENSHOTS/"assistant-journeys.json"
    prior=[] if phase=="local" else json.loads(out.read_bytes())
    try:
        with sync_playwright() as pw:
            options={"headless":True}
            if binary:=os.getenv("FINORA_TEST_CHROMIUM"):options["executable_path"]=binary
            browser=pw.chromium.launch(**options)
            try:{"local":local,"fallback":fallback,"disabled":disabled}[phase](browser)
            finally:browser.close()
        assert not set(prior)&set(FINISHED)
        allrows=prior+FINISHED
        if phase=="disabled":assert len(allrows)==len(JOURNEYS) and set(allrows)==JOURNEYS
        out.write_text(json.dumps(allrows))
    except Exception as exc:
        lines=[f"{Path(f.filename).name}:{f.lineno}" for f in traceback.extract_tb(exc.__traceback__)
               if Path(f.filename).name in {"assistant_flows.py","assistant_manifest.py","assistant_disposable_fixture.py"}]
        raise SystemExit(f"Assistant browser failure: phase={phase}, case={CASE}, {type(exc).__name__}, lines={','.join(lines)}") from None


if __name__=="__main__":main()
