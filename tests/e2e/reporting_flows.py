"""Stage 06 Playwright acceptance: real same-origin sessions, CSRF, PostgreSQL,
Mailpit, Celery/Redis and private Compose MinIO. Only synthetic fixture data.
Failures log a stage, public source line numbers and type, never a response body.
"""
from contextlib import contextmanager
from datetime import timedelta
import csv
from hashlib import sha256
from io import StringIO
import json
import os
from pathlib import Path
import re
import subprocess
import traceback
from urllib.parse import parse_qs, urlencode, urlsplit
from uuid import UUID

from playwright.sync_api import expect, sync_playwright
from foundation_support import BASE, SCREENSHOTS, accept, company, invite, register
from fx_flows import direct_fx
from import_flows import stopped_worker
from relationship_flows import acct, api, record
from reporting_fixture import DATE,Q,allocate,as_of,attest,capture,commitment,get,observe,scope,seed,snapshot_href
from reporting_manifest import JOURNEYS, STATES, WIDTHS
from reporting_accessibility import check_reporting_accessibility

FINISHED=[]; CASE="setup"; PICTURES=set()
ORACLE=json.loads((Path(__file__).resolve().parents[1]/"fixtures/stage-06-report-oracle.json").read_text())
HEADS={"cash-flow":"Cash flow","operating-result":"Cash-basis operating result","obligations":"Obligations report","dashboard":"Financial overview"}


@contextmanager
def journey(name):
    global CASE
    assert name in JOURNEYS and name not in FINISHED
    CASE=name
    yield
    FINISHED.append(name)
    print(f"REPORTING FLOW {len(FINISHED)} passed: {name}",flush=True)


def shot(p,state):
    assert state in STATES and state not in PICTURES
    prev=p.viewport_size
    for w in WIDTHS:
        p.set_viewport_size({"width":w,"height":844 if w==390 else 900})
        # Let ResizeObserver deliver the chart size after a viewport change, not a sleep
        # hiding overflow. The final rendered frame must fit every required CSS width.
        check_reporting_accessibility(p)
        if state=="denied":
            # This is an actor-private export unavailable to another *active*
            # member. A generic workspace picker after revocation is not this state.
            assert "/reports/exports/" in p.url
            expect(p.get_by_role("heading",name="Report export",exact=True)).to_be_visible()
            expect(p.get_by_role("alert").filter(has_text="Permission denied or export unavailable")).to_be_visible()
            assert not p.get_by_role("button",name=re.compile(r"^Download (CSV|PDF)$")).count()
        elif state=="obligations":
            expect(p.get_by_role("row",name=re.compile(r"31–60 days overdue.*USD 80[.]00"))).to_be_visible()
        assert p.evaluate("document.documentElement.scrollWidth<=window.innerWidth")
        if state=="dashboard" and w==390:
            metric=p.locator('[data-currency="USD"] [data-metric="native-closing"]').first
            assert metric.bounding_box()["y"]+metric.bounding_box()["height"]<=844
        assert p.locator(".r-money, .r-badge, .r-actions button").evaluate_all(
            "(xs)=>xs.every(x=>!x.getClientRects().length||!x.clientWidth||x.scrollWidth<=x.clientWidth+2)")
        p.screenshot(path=str(SCREENSHOTS/f"reporting-{state}-{w}.png"),animations="disabled",
                     full_page=p.get_by_role("dialog").count()==0)
    p.set_viewport_size(prev)
    PICTURES.add(state)


def btn(p,label):
    return p.get_by_role("button",name=label,exact=True)


def route(p,org,kind,query=DATE):
    seg="overview" if kind=="dashboard" else "reports/"+kind
    qs=urlencode(query,doseq=True) if isinstance(query,dict) else query
    p.goto(f"{BASE}/o/{org}/{seg}"+("?"+qs if qs else ""))
    expect(p.get_by_role("heading",name=HEADS[kind],exact=True).first).to_be_visible(timeout=20000)
    if kind!="dashboard":
        expect(btn(p,"Inspect evidence")).to_be_visible(timeout=20000)


