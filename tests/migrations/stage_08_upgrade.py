"""Full Stage 07 -> 08 table/trigger/hash and application evidence comparison; disposable PG only."""
from hashlib import sha256
import json
import os
from pathlib import Path
import secrets
import subprocess
import sys
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[2]
BASE = "c515b33565b6fe6643eee91e8cb3f396d7c4c443"
if (sys.flags.optimize or len(sys.argv) != 4 or sys.argv[1] not in {"seed","upgrade"}
        or os.environ.get("FINORA_DISPOSABLE_MIGRATION_TEST")!="1"
        or os.environ.get("DJANGO_SETTINGS_MODULE")!="config.settings.ci"
        or os.environ.get("POSTGRES_DB")!="finora_test"
        or os.environ.get("POSTGRES_HOST") not in {"127.0.0.1","localhost","::1"}
        or os.environ.get("FINORA_BANK_MODE")!="synthetic_test" or os.environ.get("FINORA_BANK_ISOLATED_TEST")!="1"):
    raise SystemExit("Require pinned 07 checkout and marked disposable loopback PostgreSQL/Redis; active assertions required.")
mode, olddir, target=sys.argv[1],Path(sys.argv[2]).resolve(),Path(sys.argv[3])
if subprocess.check_output(["git","-C",str(olddir),"rev-parse","HEAD"],text=True).strip()!=BASE:
    raise SystemExit("Wrong Stage 07 source")
tree=olddir if mode=="seed" else ROOT
sys.path[:0]=[str(tree/"tests/migrations"),str(tree/"backend")]
# Reuse the already reviewed historical column and guard inventory, not candidate-oracle calculations.
# Its CLI validates the same local environment; this import is not the older program's main function.
sys.argv=[sys.argv[0],str(target)]
import stage_07_upgrade as h
from django.apps import apps
from django.core.management import call_command
from django.db import DatabaseError, connection
from django.db.migrations.executor import MigrationExecutor
from django.db.migrations.exceptions import IrreversibleError
from django.test import Client
from django.utils import timezone
from rest_framework.test import APIClient
from apps.accounts import services as accounts
from apps.identity.models import User
from apps.integration import review, tasks
from apps.integration.models import ExternalAccount, IntegrationConnection
from apps.organizations import services as orgs
from apps.organizations.models import Organization
from apps.reporting.models import ReportSnapshot


def request(c, path, body=None, *, tag=None, codes=(200,201)):
    hdr={"HTTP_IDEMPOTENCY_KEY":str(uuid4()),"HTTP_X_CSRFTOKEN":c.cookies["csrftoken"].value}
    if tag is not None: hdr["HTTP_IF_MATCH"]=tag
    r=c.get(path) if body is None else c.post(path,body,content_type="application/json",**hdr)
    assert r.status_code in codes, f"Public migration fixture route returned HTTP {r.status_code}"
    return r.json()


def seed_approved():
    password=secrets.token_urlsafe(32)
    u=User.objects.create_user("assistant-prior-bank@example.test",password=password,verified_at=timezone.now())
    o=orgs.create_org(u,{"name":"Synthetic assistant prior bank","base_currency":"USD","timezone":"UTC",
                         "reporting_start":"2020-01-01"},uuid4())
    ac=accounts.create(u,o.pk,{"name":"Migration bank","currency":"USD","type":"bank",
                       "opening_balance":"0","opening_on":"2020-01-01"},str(uuid4()),uuid4())
    c=Client(enforce_csrf_checks=True,HTTP_HOST="localhost"); c.force_login(u)
    assert c.get("/api/v1/auth/csrf").status_code==200
    p=f"/api/v1/organizations/{o.pk}/integrations/"
    request(c,p+"reauthenticate",{"password":password})
    at=request(c,p+"consent/start",{})
    cx=request(c,p+"consent/complete",{"attempt_id":at["id"],"state":at["state"],"public_token":at["link_token"]})
    cid=cx["id"]; base=p+"connections/"+cid
    ea=ExternalAccount.objects.get(connection_id=cid,organization=o,currency="USD",supported=True)
    request(c,base+"/account-mappings",{"external_account_id":str(ea.pk),"financial_account_id":ac["id"],
            "reason":"Synthetic Stage 07 source explicitly mapped"},tag=cx["etag"])
    row=request(c,base+"/sync",{},tag=request(c,base)["etag"],codes=(202,))
    tasks.execute(str(o.pk),row["id"])
    vs=[r for r in review.inbox(u,o.pk,cid,{"limit":"50"})["items"] if r["description"]=="Synthetic payment"]
    assert len(vs)==1
    d=review.detail(u,o.pk,cid,vs[0]["id"])
    assert "approve" in d["allowed_actions"]
    review.decide(u,o.pk,cid,d["id"],{"action":"approve","reason":"Explicit reviewed synthetic historical posting"},
                  d["etag"],str(uuid4()),uuid4())


def report_hash():
    u=User.objects.get(email="upgrade-fixture@example.test")
    o=Organization.objects.get(name="Upgrade fixture")
    snap=ReportSnapshot.objects.get(organization=o,actor=u)
    return h.captured_safe(u,o,snap)


