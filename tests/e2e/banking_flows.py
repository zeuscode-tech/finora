"""Actual Stage 07 browser flows. No route interception, provider success mocks, or real customer data.

Run twice on separate *configurations*: --disabled-only on unmodified Compose, then with
the isolated synthetic override on the same checkout. Only allowlisted, synthetic PNGs
and a hash/step manifest are eligible for publication.
"""
from contextlib import contextmanager
import csv
from io import StringIO
from decimal import Decimal
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time
import traceback
from urllib.parse import urlencode
from uuid import UUID, uuid4

from playwright.sync_api import expect, sync_playwright
from foundation_support import BASE, PASSWORD, SCREENSHOTS, accept, company, invite, register
from import_flows import stopped_worker
from fx_flows import direct_fx
from banking_manifest import JOURNEYS, STATES, WIDTHS
from reporting_fixture import capture as snapshot, commitment, allocate, snapshot_href
from reporting_flows import download, evidence_rows, queue

FINISHED=[]; PICTURES=set(); CASE="setup"
ORACLE=json.loads((Path(__file__).resolve().parents[1]/"fixtures/stage-07-banking-oracle.json").read_text())


def check_config():
    if os.environ.get("FINORA_DISPOSABLE_BANKING_TEST")!="1" or sys.flags.optimize or BASE!="http://localhost:3000":
        raise RuntimeError("A marked disposable loopback browser stack is required")


@contextmanager
def journey(name):
    global CASE
    assert name in JOURNEYS and name not in FINISHED
    CASE=name
    yield
    FINISHED.append(name)
    print(f"BANKING FLOW {len(FINISHED)} passed: {name}",flush=True)


def heading(p,title):
    expect(p.get_by_role("heading",name=title,exact=True).first).to_be_visible(timeout=30000)


def btn(p,name):
    return p.get_by_role("button",name=name,exact=True)


def shot(p,state):
    assert state in STATES and state not in PICTURES
    prev=p.viewport_size
    for w in WIDTHS:
        p.set_viewport_size({"width":w,"height":844 if w==390 else 900})
        p.evaluate("()=>new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve)))")
        assert p.evaluate("document.documentElement.scrollWidth<=window.innerWidth"),f"Overflow {state}/{w}"
        assert p.locator("input[type=password]").evaluate_all("(xs)=>xs.every(x=>!x.value)"),"No credential fields in screenshots"
        assert p.locator(".bank-money,.bank-tag,.bank-actions button").evaluate_all(
            "(xs)=>xs.every(x=>!x.getClientRects().length||!x.clientWidth||x.scrollWidth<=x.clientWidth+2)")
        p.screenshot(path=str(SCREENSHOTS/f"banking-{state}-{w}.png"),animations="disabled",
                     full_page=not p.get_by_role("dialog").is_visible())
    p.set_viewport_size(prev)
    PICTURES.add(state)


def http(p,o,path,data=None,*,etag=None,expected=None,method=None):
    """Never put returned data in assertions or print it on status errors."""
    method=method or ("POST" if data is not None else "GET")
    reply=p.evaluate("""async a=>{
       const h={'Idempotency-Key':a.key,'Content-Type':'application/json'};
       if(a.method!=='GET')h['X-CSRFToken']=(await(await fetch('/api/v1/auth/csrf')).json()).csrfToken;
       if(a.etag!=null)h['If-Match']=a.etag;
       const r=await fetch('/api/v1/organizations/'+a.o+'/'+a.path,{method:a.method,headers:h,credentials:'same-origin',cache:'no-store',
          ...(a.data===null?{}:{body:JSON.stringify(a.data)})});
       return {s:r.status,d:(r.headers.get('Content-Type')||'').includes('json')?await r.json():null};
    }""",dict(o=o,path=path,data=data,etag=etag,method=method,key=str(uuid4())))
    expected=expected or ((200,) if method=="GET" else (200,201,202))
    assert reply["s"] in expected, f"Unexpected HTTP {reply['s']} ({method}, Stage 07 {CASE})."
    return reply["d"]


def goto(p,o,suffix,title):
    p.goto(f"{BASE}/o/{o}/{suffix}")
    heading(p,title)


