"""Exact financial report scale exercise, SYNTHETIC, guarded empty PostgreSQL only.
Production totals and report contents never leave the process. Output: timings,
counts, resource sizes and versions only. First run is not an OS-cold guarantee.
"""
from collections import Counter, defaultdict
import csv
from decimal import Decimal
from hashlib import sha256
from io import StringIO
import json
import os
from pathlib import Path
import resource
from statistics import median
import subprocess
import sys
from time import perf_counter
import traceback

ROOT = Path(__file__).resolve().parents[2]
DB = "finora_reporting_benchmark_test"
HOSTS = {"127.0.0.1", "::1", "localhost"}
if (os.getenv("FINORA_DISPOSABLE_REPORT_TEST") != "1" or os.getenv("DJANGO_SETTINGS_MODULE") != "config.settings.ci"
    or os.getenv("POSTGRES_DB") != DB or os.getenv("POSTGRES_HOST") not in HOSTS or sys.flags.optimize or sys.argv[1:]):
    raise SystemExit("Explicit empty loopback reporting test DB, CI settings and active assertions required.")
sys.path.insert(0,str(ROOT / "backend"))
import django
django.setup()
from django.core.management import call_command
from django.db import connection
from django.test import Client
from django.utils import timezone
from stage_06_population import PERIOD, populate

EXPECTED = json.loads((ROOT/"tests/fixtures/stage-06-report-oracle.json").read_text())["scale"]


def prepare():
    if (connection.vendor!="postgresql" or connection.settings_dict["NAME"]!=DB
        or connection.settings_dict["HOST"] not in HOSTS or connection.introspection.table_names()):
        raise RuntimeError("Disposable empty PostgreSQL schema required.")
    with connection.cursor() as cur:
        cur.execute("SELECT current_database(),current_schema(),current_setting('log_statement'),"
                    "current_setting('log_min_error_statement'),current_setting('log_parameter_max_length_on_error')")
        if cur.fetchone()!=(DB,"public","none","panic","0"):
            raise RuntimeError("Unexpected database/schema or unsafe logging.")
    call_command("migrate",verbosity=0,interactive=False)
    call_command("seed_currencies",verbosity=0)
    return populate()


def measured(fn):
    q, locking, scans = 0, None, 0
    def observe(execute,sql,params,many,ctx):
        nonlocal q, locking, scans
        q += 1
        v = execute(sql,params,many,ctx)
        if "organizations_organization" in sql and any(s in sql for s in ("FOR UPDATE","FOR SHARE","FOR KEY SHARE")) and locking is None:
            locking=perf_counter()
        if any(s in sql for s in ('"ingestion_transaction"', '"finance_transactionclassification"', '"fx_exchangeratesnapshot"')):
            scans+=1
        return v
    with connection.execute_wrapper(observe):
        then=perf_counter()
        result=fn()
        now=perf_counter()
    size=(len(result) if isinstance(result,bytes) else len(json.dumps(result,separators=(",",":"),ensure_ascii=False).encode()))
    return result,{"elapsed_ms":round((now-then)*1000,2),"sql":q,"financial_fact_statements":scans,"bytes":size,
        "org_lock_ack_to_return_ms":None if locking is None else round((now-locking)*1000,2),
        "process_peak_mib":round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss/(1024**(2 if sys.platform=="darwin" else 1)),2)}


def series(runs):
    return {"n":len(runs),"p50_ms":round(median(r["elapsed_ms"] for r in runs),2),
            "max_ms":max(r["elapsed_ms"] for r in runs),"max_bytes":max(r["bytes"] for r in runs),
            "min_sql":min(r["sql"] for r in runs),"max_sql":max(r["sql"] for r in runs),
            "process_peak_mib":max(r["process_peak_mib"] for r in runs)}


def subset(real, literal):
    assert all(real[k]==v for k,v in literal.items())


