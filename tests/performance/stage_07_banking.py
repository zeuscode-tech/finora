"""Bounded synthetic feed -> real provider/worker service -> separately reviewed postings.

An isolated fresh PostgreSQL, Redis and disposable local provider only. The same
worker entry point executes in this timing process; hosted banking-browser separately
requires actual Celery/Beat recovery. Output is numeric, no raw provider data or IDs.
"""
from base64 import b64encode
from datetime import date, timedelta
from decimal import Decimal
import json
import os
from pathlib import Path
import resource
from secrets import token_bytes
from statistics import median
import sys
from time import perf_counter
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[2]
DB = "finora_banking_benchmark_test"
HOSTS = {"127.0.0.1", "localhost", "::1"}
if (os.getenv("FINORA_DISPOSABLE_BANKING_TEST") != "1" or os.getenv("POSTGRES_DB") != DB or
    os.getenv("POSTGRES_HOST") not in HOSTS or os.getenv("DJANGO_SETTINGS_MODULE") != "config.settings.ci" or
    os.getenv("FINORA_BANK_MODE") != "synthetic_test" or os.getenv("FINORA_BANK_ISOLATED_TEST") != "1" or
    sys.flags.optimize or len(sys.argv) != 1):
    raise SystemExit("Require a fresh explicitly disposable loopback banking DB and synthetic provider.")
sys.path.insert(0, str(ROOT / "backend"))
import psycopg
from psycopg import sql
import django
django.setup()
from django.core.management import call_command
from django.db import connection, transaction
from django.test import Client
from django.utils import timezone
from apps.identity.models import User
from apps.integration import lifecycle, review, tasks
from apps.integration.event_models import ProviderEvent, ProviderIdentity, ReviewDecision
from apps.integration.models import ExternalAccount, IntegrationConnection, SyncJob, SyncRound
from apps.integration.providers import get_provider
from apps.ingestion.models import Transaction as Posting, TransactionSource
from apps.organizations import services as orgs
from apps.accounts import services as accounts

ORACLE = json.loads((ROOT / "tests/fixtures/stage-07-banking-oracle.json").read_text())["scale"]


def prepare():
    # Never reuse or destroy a pre-existing DB, including one from a previous benchmark.
    cfg = connection.settings_dict
    assert cfg["NAME"] == DB and cfg["USER"] == "finora" and cfg["HOST"] in HOSTS
    with psycopg.connect(dbname="postgres", host=cfg["HOST"], port=cfg["PORT"], user=cfg["USER"],
                         password=cfg["PASSWORD"], autocommit=True) as db:
        assert db.execute("SELECT current_setting('log_min_error_statement'), current_setting('log_statement'), "
                          "current_setting('log_parameter_max_length_on_error')").fetchone() == ("panic","none","0")
        db.execute(sql.SQL("CREATE DATABASE {} TEMPLATE template0").format(sql.Identifier(DB)))
    assert connection.vendor == "postgresql" and not connection.introspection.table_names()
    call_command("migrate", interactive=False, verbosity=0)
    call_command("seed_currencies", verbosity=0)


def timed(func):
    n, held, maxorg = 0, [], []
    lock = [None]
    began = perf_counter()
    # After lock acquisition until actual transaction completion. No network wait
    # between transactions is charged, unlike timing until the next SQL statement.
    def sample(run, query, params, many, ctx):
        nonlocal n
        n += 1
        result = run(query, params, many, ctx)
        if lock[0] is None and "organizations_organization" in query and "FOR UPDATE" in query:
            start = perf_counter()
            lock[0] = start
            def committed():
                interval = perf_counter()-start
                held.append(interval); maxorg.append(interval)
                lock[0] = None
            transaction.on_commit(committed)
        return result
    with connection.execute_wrapper(sample):
        value=func()
    end=perf_counter()
    assert lock[0] is None, "Measured work has not committed the tenant lock"
    return value, {"ms": round((end-began)*1000, 2), "sql": n,
                   "org_lock_upper_ms":round(sum(held)*1000,2),
                   "longest_org_lock_upper_ms":round(max(maxorg,default=0)*1000,2)}