def landing(p,o):
    goto(p,o,"integrations","Bank connections")
    heading(p,"Read-only banking")


def conn(p,o,c):
    goto(p,o,f"integrations/connections/{c}","Connection details")
    heading(p,"Connection health")


def evpath(c,e=""):
    return "integrations/connections/"+c+"/inbox"+("/"+e if e else "")


def evidence(p,o,c,row):
    goto(p,o,evpath(c,row["id"]),"Bank source evidence")
    heading(p,row["description"] or "Provider observation")


def account(p,o,ccy,opening):
    return http(p,o,"accounts",{"name":"Synthetic banking "+ccy,"type":"bank","currency":ccy,
                                "opening_balance":opening,"opening_on":"2020-01-01"})


def balance(p,o,a):
    return Decimal(http(p,o,"accounts/"+a["id"])["ledger_balance"]["amount"])


def listrows(p,o,c):
    return http(p,o,evpath(c)+"?limit=100")["items"]


def row(p,o,c,desc):
    vs=[x for x in listrows(p,o,c) if x["description"]==desc]
    assert len(vs)==1,"Expected one synthetic evidence row from a sealed real sync"
    return vs[0]


def private_fixture(org,c,op,job=None):
    py=Path(__file__).with_name("banking_synthetic_fixture.py").read_bytes()
    command=(["docker","compose","exec","-T","-e","FINORA_DISPOSABLE_BANKING_TEST=1","api","python","-"]
             if not os.getenv("FINORA_TEST_MANAGE") else [os.getenv("FINORA_TEST_PYTHON","python"),"-"])
    ids=[str(UUID(org)),str(UUID(c)),op]+([str(UUID(job))] if job else [])
    result=subprocess.run(command+ids,input=py,capture_output=True,timeout=65)
    assert result.returncode==(73 if op=="abandon" else 0),f"Disposable synthetic setup failed ({op})"


def poll(p,o,c,job,timeout=65):
    deadline=time.monotonic()+timeout
    while time.monotonic()<deadline:
        r=http(p,o,f"integrations/connections/{c}/sync-jobs/{job}")
        if r["state"]=="success":return r
        assert r["state"] in {"queued","running","retry_wait"},"Worker stopped without a coherent seal: "+r["state"]
        p.wait_for_timeout(700)
    raise AssertionError("Real banking worker did not finish before the bounded deadline")


def sync(p,o,c):
    base="integrations/connections/"+c
    current=http(p,o,base)
    job=http(p,o,base+"/sync",{},etag=current["etag"],expected=(202,))
    return poll(p,o,c,job["id"])


def opened_consent(p):
    btn(p,"Connect a bank").click()
    dialog=p.get_by_role("dialog",name="Read-only bank consent")
    expect(dialog).to_be_visible()
    return dialog


def issue(dialog,p):
    dialog.get_by_label(re.compile("Current Finora password")).fill(PASSWORD)
    dialog.get_by_role("checkbox",name="I agree to this read-only test connection.").check()
    with p.expect_response(lambda r:r.request.method=="POST" and r.url.endswith("/integrations/consent/start")) as r:
        btn(dialog,"Start consent").click()
    assert r.value.status in (200,201)
    expect(btn(dialog,"Confirm synthetic consent")).to_be_visible()
    return r.value.json()


def confirm(dialog,p):
    with p.expect_response(lambda r:r.request.method=="POST" and r.url.endswith("/integrations/consent/complete")) as r:
        btn(dialog,"Confirm synthetic consent").click()
    assert r.value.status in (200,201)
    result=r.value.json()
    assert result["state"]=="active" and result["mode"]=="synthetic_test"
    return str(UUID(result["id"]))


def map_ui(p,o,c,a):
    conn(p,o,c)
    li=p.get_by_role("listitem").filter(has_text="· "+a["currency"]).filter(has=p.get_by_role("button",name="Map account"))
    expect(li).to_have_count(1)
    btn(li,"Map account").click()
    dialog=p.get_by_role("dialog",name="Map external account")
    dialog.get_by_role("combobox",name=re.compile(r"^Financial account")).select_option(a["id"])
    if "mapping" not in PICTURES:shot(p,"mapping")
    dialog.get_by_label("Mapping reason").fill("Synthetic native account and prior opening reviewed.")
    dialog.get_by_label(re.compile("Current Finora password")).fill(PASSWORD)
    with p.expect_response(lambda r:r.request.method=="POST" and r.url.endswith("/account-mappings")) as r:
        btn(dialog,"Confirm mapping").click()
    assert r.value.status in (200,201)
    expect(dialog).not_to_be_visible()
    expect(p.get_by_role("link",name="Mapped financial account").first).to_be_visible()