def totals(report):
    for c in ("USD","EUR"):
        subset(report["native"][c],EXPECTED[c])
    subset(report["base_flow"],EXPECTED["base_flow"])
    subset(report["base_flow"]["operating_known"],EXPECTED["operating_known"])
    assert report["status"]=="incomplete" and "closing" not in report["base_flow"]
    assert len(report["buckets"])==30
    assert sum((Decimal(b["base_flow"]["net"]) for b in report["buckets"] if b["base_flow"]),Decimal(0))==Decimal(EXPECTED["base_flow"]["net"])
    assert report["comparison"]["base_flow"]["net"]=="0.00"
    assert all(row["percent"] is None for row in report["comparison"]["delta"].values())


def check_row(e, seen, pieces, native, known):
    if e["type"]!="posting":
        return
    assert e["period"]=="current" and e["transaction_id"] not in seen
    seen.add(e["transaction_id"])
    value=Decimal(e["native_amount"])
    native[e["currency"]]["inflows" if value>0 else "outflows"]+=abs(value)
    assert sum(Decimal(x["native_amount"]) for x in e["components"])==value
    pieces[0]+=len(e["components"])
    if e["base_amount"] is not None:
        base=Decimal(e["base_amount"])
        assert sum(Decimal(x["base_amount"]) for x in e["components"])==base
        known["inflows" if base>0 else "outflows"]+=abs(base)
        known["valued"]+=1
    else:
        assert all(x["base_amount"] is None for x in e["components"])
        known["missing"]+=1


def verify_sources(seen,pieces,native,known):
    assert len(seen)==EXPECTED["period_postings"] and pieces[0]==EXPECTED["components"]
    assert set(native)=={"EUR","USD"}
    for code in native:
        for name in ("inflows","outflows"):
            assert native[code][name]==Decimal(EXPECTED[code][name])
    for name in ("inflows","outflows"):
        assert known[name]==Decimal(EXPECTED["base_flow"][name])
    assert (known["valued"],known["missing"])==(18000,2000)