def api(client, org_id, path, data=None, *, tag=None, expect=(200,)):
    url=f"/api/v1/organizations/{org_id}/integrations/"+path
    if data is None:
        r=client.get(url)
    else:
        hdr={"HTTP_X_CSRFTOKEN":client.cookies["csrftoken"].value,"HTTP_IDEMPOTENCY_KEY":str(uuid4())}
        if tag is not None:
            hdr["HTTP_IF_MATCH"]=tag
        r=client.post(url, data, content_type="application/json", **hdr)
    if r.status_code not in expect:
        raise RuntimeError(f"Unexpected HTTP {r.status_code} on banking benchmark route {path.split('/')[0]}")
    return r.json()


def workspace(label):
    secret=b64encode(token_bytes(32)).decode()
    user=User.objects.create_user(f"bank-scale-{label}@example.test", password=secret, verified_at=timezone.now())
    org=orgs.create_org(user, {"name": "Synthetic banking "+label,"base_currency":"USD","timezone":"UTC",
                              "reporting_start":"2020-01-01"},uuid4())
    local=accounts.create(user,org.pk,{"name":"Synthetic mapped bank","currency":"USD","type":"bank",
                           "opening_balance":"0","opening_on":"2020-01-01"},str(uuid4()),uuid4())
    c=Client(enforce_csrf_checks=True,HTTP_HOST="localhost")
    c.force_login(user)
    assert c.get("/api/v1/auth/csrf").status_code==200
    api(c,org.pk,"reauthenticate",{"password":secret})
    at=api(c,org.pk,"consent/start",{},expect=(200,201))
    assert at["mode"]=="synthetic_test"
    res=api(c,org.pk,"consent/complete",{"attempt_id":at["id"],"state":at["state"],"public_token":at["link_token"]},expect=(200,201))
    cx=IntegrationConnection.objects.get(pk=res["id"],organization=org)
    ext=ExternalAccount.objects.get(connection=cx,organization=org,currency="USD",supported=True)
    api(c,org.pk,f"connections/{cx.pk}/account-mappings",
        {"external_account_id":str(ext.pk),"financial_account_id":local["id"],"reason":"Independently reviewed synthetic mapping"},
        tag=res["etag"],expect=(200,201))
    return user, org, c, cx, ext, local


def execute(ws):
    u,o,client,cx,ext,local=ws
    base=f"connections/{cx.pk}"
    current=api(client,o.pk,base)
    job=api(client,o.pk,base+"/sync",{},tag=current["etag"],expect=(202,))
    assert job["state"]=="queued"
    _,measure=timed(lambda:tasks.execute(str(o.pk),str(job["id"])))
    row=SyncJob.objects.get(pk=job["id"],organization=o,connection=cx)
    assert row.state == "success", f"Worker did not commit coherent round ({row.state}, {row.error_code})"
    rnd=SyncRound.objects.get(job=row,state="sealed")
    assert rnd.page_count <= 50 and rnd.final_cursor_digest
    cx.refresh_from_db()
    assert cx.cursor_digest == rnd.final_cursor_digest
    return row.new_facts,rnd.page_count,measure


def event(i, aid):
    # Exact strings in the *provider's* sign convention; data generation does not compute expected totals.
    offset = i if i<100 else 175
    day = (date(2024,1,1)+timedelta(days=offset)).isoformat()
    amount = "-1.00" if i<100 else "-2.25"
    related = None; pending = False
    if i in (19992,19993):
        amount, day = "-6.00", "2024-09-01"
    if 19994<=i<=19997:
        amount,day,pending="-5.00","2024-09-02",i in (19994,19995)
        if i>=19996:
            related=f"fin07-{i-2:05d}"
    if i>=19998:
        amount, day="-7.00","2024-09-03"  # two valid observations explicitly excluded, not discarded
    return dict(change="added", account_id=aid,transaction_id=f"fin07-{i:05d}",pending=pending,
                pending_transaction_id=related,amount=amount,currency="USD",date=day,
                description=f"Synthetic workload {i:05d}")