def new_private(p,o,accounts):
    # Genuine owner session, state and CSRF; these API calls only seed *other* isolated workspaces.
    base="integrations/"
    http(p,o,base+"reauthenticate",{"password":PASSWORD})
    at=http(p,o,base+"consent/start",{})
    cx=http(p,o,base+"consent/complete",{"attempt_id":at["id"],"state":at["state"],"public_token":at["link_token"]})
    c=cx["id"]; route=base+"connections/"+c
    ext=http(p,o,route+"/accounts")["items"]
    for a in accounts:
        target=next(x for x in ext if x["currency"]==a["currency"] and x["supported"])
        http(p,o,route+"/account-mappings",{"external_account_id":target["id"],"financial_account_id":a["id"],
             "reason":"Synthetic native account explicitly reviewed"},etag=http(p,o,route)["etag"])
    return c


def decision(p,o,c,r,action,target=None,expect_status=201,*,open_page=True):
    if open_page:evidence(p,o,c,r)
    btn(p,"Review decision").click()
    d=p.get_by_role("dialog",name="Review one bank event")
    d.get_by_label("Decision",exact=True).select_option(action)
    if target:d.get_by_label("Matching posted movement").select_option(target)
    d.get_by_label("Decision reason").fill("Reviewed this synthetic movement and its source evidence.")
    with p.expect_response(lambda x:x.request.method=="POST" and x.url.endswith("/decisions")) as rsp:
        btn(d,"Confirm decision").click()
    assert rsp.value.status==expect_status
    if expect_status!=201:
        expect(d.get_by_role("alert")).to_be_visible()
    else:
        expect(d).not_to_be_visible()
    return rsp.value.json()


def report(p,o,a):
    return http(p,o,"reports/cash-flow?"+urlencode({"from":"2025-01-01","to_exclusive":"2025-02-01",
                                                   "account_id":a["id"],"display":"base_flow"}))


def disabled(b):
    _,p,_=register(b,"bank-disabled")
    o=company(p,"Synthetic banking disabled")
    with journey("disabled-import-fallback"):
        landing(p,o)
        expect(p.get_by_text("Bank connections are unavailable.",exact=True)).to_be_visible()
        assert http(p,o,"integrations/capabilities")["mode"]=="disabled"
        expect(btn(p,"Connect a bank")).to_have_count(0)
        shot(p,"disabled")
        link=p.get_by_role("link",name="Import a statement",exact=True)
        link.click()
        p.wait_for_url(re.compile(r"/imports/new$"))
        expect(p.get_by_role("heading",level=1)).to_be_visible()
        assert not p.url.endswith("integrations")
    (SCREENSHOTS/"banking-disabled-journey.json").write_text(json.dumps(FINISHED))