def main():
    user,org,_=prepare()
    from apps.reporting.models import ReportSnapshot
    from apps.reporting.render import render
    client=Client(enforce_csrf_checks=True, HTTP_HOST="localhost")
    client.force_login(user)
    prefix=f"/api/v1/organizations/{org.pk}"
    # Genuine synchronizer token. No public endpoint is exempted for a benchmark.
    assert client.get("/api/v1/auth/csrf").status_code==200
    headers={"HTTP_X_CSRFTOKEN":client.cookies["csrftoken"].value}

    def read(path,params):
        r=client.get(prefix+path,params)
        assert r.status_code==200
        return r.json()
    def request(path,body):
        r=client.post(prefix+path,body,content_type="application/json",**headers)
        assert r.status_code==201
        return r.json()
    q={**PERIOD,"bucket":"day","comparison":"previous","display":"base_flow"}
    print("Synthetic 20k two-tenant fixture prepared.",file=sys.stderr,flush=True)
    first,cold=measured(lambda:read("/reports/cash-flow",q))
    totals(first)
    warm=[]
    for _ in range(3):
        v,t=measured(lambda:read("/reports/cash-flow",q))
        totals(v)
        warm.append(t)
    dash,dt=measured(lambda:read("/dashboard",q))
    totals(dash)
    aging,ot=measured(lambda:read("/reports/obligations",{"as_of":timezone.now().date().isoformat()}))
    group,=aging["obligations"]["groups"]
    assert (group["count"],group["face_amount"],group["outstanding_amount"],group["overdue_amount"])==(48,"1200.00","1140.00","1140.00")
    b={v["band"]:v for v in group["aging"]}
    assert (b["days_91_plus"]["count"],b["days_91_plus"]["amount"])==(48,"1140.00")
    reviewed={"type":"cash-flow","query":first["query"],"report_token":first["report_token"],
        "expected_data_revision":first["scope"]["data_revision"],"expected_fingerprint":first["fingerprint"]}
    s,cap=measured(lambda:request("/reports/snapshots",reviewed))
    assert s["fingerprint"]==first["fingerprint"] and s["evidence_count"]==first["evidence_count"]
    pagepath=f"/reports/snapshots/{s['id']}/evidence"
    prof={n:measured(lambda:read(pagepath,{"limit":n}))[1] for n in (1,20,50)}
    assert len({v["sql"] for v in prof.values()})==1 and not any(v["financial_fact_statements"] for v in prof.values())
    cursor,count,seen,pieces=None,0,set(),[0]
    native,known=defaultdict(Counter),Counter()
    cursors=set(); pages=[]
    while True:
        page,t=measured(lambda:read(pagepath,{"limit":50,**({"cursor":cursor} if cursor else {})}))
        pages.append(t)
        assert t["financial_fact_statements"]==0
        assert page["total"]==s["evidence_count"] and page["fingerprint"]==first["fingerprint"] and 0<len(page["items"])<=50
        for event in page["items"]:
            check_row(event,seen,pieces,native,known)
        count+=len(page["items"]); cursor=page["next_cursor"]
        if cursor is None:
            break
        assert cursor not in cursors and count<page["total"]
        cursors.add(cursor)
    assert count==s["evidence_count"]
    verify_sources(seen,pieces,native,known)
    model=ReportSnapshot.objects.get(pk=s["id"])
    generated=timezone.now()
    blob,ct=measured(lambda:render(model,"csv",generated))
    verify_csv(blob,first,seen)
    del blob
    pdf,pt=measured(lambda:render(model,"pdf",generated))
    assert pdf.startswith(b"%PDF-")
    parsed=subprocess.run(["pdftotext","-layout","-","-"],input=pdf,stdout=subprocess.PIPE,
                          stderr=subprocess.DEVNULL,check=True,timeout=60).stdout.decode("utf-8")
    numerical=parsed.replace(",","").replace("\u00a0","")
    for amount in ("114000.00","11000.00","121800.00","94800.00"):
        assert amount in numerical
    assert "incomplete" in parsed.lower() and "EUR" in parsed and "USD" in parsed
    with connection.cursor() as c:
        c.execute("SELECT current_setting('server_version'),pg_database_size(current_database()),"
                  "(SELECT temp_bytes FROM pg_stat_database WHERE datname=current_database()),"
                  "(SELECT coalesce(sum(pg_total_relation_size(oid)),0) FROM pg_class WHERE relkind='r' AND relname LIKE 'reporting_%')")
        ver,db_bytes,temp_bytes,evidence_bytes=c.fetchone()
    stats={"postgresql":ver,"python":sys.version.split()[0],"postings":len(seen),"components":pieces[0],"neighbor_postings":64,
           "accounts_in_scope":3,"transfer_pairs":1000,"obligations":48,"settlement_links":24,"releases":12,
           "cold_after_seed_not_os_cache_flush":cold,"warm_report":series(warm),"dashboard":dt,"aging":ot,"snapshot_capture":cap,
           "page_by_limit":prof,"all_pages":series(pages),"distinct_postings_verified":len(seen),"evidence_count":count,
           "csv_generation":ct,"pdf_generation":pt,"database_bytes":db_bytes,"database_cumulative_temp_bytes":temp_bytes,
           "report_relations_with_indexes_bytes":int(evidence_bytes)}
    print(json.dumps(stats,sort_keys=True))


def verify_csv(blob,report,seen):
    reader=csv.DictReader(StringIO(blob.decode("utf-8-sig")))
    assert reader.fieldnames==["section","path","field","currency","value","status","source_id","details_json"]
    raw_ids=set()
    summary=set()
    pieces=[0]; native=defaultdict(Counter); known=Counter()
    for row in reader:
        if row["section"]=="evidence":
            details=json.loads(row["details_json"])
            check_row(details,raw_ids,pieces,native,known)
        else:
            summary.add((row["field"],row["value"]))
    verify_sources(raw_ids,pieces,native,known)
    assert raw_ids==seen
    for c in ("USD","EUR"):
        for field in ("opening","closing","net"):
            assert (field,report["native"][c][field]) in summary
    assert ("net",report["base_flow"]["net"]) in summary


if __name__=="__main__":
    try:
        main()
    except Exception as e:
        # Do not leak SQL, query parameters, DTOs, captured data, CSRF or credential strings.
        locations=[(Path(x.filename).name,x.lineno) for x in traceback.extract_tb(e.__traceback__)
                   if Path(x.filename).name in {"stage_06_reporting.py","stage_06_population.py"}]
        raise SystemExit(f"Reporting benchmark failed: {type(e).__name__}, frames {locations}") from None