def bank_hash():
    u=User.objects.get(email="assistant-prior-bank@example.test")
    cx=IntegrationConnection.objects.get(organization__name="Synthetic assistant prior bank")
    rows=review.inbox(u,cx.organization_id,cx.pk,{"limit":"50"})
    assert rows["next_cursor"] is None and rows["total"] >= 2
    return h.copy_hash([rows,[review.detail(u,cx.organization_id,cx.pk,x["id"]) for x in rows["items"]]])


def check_db():
    with connection.cursor() as c:
        c.execute("SELECT current_database(),current_schema(),current_setting('log_statement'),"
                  "current_setting('log_min_error_statement'),current_setting('log_parameter_max_length_on_error')")
        assert c.fetchone()==("finora_test","public","none","panic","0")
    assert ("integration","0001_initial") in h.installed() and not any(app=="assistant" for app,name in h.installed())


def baseline():
    seed_approved()
    payload=h.schema()
    content=h.content(payload)
    mandatory=("ingestion_transaction","ingestion_transactionsource","finance_transfer","finance_refund",
               "finance_loan","finance_obligation","finance_obligationsettlement","finance_reconciliation",
               "finance_reconciliationevidence","fx_exchangeratesnapshot","reporting_reportsnapshot",
               "reporting_reportexportjob","reporting_reportevidence","audit_auditlog","integration_integrationconnection",
               "integration_providerevent","integration_provideridentity","integration_reviewdecision")
    assert len(payload)>=45 and all(content[k][0]>0 for k in mandatory)
    out=dict(columns=payload,rows=content,guards=h.guards(),indexes=h.indexes(),permissions=h.permissions(),
             applied=sorted(h.installed()),targets=MigrationExecutor(connection).loader.graph.leaf_nodes(),
             report=report_hash(),bank=bank_hash())
    with target.open("x") as f: json.dump(out,f,separators=(",",":"))


def upgrade():
    old=json.loads(target.read_bytes()); cols=old["columns"]
    before=set(map(tuple,old["applied"]))
    def exact():
        assert h.installed()==before, "Applied migrations differ before upgrade"
        assert h.schema()==cols, "Column schema differs before upgrade"
        state=h.content(cols)
        assert state==old["rows"], "Pre-upgrade row mismatch: "+",".join(k for k in cols if state[k]!=old["rows"][k])
        assert h.guards()==old["guards"] and h.indexes()==old["indexes"]
    def advance():
        call_command("migrate",verbosity=0,interactive=False)
        assert before < h.installed() and any(a=="assistant" for a,_ in h.installed())
        now=h.schema()
        assert all(now.get(t)==columns for t,columns in cols.items()), "Historical column changed"
        assert h.content(cols)==old["rows"], "Historical row digest changed"
        for name, fresh, previous in (("guard",h.guards(),old["guards"]),("index",h.indexes(),old["indexes"])):
            assert all(fresh.get(k)==v for k,v in previous.items()), f"Existing {name} modified or lost"
        assert set(map(tuple,old["permissions"]))<=set(map(tuple,h.permissions()))
        assert (report_hash(),bank_hash())==(old["report"],old["bank"]), "Historical authorized projection changed"
    exact(); advance()
    MigrationExecutor(connection).migrate(list(map(tuple,old["targets"]))+[("assistant",None)])
    exact(); advance()
    user=User.objects.get(email="upgrade-fixture@example.test"); org=Organization.objects.get(name="Upgrade fixture")
    c=Client(enforce_csrf_checks=True,HTTP_HOST="localhost"); c.force_login(user)
    assert c.get("/api/v1/auth/csrf").status_code==200
    root=f"/api/v1/organizations/{org.pk}/assistant/threads"
    th=request(c,root,{},codes=(201,))
    assert request(c,root+"/"+th["id"])["id"]==th["id"]
    assert apps.get_model("assistant","AssistantThread").objects.filter(pk=th["id"],organization=org,actor=user).exists()
    allcols=h.schema()
    def state(): return h.installed(),h.schema(),h.guards(),h.indexes(),h.content(allcols)
    saved=state()
    try:
        call_command("migrate","assistant","zero",verbosity=0,interactive=False)
    except (DatabaseError,IrreversibleError,RuntimeError) as e:
        msg=str(e).lower()
        assert any(s in msg for s in ("assistant","conversation")) and any(s in msg for s in ("rollback","downgrade","reverse","refus"))
    else: raise AssertionError("Populated assistant reversal must refuse before losing a row or guard")
    assert saved==state() and report_hash()==old["report"] and bank_hash()==old["bank"]
    print(json.dumps(dict(stage="08",historical_tables=len(cols),historical_guards=len(old["guards"]),
            historical_rows=sum(v[0] for v in old["rows"].values()),prior_report_and_export=True,prior_approved_bank=True,
            empty_reverse_reapply=True,populated_reverse_refused=True),sort_keys=True))


check_db()
baseline() if mode=="seed" else upgrade()