def enabled(b):
    assert json.loads((SCREENSHOTS/"banking-disabled-journey.json").read_text())==["disabled-import-fallback"]
    FINISHED.append("disabled-import-fallback");PICTURES.add("disabled")
    _,p,mail=register(b,"bank-reader")
    o=company(p,"Synthetic banking A")
    a=account(p,o,"USD","1000")
    landing(p,o)
    expect(p.get_by_text("No connections in this workspace.",exact=True)).to_be_visible()
    shot(p,"empty")
    with journey("cancelled-consent"):
        d=opened_consent(p);attempt=issue(d,p)
        # Closing invalidates the pending attempt. Only an ordinary request with the actor's
        # own original state is retried; never substitute a different tenant/session.
        p.keyboard.press("Escape");expect(d).not_to_be_visible()
        assert http(p,o,"integrations/connections")["total"]==0
        http(p,o,"integrations/consent/complete",{"attempt_id":attempt["id"],"state":attempt["state"],
              "public_token":attempt["link_token"]},expected=(400,409,410,412))
        del attempt
    with journey("owner-synthetic-consent"):
        d=opened_consent(p);shot(p,"consent");issue(d,p);c=confirm(d,p)
        conn(p,o,c)
        assert http(p,o,"integrations/connections")["total"]==1
        assert balance(p,o,a)==Decimal(ORACLE["A"]["before_review"])
    with journey("explicit-account-mapping"):
        map_ui(p,o,c,a)
        result=http(p,o,f"integrations/connections/{c}/accounts")["items"]
        assert [x["financial_account_id"] for x in result if x["supported"] and x["currency"]=="USD"]==[a["id"]]
        assert any(not x["supported"] and x["financial_account_id"] is None for x in result)
        assert balance(p,o,a)==1000
        shot(p,"active")
    # Pinned report is sealed before any provider-derived approval.
    prior=snapshot(p,o,report(p,o,a))
    with journey("queued-worker-recovery"):
        private_fixture(o,c,"pending")
        with stopped_worker():
            with p.expect_response(lambda x:x.request.method=="POST" and x.url.endswith("/sync")) as rr:
                btn(p,"Request sync").click()
            assert rr.value.status==202
            job=rr.value.json()
            assert job["state"]=="queued"
            d=p.get_by_role("dialog",name="Sync job details")
            expect(d.get_by_text("queued",exact=True)).to_be_visible()
            shot(p,"queued")
            private_fixture(o,c,"abandon",job["id"])
        end=poll(p,o,c,job["id"],200)
        assert end["attempts"]>=2 and end["fetched"]>=5
        assert balance(p,o,a)==1000
    with journey("pending-never-posts"):
        goto(p,o,evpath(c),"Bank review inbox");heading(p,"Normalized evidence")
        expect(p.get_by_text(re.compile("matching events across"))).to_be_visible()
        shot(p,"inbox")
        hold=row(p,o,c,"Synthetic unposted hold")
        assert hold["pending"] and hold["status"]=="pending"
        evidence(p,o,c,hold)
        expect(p.get_by_text(re.compile("Pending authorization. This is not posted cash"))).to_be_visible()
        expect(btn(p,"Review decision")).to_have_count(0)
        assert balance(p,o,a)==1000
        shot(p,"pending")
    with journey("posted-explicit-approval"):
        for desc,value in (("Synthetic receipt","100.00"),("Synthetic payment","-30.00")):
            item=row(p,o,c,desc);assert item["amount"]==value
            result=decision(p,o,c,item,"approve")
            assert result["movement_id"] and result["action"]=="approve"
        h=http(p,o,"reports/snapshots/"+prior["id"])
        fresh=report(p,o,a);v=fresh["native"]["USD"]
        assert Decimal(h["projection"]["native"]["USD"]["closing"])==1000
        assert Decimal(v["closing"])==1070 and Decimal(v["inflows"])==100 and Decimal(v["outflows"])==30
        expect(p.get_by_role("link",name="Open linked posting")).to_be_visible()
        shot(p,"posted")
    with journey("provider-snapshot-private-exports"):
        pinned=snapshot(p,o,fresh)
        assert fresh["status"]!="complete"
        captured=[e for e in evidence_rows(p,o,pinned["id"]) if e["type"]=="posting"]
        assert len(captured)==2 and sum(Decimal(e["native_amount"]) for e in captured)==Decimal(ORACLE["A"]["net"])
        for e in captured:
            source=e["provider_lineage"]
            assert e["source_type"]=="provider" and source["connection_id"]==c and source["precision"]=="date_only"
            assert set(source)=={"event_id","connection_id","version","precision","native_minor_units","source_utc_offset","date"}
            assert source["native_minor_units"]==2 and source["source_utc_offset"] is None
            assert (http(p,o,evpath(c,source["event_id"]))["latest_outcome"]["movement_id"]==e["transaction_id"])
        # Two real worker/object-store exports from exactly the same immutable capture, never upload their bytes.
        p.goto(snapshot_href(o,"cash-flow",pinned["id"]))
        raw,j=download(p,o,queue(p,"csv"),"csv")
        rows=list(csv.DictReader(StringIO(raw.decode("utf-8-sig")))); del raw
        native={(r["field"],r["value"]) for r in rows if r["section"]=="projection" and r["path"].startswith("native.USD.") and r["currency"]=="USD"}
        assert {("closing","1070.00"),("inflows","100.00"),("outflows","30.00"),("net","70.00")}<=native
        from_csv=[json.loads(r["details_json"]) for r in rows if r["section"]=="evidence"]
        original={e["transaction_id"]:{k:v for k,v in e.items() if k!="position"} for e in captured}
        assert {e["transaction_id"]:e for e in from_csv if e["type"]=="posting"}==original
        p.goto(snapshot_href(o,"cash-flow",pinned["id"]))
        blob,j2=download(p,o,queue(p,"pdf"),"pdf")
        assert j["id"]!=j2["id"] and blob.startswith(b"%PDF-")
        visual=subprocess.run(["pdftotext","-layout","-","-"],input=blob,stdout=subprocess.PIPE,
                            stderr=subprocess.DEVNULL,check=True,timeout=30).stdout.decode("utf-8")
        assert "USD" in visual and all(n in visual for n in ("1070.00","100.00","30.00","70.00"))
        del blob
    with journey("duplicate-delivery"):
        old=[(r["id"],r["status"]) for r in listrows(p,o,c)]
        result=sync(p,o,c)
        assert result["new_facts"]==0
        assert old==[(r["id"],r["status"]) for r in listrows(p,o,c)] and balance(p,o,a)==1070
        conn(p,o,c);heading(p,"Sync timeline")
        expect(p.get_by_role("button",name="Job details").first).to_be_visible()
    # Separate workspace and opening, as required by independent oracle B.
    ob=company(p,"Synthetic banking B")
    ab=account(p,ob,"USD","500");cb=new_private(p,ob,[ab])
    manual=http(p,ob,"transactions",{"account_id":ab["id"],"amount":"25.00","currency":"USD",
                 "effective_at":"2024-04-01T12:00:00Z","description":"Synthetic manual receipt"})
    private_fixture(ob,cb,"overlap"); sync(p,ob,cb)
    with journey("ambiguous-overlap"):
        match=row(p,ob,cb,"Synthetic possible overlap")
        assert match["status"]=="needs_review"
        evidence(p,ob,cb,match);heading(p,"Possible duplicate postings")
        expect(p.get_by_role("link",name="Synthetic manual receipt")).to_be_visible()
        shot(p,"duplicate")
        result=decision(p,ob,cb,match,"duplicate",manual["id"],open_page=False)
        assert result["movement_id"]==manual["id"] and balance(p,ob,ab)==Decimal(ORACLE["B"]["after_duplicate_decision"])
    with journey("distinct-with-reason"):
        separated=row(p,ob,cb,"Synthetic separate receipt")
        result=decision(p,ob,cb,separated,"distinct")
        assert result["movement_id"]!=manual["id"] and balance(p,ob,ab)==Decimal(ORACLE["B"]["after_keep_distinct"])
    with journey("stale-review"):
        private_fixture(ob,cb,"stale");sync(p,ob,cb)
        stale=row(p,ob,cb,"Synthetic revision");evidence(p,ob,cb,stale)
        btn(p,"Review decision").click()
        d=p.get_by_role("dialog",name="Review one bank event")
        d.get_by_label("Decision",exact=True).select_option("approve")
        d.get_by_label("Decision reason").fill("Review of superseded synthetic observation")
        private_fixture(ob,cb,"modify");sync(p,ob,cb)
        with p.expect_response(lambda r:r.url.endswith("/decisions") and r.request.method=="POST") as rr:
            btn(d,"Confirm decision").click()
        assert rr.value.status in (409,412);expect(d.get_by_role("alert")).to_be_visible()
        assert balance(p,ob,ab)==550
    with journey("protected-correction"):
        ow=company(p,"Synthetic banking C");aw=account(p,ow,"USD","1000");cw=new_private(p,ow,[aw])
        private_fixture(ow,cw,"protected");sync(p,ow,cw)
        original=decision(p,ow,cw,row(p,ow,cw,"Synthetic protected sale"),"approve")
        tx=http(p,ow,"transactions/"+original["movement_id"])
        # Apply explicit existing classification, then attach a real Stage 05.6 allocation.
        alloc=http(p,ow,"transactions/"+tx["id"]+"/classifications",{"expected_revision":tx["current_revision"],
                   "reason":"Synthetic sale explicitly classified","allocations":[{"component_no":1,"kind":"operating_revenue","amount":"200"}]},
                   etag=f'"{tx["current_revision"]}"')
        face=commitment(p,ow,"200");link=allocate(p,ow,face,alloc["transaction"],"200")
        private_fixture(ow,cw,"remove");sync(p,ow,cw)
        correction=next(r for r in listrows(p,ow,cw) if r["status"]=="correction_required")
        evidence(p,ow,cw,correction);decision(p,ow,cw,correction,"compensate",expect_status=409,open_page=False)
        assert balance(p,ow,aw)==Decimal(ORACLE["C"]["after_protected_removal"])
        actual=http(p,ow,"transactions/"+tx["id"])
        protected_obligation,allocation=link["obligation"],link["settlement"]
        released=http(p,ow,f'obligations/{protected_obligation["id"]}/settlements/{allocation["id"]}/release',
            {"classification_revision":actual["current_revision"],"valuation_revision":actual["valuation"]["current"]["revision"],
             "reason":"Reviewed release; not a cash reversal.","event_id":str(uuid4())},etag=f'"{protected_obligation["revision"]}"')
        assert released["obligation"]["outstanding_amount"]=="200.00" and balance(p,ow,aw)==1200
        corrected=decision(p,ow,cw,correction,"compensate")
        assert corrected["movement_id"]!=tx["id"] and balance(p,ow,aw)==Decimal(ORACLE["C"]["after_explicit_compensation"])
        older=http(p,ow,"reports/cash-flow?"+urlencode({"from":"2024-04-01","to_exclusive":"2024-05-01","account_id":aw["id"]}))
        assert older["native"]["USD"]["closing"]==ORACLE["C"]["historical_cutoff"]
        private_fixture(ow,cw,"replacement");sync(p,ow,cw)
        substitute=decision(p,ow,cw,row(p,ow,cw,"Synthetic reviewed replacement"),"approve")
        assert substitute["movement_id"] not in (tx["id"],corrected["movement_id"])
        assert balance(p,ow,aw)==Decimal(ORACLE["C"]["final"])
    with journey("missing-fx-coverage"):
        of=company(p,"Synthetic banking D");af=account(p,of,"EUR","0");cf=new_private(p,of,[af])
        private_fixture(of,cf,"foreign");sync(p,of,cf)
        first=decision(p,of,cf,row(p,of,cf,"Synthetic EUR original"),"approve")
        assert direct_fx(p,of,http(p,of,"transactions/"+first["movement_id"]),rate="1.10")==201
        fx=decision(p,of,cf,row(p,of,cf,"Synthetic EUR source with no FX"),"approve")
        tx=http(p,of,"transactions/"+fx["movement_id"])
        assert tx["valuation"]["current"]["base_amount"] is None and balance(p,of,af)==Decimal(ORACLE["D"]["native_closing"])
        rr=report(p,of,af)
        assert rr["status"]!="complete" and "FX_MISSING" in rr["issues"] and rr["native"]["EUR"]["closing"]==ORACLE["D"]["native_closing"]
        goto(p,of,"reports/cash-flow?"+urlencode({"from":"2025-01-01","to_exclusive":"2025-02-01","display":"base_flow"}),
             "Cash flow")
        expect(p.locator("main")).to_contain_text(re.compile(r"missing|incomplete",re.I))
        assert rr["base_flow"]["net"]==ORACLE["D"]["known_flow_before_fix"] and rr["base_flow"]["missing_count"]==1
        fixed_snapshot=snapshot(p,of,rr)
        assert direct_fx(p,of,tx,rate="1.20")==201
        current=report(p,of,af)
        old=http(p,of,"reports/snapshots/"+fixed_snapshot["id"])["projection"]
        assert current["base_flow"]["net"]==ORACLE["D"]["known_flow_after_fix"] and current["base_flow"]["missing_count"]==0
        assert old["base_flow"]["net"]==ORACLE["D"]["pinned_flow_after_fix"] and old["base_flow"]["missing_count"]==1
        assert "closing" not in current["base_flow"]
    rules_flows(p)
    viewer_and_scope(b,p,o,c,ob,cb)
    with journey("revoke-reconnect"):
        conn(p,o,c);btn(p,"Disconnect").click()
        d=p.get_by_role("dialog",name="Disconnect this connection?")
        d.get_by_label("Disconnect reason").fill("Synthetic account authorization is being replaced.")
        d.get_by_label(re.compile("Current Finora password")).fill(PASSWORD)
        with p.expect_response(lambda r:r.request.method=="POST" and r.url.endswith("/disconnect")) as rr:
            btn(d,"Confirm disconnect").click()
        assert rr.value.status in (200,202)
        base="integrations/connections/"+c
        old=http(p,o,base)
        assert old["state"]=="revoked" and balance(p,o,a)==1070
        # Remote cleanup is asynchronous; require observed confirmation, never a optimistic toast.
        until=time.monotonic()+120
        while old["remote_revocation"]!="confirmed" and time.monotonic()<until:
            p.wait_for_timeout(500);old=http(p,o,base)
        assert old["remote_revocation"]=="confirmed"
        conn(p,o,c);expect(btn(p,"Request sync")).to_have_count(0)
        shot(p,"revoked")
        btn(p,"Reconnect").click()
        d=p.get_by_role("dialog",name="Reconnect a bank")
        issue(d,p)
        assert confirm(d,p)==c
        latest=http(p,o,base);assert latest["generation"]>old["generation"]
        sync(p,o,c)
        assert balance(p,o,a)==1070
    with journey("mobile-keyboard"):
        landing(p,o)
        p.set_viewport_size({"width":390,"height":844})
        trigger=btn(p,"Connect a bank");trigger.focus();p.keyboard.press("Enter")
        d=p.get_by_role("dialog",name="Read-only bank consent")
        expect(d).to_be_visible()
        assert d.evaluate("(el)=>el.contains(document.activeElement)")
        p.keyboard.press("Tab")
        assert d.evaluate("(el)=>el.contains(document.activeElement)")
        p.keyboard.press("Escape");expect(d).not_to_be_visible();expect(trigger).to_be_focused()
        assert p.evaluate("document.documentElement.scrollWidth===window.innerWidth")
    with journey("switch-workspace"):
        landing(p,o);expect(p.get_by_role("link",name=re.compile(c[:8]))).to_be_visible()
        landing(p,ob);expect(p.get_by_role("link",name=re.compile(cb[:8]))).to_be_visible()
        expect(p.get_by_role("link",name=re.compile(c[:8]))).to_have_count(0)