def summary(metrics):
    return dict(first_ms=metrics[0]["ms"], warm_median_ms=median(r["ms"] for r in metrics[1:] or metrics),
                max_ms=max(r["ms"] for r in metrics),max_queries=max(r["sql"] for r in metrics),
                max_org_lock_upper_ms=max(r["longest_org_lock_upper_ms"] for r in metrics))


def sizes():
    with connection.cursor() as cur:
        cur.execute("SELECT pg_database_size(current_database()),temp_bytes FROM pg_stat_database "
                    "WHERE datname=current_database()")
        return cur.fetchone()


def main():
    prepare()
    adapter=get_provider("synthetic_test")
    ws=workspace("primary"); neighbor=workspace("neighbor")
    user,org,client,cx,ext,local=ws
    orgid,connid=org.pk,cx.pk
    def ecount():return ProviderEvent.objects.filter(organization=org,connection=cx).count()
    def idcount():return ProviderIdentity.objects.filter(organization=org,connection=cx).count()
    execute(ws);execute(neighbor)
    pre,ids_before=ecount(),idcount()
    assert not Posting.objects.filter(organization=org).exists()
    rawitem,aid=lifecycle.item_identity(cx),lifecycle.external_identity(ext)
    nitem,naid=lifecycle.item_identity(neighbor[3]),lifecycle.external_identity(neighbor[4])
    adapter.append_fixture(nitem,[event(i,naid) for i in range(31)])
    execute(neighbor)
    adapter.append_fixture(rawitem,[event(0,aid)])
    first_count, first_pages, first_metrics=execute(ws)
    assert first_count==1
    all_counts,pages,scans = first_count,first_pages,[first_metrics]
    db_before,tmp_before=sizes()
    # Bounded pages and rounds are sealed independently; normal provider path, no ORM writes of source facts.
    for lo in range(1,20000,2500):
        hi=min(20000,lo+2500)
        for a in range(lo,hi,100):
            adapter.append_fixture(rawitem,[event(i,aid) for i in range(a,min(hi,a+100))])
        n,p,m=execute(ws);all_counts+=n;pages+=p;scans.append(m)
        print("Synthetic progress:", min(hi,20000),flush=True)
    assert all_counts==int(ORACLE["inventories"]) and ecount()-pre==idcount()-ids_before==all_counts
    assert not Posting.objects.filter(organization=org).exists()
    # A repeat round with changed cursor, exact old entries: not merely an empty fetch.
    adapter.append_fixture(rawitem,[event(i,aid) for i in range(100)])
    n,_,_=execute(ws)
    assert n==ORACLE["after_replay_new_events"] and ecount()==pre+20000
    assert not ProviderEvent.objects.filter(organization=neighbor[1],connection=cx).exists()
    # Read through actual actor-scoped pages while a distinct tenant can access its own connection.
    from concurrent.futures import ThreadPoolExecutor
    from django.db import close_old_connections, connections
    def other():
        close_old_connections()
        try:
            r=review.inbox(neighbor[0],neighbor[1].pk,neighbor[3].pk,{"limit":"100"})
            return r["total"], {v["id"] for v in r["items"]}
        finally: connections.close_all()
    q={"limit":"100"}; vals=set(); selected=[];exclude=[];reads=[]
    with ThreadPoolExecutor(max_workers=1) as pool:
        concurrent=pool.submit(other)
        while True:
            result,mt=timed(lambda:review.inbox(user,orgid,connid,q))
            assert result["total"]<=pre+20000
            assert mt["sql"] < 35, "Page-size dependent DB calls"
            reads.append(mt)
            if len(reads) in (1,2) or len(reads)%25==0:
                print("Inbox page sample:",len(reads),"latency_ms",mt["ms"],"sql",mt["sql"],flush=True)
            for r in result["items"]:
                assert r["id"] not in vals; vals.add(r["id"])
                if r["description"].startswith("Synthetic workload"):
                    i=int(r["description"].rsplit(" ",1)[1])
                    if i<100: selected.append((i,r["id"]))
                    if i>=19998: exclude.append(r["id"])
            if not result["next_cursor"]:
                assert len(vals)==result["total"]
                break
            assert len(vals)<result["total"]
            q["cursor"]=result["next_cursor"]
        other_total,other_ids=concurrent.result(timeout=10)
        assert other_total>=31 and not vals.intersection(other_ids)
    assert len(selected)==ORACLE["review_count"] and len(exclude)==2
    approvals=[]
    for i,eid in sorted(selected):
        r=review.detail(user,orgid,connid,eid)
        assert r["amount"]=="1.00" and r["currency"]=="USD" and "approve" in r["allowed_actions"]
        _,mt=timed(lambda:review.decide(user,orgid,connid,eid,{"action":"approve","reason":"Reviewed unique synthetic native movement"},
                    r["etag"],str(uuid4()),uuid4()))
        approvals.append(mt)
    for eid in exclude:
        r=review.detail(user,orgid,connid,eid)
        review.decide(user,orgid,connid,eid,{"action":"exclude","reason":"Synthetic reviewed exclusion"},r["etag"],str(uuid4()),uuid4())
    from django.db.models import Sum
    t=Posting.objects.filter(organization=org,account_id=local["id"])
    assert t.count()==TransactionSource.objects.filter(organization=org,source_type="provider").count()==100
    assert t.aggregate(net=Sum("amount"))["net"]==Decimal(ORACLE["signed_selected_total"])
    assert ReviewDecision.objects.filter(organization=org,action="exclude").count()==2
    assert not Posting.objects.filter(organization=neighbor[1]).exists()
    # A *separate* neighbor item receives 125 known modifications of one existing identity.
    # This measures signed keyset history without inflating 20,000 primary events/IDs.
    revisions=[dict(event(0,naid),change="modified",description=f"Synthetic version {v:03d}") for v in range(1,126)]
    adapter.append_fixture(nitem,revisions)
    added,history_provider_pages,_=execute(neighbor)
    assert added==125 and history_provider_pages==2
    hist_id=ProviderEvent.objects.get(organization=neighbor[1],connection=neighbor[3],description="Synthetic version 125").pk
    history=[]; versions=[];seen_history=set(); params={"limit":"50"}
    while True:
        section,cost=timed(lambda:review.history(neighbor[0],neighbor[1].pk,neighbor[3].pk,hist_id,params))
        assert section["total"]==126 and cost["sql"]<20
        history.append(cost)
        for e in section["items"]:
            assert e["id"] not in seen_history;seen_history.add(e["id"]);versions.append(e["version"])
        if not section["next_cursor"]:break
        assert len(versions)<126
        params["cursor"]=section["next_cursor"]
    assert versions==list(range(126,0,-1)) and len(history)==3
    after,tmp_after=sizes()
    print(json.dumps({"provider":"synthetic_test","normalized_events":all_counts,"new_identities":idcount()-ids_before,
         "replay_new_events":0,"source_postings":100,"native_signed_total":"100.00","excluded":2,
         "seed_events_separate":pre,"other_tenant_visible":0,"sync_pages":pages,"sync_rounds":len(scans),
         "inbox_pages":len(reads),"commit_cursor_verified":True,"explicit_approval_runs":len(approvals),
         "rounds":summary(scans),"approvals":summary(approvals),"inbox":summary(reads),
         "neighbor_history_pages":len(history),"neighbor_history_versions":len(versions),"history":summary(history),
         "pg_bytes_delta":after-db_before,"pg_temp_delta":tmp_after-tmp_before,
         "process_maxrss_kib":resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
         "lock_note":"Application-side upper bound; no production SLA."},sort_keys=True))


if __name__=="__main__":
    main()