def amount(p,number):
    # Both thousands separators and native minus glyphs are presentation only.
    n=number.replace(",","")
    pattern=re.escape(n.split(".")[0]).replace(r"\-","[-−]")
    if len(n.lstrip("-").split(".")[0])>=4:
        parts=n.split("."); stem=str(int(parts[0]))
        pattern=re.escape(f"{int(stem):,}").replace(",",r"[,\u00a0 ]?").replace(r"\-","[-−]")
    if "." in n:
        pattern+=r"\."+n.split(".")[1]
    expect(p.locator("main")).to_contain_text(re.compile(r"(?<![0-9])"+pattern+r"(?![0-9])"),timeout=15000)


def filters(p):
    summary=p.locator("summary").filter(has_text="Report filters").first
    if not p.get_by_role("form",name="Report filters").is_visible():
        summary.click()
    return p.get_by_role("form",name="Report filters")


def open_evidence(p,action=None,*,historical=False):
    (action if action is not None else btn(p,"Inspect evidence")).click()
    d=p.get_by_role("dialog",name="Source evidence")
    expect(d).to_be_visible()
    if not historical:
        with p.expect_response(lambda r:r.url.endswith("/reports/snapshots") and r.request.method=="POST",timeout=30000) as rsp:
            btn(d,"Capture and inspect").click()
        assert rsp.value.status==201
    expect(d.get_by_text(re.compile(r"Page 1 ·"))).to_be_visible(timeout=15000)
    return d


def evidence_rows(p,org,id,**params):
    cursor=None; rows=[]; cs=set()
    while True:
        q={"limit":30,**params,**({"cursor":cursor} if cursor else {})}
        page=api(p,org,"reports/snapshots/"+id+"/evidence?"+urlencode(q))
        rows+=page["items"]; cursor=page["next_cursor"]
        if not cursor:
            assert len(rows)==page["total"]
            return rows
        assert cursor not in cs and len(rows)<page["total"]
        cs.add(cursor)


def queue(p,fmt):
    btn(p,"Export "+fmt.upper()).click()
    d=p.get_by_role("dialog",name="Review export")
    expect(d).to_be_visible()
    ack=d.get_by_role("checkbox")
    if ack.count():
        expect(btn(d,"Queue export")).to_be_disabled()
        ack.check()
    with p.expect_response(lambda r:r.url.endswith("/reports/exports") and r.request.method=="POST",timeout=30000) as resp:
        btn(d,"Queue export").click()
    assert resp.value.status==202
    j=resp.value.json()
    assert j["status"]=="queued"
    expect(p.get_by_role("heading",name="Report export",exact=True)).to_be_visible(timeout=20000)
    return j


def download(p,org,j,fmt,*,ready_timeout=90000):
    label="Download "+fmt.upper()
    target=p.get_by_role("button",name=label).or_(p.get_by_role("link",name=label)).first
    expect(target).to_be_visible(timeout=ready_timeout)
    # Read authenticated response in memory; never copy a downloaded report to the artifact workspace.
    with p.expect_download(timeout=30000) as downloaded, p.expect_response(
        lambda r:r.url.endswith(j["id"]+"/download") and r.request.method=="GET",timeout=30000
    ) as fetched:
        target.click()
    assert downloaded.value.suggested_filename=="Finora-"+j["type"]+"-"+j["id"]+"."+fmt
    r=fetched.value
    assert r.status==200 and "no-store" in r.headers["cache-control"] and r.headers["x-content-type-options"]=="nosniff"
    blob=r.body()
    job=api(p,org,"reports/exports/"+j["id"])
    assert job["status"]=="ready" and job["size_bytes"]==len(blob) and sha256(blob).hexdigest()==job["sha256"]
    assert "attachment" in r.headers["content-disposition"].lower()
    return blob,job


def denied(p):
    expect(p.get_by_role("alert").first).to_be_visible(timeout=20000)
    assert not p.get_by_role("button",name=re.compile(r"^Download (CSV|PDF)$")).count()
    assert not p.get_by_role("link",name=re.compile(r"^Download (CSV|PDF)$")).count()