def rules_flows(p):
    o=company(p,"Synthetic banking G")
    a=account(p,o,"USD","100")
    initial=http(p,o,"transactions",{"account_id":a["id"],"currency":"USD","amount":"-30.00",
                "effective_at":"2024-09-02T12:00:00Z","description":"Synthetic studio hosting"})
    second=http(p,o,"transactions",{"account_id":a["id"],"currency":"USD","amount":"-8.00",
                "effective_at":"2024-09-03T12:00:00Z","description":"Synthetic studio hosting"})
    c1=http(p,o,"categories",{"name":"Hosting supplies","kind":"operating_expense"})
    c2=http(p,o,"categories",{"name":"Other overhead","kind":"operating_expense"})
    def create(name,cat):
        btn(p,"New rule").click()
        d=p.get_by_role("dialog",name="Create suggestion rule")
        d.get_by_label("Rule name").fill(name)
        d.get_by_label("Literal to match").fill("Synthetic studio hosting")
        d.get_by_label("Priority").fill("10")
        d.get_by_label("Movement direction").select_option("negative")
        d.get_by_label("Native currency").select_option("USD")
        d.get_by_label("Suggested category").select_option(cat["id"])
        d.get_by_label("Reason",exact=True).fill("Reviewed synthetic rule with explicit native currency.")
        with p.expect_response(lambda r:r.request.method=="POST" and r.url.endswith("/automation/rules")) as rr:
            btn(d,"Create rule").click()
        assert rr.value.status==201
        expect(d).not_to_be_visible()
        heading(p,name)
    def preview(tx):
        btn(p,"Preview rules").click()
        d=p.get_by_role("dialog",name="Preview classification rules")
        d.get_by_label("Posted movement").select_option(tx["id"])
        with p.expect_response(lambda r:r.request.method=="POST" and r.url.endswith("/suggestions/preview")) as rr:
            btn(d,"Run reviewed preview").click()
        assert rr.value.status in (200,201)
        dr=p.get_by_role("dialog",name="Review classification suggestion")
        expect(dr).to_be_visible()
        return dr,rr.value.json()
    with journey("rule-preview-accept"):
        goto(p,o,"automation/rules","Automation rules");create("Review hosting",c1)
        shot(p,"rules")
        d,s=preview(initial);assert s["state"]=="suggested" and s["category_id"]==c1["id"]
        assert balance(p,o,a)==62
        btn(d,"Accept suggestion").click()
        d.get_by_label("Reason",exact=True).fill("Reviewed the actual unclassified bank charge.")
        with p.expect_response(lambda r:r.request.method=="POST" and r.url.endswith("/decision")) as rr:
            btn(d,"Confirm acceptance").click()
        assert rr.value.status==200 and rr.value.json()["state"]=="accepted"
        assert balance(p,o,a)==62
        posted=http(p,o,"transactions/"+initial["id"])
        assert posted["current_revision"]>initial["current_revision"]
        p.keyboard.press("Escape")
    with journey("rule-conflict-reject"):
        create("Another reviewed category",c2)
        d,s=preview(second);assert s["state"]=="ambiguous" and s["category_id"] is None
        expect(d.get_by_text(re.compile("Conflicting rules at the same priority"))).to_be_visible()
        expect(btn(d,"Accept suggestion")).to_have_count(0)
        btn(d,"Reject suggestion").click()
        d.get_by_label("Reason",exact=True).fill("Competing categories are not proof of intent.")
        with p.expect_response(lambda r:r.request.method=="POST" and r.url.endswith("/decision")) as rr:
            btn(d,"Confirm rejection").click()
        assert rr.value.status==200 and rr.value.json()["state"]=="rejected"
        assert http(p,o,"transactions/"+second["id"])["current_revision"]==second["current_revision"]
        assert balance(p,o,a)==62
        p.keyboard.press("Escape")