def lifecycle_fixture(org,user_email,*,abandon_job=None):
    # No endpoint override or changed production-clock setting. Invoke the isolated fixture in
    # the CI Compose API process with scoped IDs. Output is only the synthetic job UUID.
    if os.environ.get("GITHUB_ACTIONS")!="true" and os.environ.get("FINORA_DISPOSABLE_REPORT_E2E")!="1":
        raise RuntimeError("Explicit disposable Compose reporting E2E fixture required.")
    assert user_email.endswith("@example.test")
    helper=Path(__file__).with_name("reporting_lifecycle_fixture.py").read_bytes()
    mode=["docker","compose","exec","-T","-e","FINORA_DISPOSABLE_REPORT_E2E=1","api","python","-"]
    if os.getenv("FINORA_TEST_MANAGE"):
        mode=[os.environ.get("FINORA_TEST_PYTHON","python"),"-"]
    args=mode+[str(UUID(org)),user_email]+([str(UUID(abandon_job))] if abandon_job else [])
    run=subprocess.run(args,input=helper,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,
                       check=False,timeout=90,env={**os.environ,"FINORA_DISPOSABLE_REPORT_E2E":"1"})
    if abandon_job:
        assert run.returncode==73, "Disposable worker did not exit from a committed reservation."
        return None
    assert run.returncode==0, "Unable to prepare genuine expired artifact in the disposable workspace."
    org_id,job_id=run.stdout.decode().strip().split(":")
    return str(UUID(org_id)),str(UUID(job_id))


class MemoryOnlyDownloads:
    """Let the UI verify all response bytes and emit the real download without a disk copy."""
    def __init__(self,browser):
        self.browser=browser

    def new_context(self,**options):
        return self.browser.new_context(**options,accept_downloads=False)


def run(browser):
    b=MemoryOnlyDownloads(browser)
    _,p,owner_email=register(b,"report-owner")
    org=company(p,"Northstar reporting")
    with journey("empty-workspace"):
        expect(p.get_by_role("heading",name="Welcome to Finora")).to_be_visible()
        expect(p.get_by_role("link",name="View financial accounts")).to_be_visible()
        empty=get(p,org,"dashboard")
        assert "NO_ACCOUNTS" in empty["issues"] and empty["native"]=={} and empty["base_flow"] is None
        shot(p,"empty")
    bank,till,sale=seed(p,org)
    with journey("incomplete-known-only"):
        route(p,org,"dashboard")
        v=get(p,org,"dashboard")
        assert v["status"]=="incomplete" and v["base_flow"]["operating_known"]["margin_percent"] is None
        amount(p,"105.00")
        expect(p.get_by_role("heading",name="Data quality")).to_be_visible()
        assert p.locator('main a[href*="/reconciliation"]').count()>0
        shot(p,"incomplete")
    check=attest(p,org,bank,"1255"); attest(p,org,till,"100")
    with journey("reviewed-dashboard"):
        route(p,org,"dashboard")
        data=get(p,org,"dashboard")
        assert data["status"]=="complete" and data["native"]["USD"]["closing"]==ORACLE["A"]["group"]["closing"]
        expect(p.locator('[data-currency="USD"] [data-metric="native-closing"]')).to_contain_text("1,355.00")
        expect(p.locator("main")).to_contain_text("58.33%")
        amount(p,"105.00"); shot(p,"dashboard")
        link=p.locator('main a[href*="/reports/cash-flow"]').first
        link.click()
        expect(p.get_by_role("heading",name="Cash flow",exact=True)).to_be_visible()
    with journey("cash-scope-filters"):
        route(p,org,"cash-flow")
        f=filters(p)
        f.get_by_label(re.compile("Northstar cash drawer")).check()
        f.get_by_label("Display").select_option("base_flow"); f.get_by_label("Bucket").select_option("week")
        f.get_by_label("From (inclusive)").fill(DATE["from"]); f.get_by_label("To (exclusive)").fill(DATE["to_exclusive"])
        btn(f,"Apply filters").click()
        p.wait_for_url(re.compile("account_id="))
        v=get(p,org,"cash-flow",DATE|{"account_id":till["id"],"display":"base_flow","bucket":"week"})
        assert v["base_flow"]["external_known"]["net"]=="100.00" and v["base_flow"]["internal_net"]=="0.00"
        amount(p,"100.00")
        d=open_evidence(p)
        posting=d.locator(".r-evidence > li").filter(has=p.get_by_role("link",name="Open current posting")).first
        posting.locator("summary").click()
        expect(posting).to_contain_text("one leg is external to scope")
        p.keyboard.press("Escape")
    with journey("operating-refunds-comparison"):
        route(p,org,"operating-result",DATE|{"comparison":"previous"})
        v=get(p,org,"operating-result",DATE|{"comparison":"previous"})
        op=v["base_flow"]["operating_known"]
        assert (op["revenue"],op["expense"],op["surplus"],op["margin_percent"])==("180.00","75.00","105.00","58.33")
        assert v["comparison"]["delta"]["surplus"]["percent"] is None
        for n in ("180.00","75.00","105.00"):
            amount(p,n)
        expect(p.get_by_role("heading",name="Period comparison")).to_be_visible()
        shot(p,"operating")
        d=open_evidence(p,btn(p,"Inspect category").first)
        expect(d.get_by_role("link",name="Open current posting").first).to_be_visible()
        p.keyboard.press("Escape")
    with journey("viewer-permissions"):
        _,viewer,email=register(b,"report-viewer"); accept(viewer,invite(p,org,email,"viewer"))
        route(viewer,org,"dashboard")
        expect(viewer.get_by_role("link",name="Add account",exact=True)).to_have_count(0)
        expect(viewer.get_by_role("link",name="Record transaction",exact=True)).to_have_count(0)
        route(viewer,org,"cash-flow")
        expect(btn(viewer,"Export CSV")).to_be_visible()
        expect(btn(viewer,"Export PDF")).to_be_visible()
    with journey("csv-reviewed-download"):
        with stopped_worker():
            j=queue(viewer,"csv")
            assert api(viewer,org,"reports/exports/"+j["id"])["status"]=="queued"
            assert not viewer.get_by_role("link",name="Download CSV").count()
            shot(viewer,"queue")
        raw,csvjob=download(viewer,org,j,"csv")
        reader=csv.DictReader(StringIO(raw.decode("utf-8-sig")))
        allrows=list(reader); values={(r["field"],r["value"]) for r in allrows}
        for pair in (("closing","1355.00"),("inflows","610.00"),("outflows","255.00"),("net","355.00"),
                     ("revenue","180.00"),("expense","75.00"),("surplus","105.00")):
            assert pair in values
        ev=[json.loads(x["details_json"]) for x in allrows if x["section"]=="evidence"]
        tx=[r for r in ev if r["type"]=="posting"]
        from decimal import Decimal
        assert len({r["transaction_id"] for r in tx})==8 and sum(Decimal(r["native_amount"]) for r in tx)==355
        shot(viewer,"ready"); del raw
    with journey("pdf-reviewed-download"):
        route(viewer,org,"operating-result")
        j2=queue(viewer,"pdf"); blob,pdfjob=download(viewer,org,j2,"pdf")
        assert blob.startswith(b"%PDF-")
        content=subprocess.run(["pdftotext","-layout","-","-"],input=blob,stdout=subprocess.PIPE,
                               check=True,stderr=subprocess.DEVNULL,timeout=30).stdout.decode("utf-8")
        assert "USD" in content and all(s in content for s in ("180.00","75.00","105.00","58.33"))
        assert csvjob["id"]!=pdfjob["id"]; del blob
    with journey("variance-and-stale"):
        alt=observe(p,org,scope(bank),"1254",corrects=check["snapshot_id"])
        assert alt["variance"]=="-1.00"
        assert api(p,org,"reconciliations/"+check["id"])["stale"]
        route(p,org,"dashboard"); actual=get(p,org,"dashboard")
        assert actual["status"]=="unreconciled" and actual["base_flow"]["operating_known"]["margin_percent"] is None
        p.locator("summary").filter(has_text="Account checks and source gaps").first.click()
        amount(p,"1.00")
        expect(p.locator("main")).not_to_contain_text("58.33%")
        shot(p,"variance")
    with journey("stale-export-review"):
        route(p,org,"cash-flow"); btn(p,"Export CSV").click(); d=p.get_by_role("dialog",name="Review export")
        if d.get_by_role("checkbox").count(): d.get_by_role("checkbox").check()
        record(p,org,till,"1","Backdated cash adjustment")
        with p.expect_response(lambda r:r.url.endswith("/reports/exports") and r.request.method=="POST",timeout=30000) as stale:
            btn(d,"Queue export").click()
        assert stale.value.status==412
        expect(p.get_by_role("alert").first).to_be_visible()
        assert "/reports/exports/" not in p.url
    with journey("foreign-resolution-pinned-history"):
        eur=acct(p,org,"Euro clearing",ccy="EUR")
        r1=record(p,org,eur,"100","Euro sale","operating_revenue")
        val=api(p,org,"transactions/"+r1["id"])
        if val["valuation"]["current"]["kind"]=="missing":
            assert direct_fx(p,org,val,rate="1.10")==201
        r2=record(p,org,eur,"20","Later euro receipt","operating_revenue",day="02")
        ech=DATE|{"account_id":eur["id"],"display":"base_flow"}
        route(p,org,"cash-flow",ech)
        v=get(p,org,"cash-flow",ech)
        assert v["native"]["EUR"]["closing"]=="120.00" and v["base_flow"]["net"]=="110.00" and v["base_flow"]["missing_count"]==1
        amount(p,"110.00"); shot(p,"foreign")
        s=capture(p,org,v)
        old=evidence_rows(p,org,s["id"])
        assert direct_fx(p,org,api(p,org,"transactions/"+r2["id"]),rate="1.20")==201
        assert get(p,org,"cash-flow",ech)["base_flow"]["net"]=="134.00"
        p.goto(snapshot_href(org,"cash-flow",s["id"]))
        amount(p,"110.00")
        assert evidence_rows(p,org,s["id"])==old
    with journey("obligation-aging"):
        day=as_of(); ob=commitment(p,org,"120",str(day-timedelta(days=31)))
        payment=record(p,org,bank,"40","Commitment payment","operating_revenue")
        allocate(p,org,ob,payment,"40")
        cancelled=commitment(p,org,"90",str(day),"Cancelled synthetic order")
        api(p,org,"obligations/"+cancelled["id"],{"status":"cancelled","reason":"Duplicate synthetic order discarded."},
            method="PATCH",revision=cancelled["revision"])
        v=get(p,org,"obligations",{"as_of":day.isoformat()})
        g=next(g for g in v["obligations"]["groups"] if g["currency"]=="USD")
        assert (g["face_amount"],g["cancelled_face_amount"],g["settled_amount"],g["outstanding_amount"])==("120.00","90.00","40.00","80.00")
        assert next(a for a in g["aging"] if a["band"]=="days_31_60")["amount"]=="80.00"
        route(p,org,"obligations",{"as_of":day.isoformat()})
        for n in ("120.00","90.00","40.00","80.00"): amount(p,n)
        p.locator("summary").filter(has_text="USD receivable aging").click()
        expect(p.get_by_role("row",name=re.compile(r"31–60 days overdue.*USD 80[.]00"))).to_be_visible()
        is_link=p.get_by_role("link",name="Open commitment").first
        expect(is_link).to_be_visible(); shot(p,"obligations")
        is_link.click(); p.wait_for_url(re.compile(r"/obligations/[0-9a-f-]{36}$"))
    with journey("chart-table-paged-evidence"):
        small=acct(p,org,"Small receipts stress")
        # >50 real postings, remote endpoint page limit does not limit summary.
        for i in range(52): record(p,org,small,"0.03","Synthetic micro-receipt "+str(i))
        query=DATE|{"account_id":small["id"]}; route(p,org,"cash-flow",query)
        amount(p,"1.56")
        expect(p.get_by_role("heading",name="Cash movement trend")).to_be_visible()
        shot(p,"cash-chart")
        p.locator("summary").filter(has_text="Exact chart values").click()
        expect(p.get_by_role("table",name=re.compile("exact values and completeness"))).to_be_visible()
        shot(p,"cash-table")
        d=open_evidence(p)
        first=d.get_by_role("link",name="Open current posting").first.get_attribute("href")
        btn(d,"Next evidence page").click()
        expect(d.get_by_text(re.compile(r"Page 2 ·"))).to_be_visible(timeout=15000)
        nextlink=d.get_by_role("link",name="Open current posting").first
        assert nextlink.get_attribute("href")!=first
        shot(p,"drilldown")
        nextlink.click(); p.wait_for_url(re.compile(r"/transactions/[0-9a-f-]{36}$"))
    with journey("mobile-keyboard"):
        p.set_viewport_size({"width":390,"height":844}); route(p,org,"cash-flow",query)
        f=filters(p); f.get_by_label("Comparison").focus(); p.keyboard.press("ArrowDown")
        p.keyboard.press("Tab"); assert f.evaluate("x=>x.contains(document.activeElement)")
        expect(f.get_by_label("Comparison",exact=True)).to_have_value("previous")
        shot(p,"mobile-filters")
        # A visible Inspect button from the old report does not mean the
        # new route, reviewed scope, and keyboard target have committed yet.
        submitted={**query,"display":"native","bucket":"day","comparison":"previous"}
        def matches(url,path):
            parts=urlsplit(url)
            return parts.path==path and parse_qs(parts.query)=={k:[v] for k,v in submitted.items()}
        api_path=f"/api/v1/organizations/{org}/reports/cash-flow"
        with p.expect_response(lambda r:r.request.method=="GET" and matches(r.url,api_path),timeout=15000) as fresh:
            btn(f,"Apply filters").focus(); p.keyboard.press("Enter")
        p.wait_for_url(lambda url:matches(url,f"/o/{org}/reports/cash-flow"),timeout=15000)
        assert fresh.value.status==200 and fresh.value.json()["scope"]["comparison"]=="previous"
        expect(p.get_by_role("heading",name="Period comparison",exact=True)).to_be_visible(timeout=15000)
        expect(btn(p,"Inspect evidence")).to_be_visible(timeout=15000)
        btn(p,"Export PDF").focus(); p.keyboard.press("Enter")
        d=p.get_by_role("dialog",name="Review export"); expect(d).to_be_visible()
        for key in ("Tab","Tab","Shift+Tab"): p.keyboard.press(key); assert d.evaluate("x=>x.contains(document.activeElement)")
        p.keyboard.press("Escape"); expect(d).to_have_count(0); expect(btn(p,"Export PDF")).to_be_focused()
        p.set_viewport_size({"width":1440,"height":900})
    with journey("no-applicable-retry"):
        later=api(p,org,"accounts",{"name":"Later activity","type":"bank","currency":"USD","opening_balance":"0","opening_on":"2024-06-01"})
        no=DATE|{"account_id":later["id"]}; route(p,org,"cash-flow",no)
        assert "NO_APPLICABLE_ACCOUNT" in get(p,org,"cash-flow",no)["issues"]
        expect(p.get_by_text("No applicable native balance in this period.",exact=True)).to_be_visible()
        f=filters(p); f.get_by_label("From (inclusive)").fill("2020-01-01")
        btn(f,"Apply filters").click(); expect(f.get_by_role("alert")).to_be_visible()
        f.get_by_label("From (inclusive)").fill("2024-06-01"); f.get_by_label("To (exclusive)").fill("2024-07-01")
        btn(f,"Apply filters").click(); p.wait_for_url(re.compile("2024-06-01"))
        v=get(p,org,"cash-flow",{"from":"2024-06-01","to_exclusive":"2024-07-01","account_id":later["id"]})
        assert v["native"]["USD"]["net"]=="0.00" and "OBSERVATION_MISSING" in v["issues"]
        amount(p,"0.00")
    with journey("two-workspace-switch"):
        other=company(p,"Northstar second workspace")
        oth=acct(p,other,"Separate account",opening="17")
        route(p,other,"cash-flow")
        amount(p,"17.00"); expect(p.locator("main")).not_to_contain_text("Northstar operating bank")
        api(p,other,"reports/snapshots/"+s["id"],expected=404)
        api(p,other,"reports/exports/"+csvjob["id"],expected=404)
        p.goto(f"{BASE}/o/{other}/reports/exports/{csvjob['id']}"); denied(p)
        assert "1355.00" not in p.locator("main").inner_text().replace(",","")
        # Stay inside the active workspace: an owner cannot open another
        # actor's private export. The export-specific denial remains on screen.
        assert api(p,org,"reports/cash-flow?"+urlencode(DATE))["scope"]["organization_id"]==org
        api(p,org,"reports/exports/"+csvjob["id"],expected=404)
        p.goto(f"{BASE}/o/{org}/reports/exports/{csvjob['id']}"); denied(p)
        shot(p,"denied")
    with journey("worker-recovery-expiry"):
        route(p,org,"cash-flow",query)
        with stopped_worker():
            work=queue(p,"csv"); p.reload()
            expect(p.get_by_text("Queued",exact=True).first).to_be_visible(timeout=20000)
            lifecycle_fixture(org,owner_email,abandon_job=work["id"])
            claimed=api(p,org,"reports/exports/"+work["id"])
            assert (claimed["status"],claimed["attempt"],claimed["download_path"])==("processing",1,None)
            p.reload()
            expect(p.get_by_text("Processing",exact=True).first).to_be_visible(timeout=20000)
        # Never shorten the production five-minute lease. Real Celery Beat may
        # take one more minute to redispatch; an identical job ID must recover.
        _,ready=download(p,org,work,"csv",ready_timeout=440000)
        assert ready["attempt"]>=2 and ready["id"]==work["id"]
        # A legitimate CJK label cannot silently be rendered as missing glyphs.
        # The actual bounded PDF renderer fails safely; CSV still preserves Unicode.
        localized=acct(p,other,"客户应收款",opening="3.00")
        route(p,other,"cash-flow",DATE|{"account_id":localized["id"]})
        failed=queue(p,"pdf")
        expect(p.get_by_role("alert").filter(has_text="The export failed")).to_be_visible(timeout=90000)
        status=api(p,other,"reports/exports/"+failed["id"])
        assert status["status"]=="failed" and status["error_code"]=="unsupported_text" and status["download_path"] is None
        expect(p.get_by_role("button",name="Download PDF")).to_have_count(0)
        route(p,other,"cash-flow",DATE|{"account_id":localized["id"]})
        retry=queue(p,"csv"); data,_=download(p,other,retry,"csv")
        assert "客户应收款" in data.decode("utf-8-sig")
        expired_org,expired=lifecycle_fixture(org,owner_email)
        p.goto(f"{BASE}/o/{expired_org}/reports/exports/{expired}")
        expect(p.get_by_text("Expired",exact=True).first).to_be_visible(timeout=20000)
        assert p.request.get(f"{BASE}/api/v1/organizations/{expired_org}/reports/exports/{expired}/download").status==410
        shot(p,"expired")
    with journey("revoked-requester"):
        route(viewer,org,"cash-flow")
        with stopped_worker():
            rev=queue(viewer,"pdf")
            member=next(m for m in api(p,org,"memberships")["items"] if m["email"]==email)
            api(p,org,"memberships/"+member["id"],{"revoke":True},method="PATCH")
            api(viewer,org,"reports/exports/"+rev["id"],expected=404)
        viewer.goto(f"{BASE}/o/{org}/reports/exports/{csvjob['id']}")
        expect(viewer.get_by_role("heading",name="Your companies").or_(viewer.get_by_role("alert")).first).to_be_visible(timeout=20000)
        assert not viewer.get_by_role("button",name="Download CSV").count()
        assert viewer.request.get(f"{BASE}/api/v1/organizations/{org}/reports/exports/{csvjob['id']}/download").status in {403,404}


def main():
    with sync_playwright() as pw:
        browser=pw.chromium.launch(headless=True,executable_path=os.getenv("FINORA_TEST_CHROMIUM") or None)
        try: run(browser)
        finally: browser.close()
    assert set(FINISHED)==JOURNEYS and len(FINISHED)==len(JOURNEYS) and PICTURES==set(STATES)
    (SCREENSHOTS/"reporting-journeys.json").write_text(json.dumps(FINISHED)+"\n")


if __name__=="__main__":
    try: main()
    except BaseException as e:
        path=Path(__file__).resolve().parent
        frames=[{"file":Path(x.filename).name,"line":x.lineno} for x in traceback.extract_tb(e.__traceback__)
                if Path(x.filename).resolve().parent==path]
        failure={"stage":"06","case":CASE,"exception_class":type(e).__name__,"lines":frames[-24:]}
        (SCREENSHOTS/"reporting-failure.json").write_text(json.dumps(failure)+"\n")
        raise SystemExit("Reporting browser acceptance failed: "+json.dumps(failure)) from None