def viewer_and_scope(b,p,o,c,other,oc):
    with journey("viewer-foreign-scope"):
        _,v,email=register(b,"bank-viewer")
        token=invite(p,o,email,"viewer");accept(v,token)
        conn(v,o,c)
        for item in ("Request sync","Disconnect","Map account","Change schedule"):
            expect(btn(v,item)).to_have_count(0)
        own=http(v,o,"integrations/connections/"+c)
        http(v,o,"integrations/connections/"+c+"/sync",{},etag=own["etag"],expected=(403,))
        http(v,other,"integrations/connections/"+oc,expected=(403,404))
        v.goto(f"{BASE}/o/{other}/integrations/connections/{oc}")
        expect(v.get_by_role("link",name="Mapped financial account")).to_have_count(0)
        expect(v.get_by_text("Synthetic banking B",exact=True)).to_have_count(0)


def main():
    check_config()
    assert sys.argv[1:] in ([],["--disabled-only"])
    with sync_playwright() as pw:
        br=pw.chromium.launch(headless=True,executable_path=os.getenv("FINORA_TEST_CHROMIUM") or None)
        try:
            (disabled if sys.argv[1:] else enabled)(br)
        finally:
            br.close()
    if not sys.argv[1:]:
        assert len(FINISHED)==len(JOURNEYS) and set(FINISHED)==JOURNEYS and PICTURES==set(STATES)
        (SCREENSHOTS/"banking-journeys.json").write_text(json.dumps(FINISHED)+"\n")


if __name__=="__main__":
    try:
        main()
    except BaseException as e:
        # A browser assertion may include rendered user input or a provider response.
        # Publish only source line numbers and case identifiers; do not print traceback text.
        where=[f"{Path(x.filename).name}:{x.lineno}" for x in traceback.extract_tb(e.__traceback__)
               if Path(x.filename).resolve().is_relative_to(Path(__file__).resolve().parent)]
        print(f"Banking E2E failed in {CASE}: {type(e).__name__} at {', '.join(where)}",file=sys.stderr)
        raise SystemExit(1)
