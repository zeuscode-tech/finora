"""Only test containers, synthetic organizations. No arbitrary statements, clock edits, raw bytes or production hooks."""
from datetime import timedelta
from hashlib import sha256
import os
import sys
from uuid import UUID, uuid4

if (sys.flags.optimize or os.environ.get("FINORA_DISPOSABLE_ASSISTANT_E2E")!="1" or
    os.getenv("DJANGO_SETTINGS_MODULE") not in {"config.settings.development","config.settings.ci"} or
    os.getenv("POSTGRES_HOST") not in {"db","127.0.0.1","localhost"} or
    not 3<=len(sys.argv)<=4):
    raise SystemExit("Isolated Stage 08 browser fixture only.")
import django
django.setup()
from django.db import connection, transaction
from django.utils import timezone
from apps.assistant import jobs
from apps.assistant.models import AssistantJob
from apps.identity.models import User
from apps.organizations.models import Organization
from apps.organizations.services import membership, create_org
from apps.accounts import services as accts
from apps.finance import reporting
from apps.reporting import services
from apps.reporting.report_token import issue
from unittest.mock import patch

op=sys.argv[1]; org=Organization.objects.get(pk=UUID(sys.argv[2]))
assert org.name.startswith("Synthetic assistant ") and connection.vendor=="postgresql"
if op=="digest" and len(sys.argv)==3:
    # Compare the actual tenant's entire ledger, value/approval history, access state,
    # role rows and provider/report records. Audit is intentionally append-only on chat usage.
    h=sha256();rows=0
    with transaction.atomic(),connection.cursor() as c:
        c.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        c.execute("SELECT table_name,column_name FROM information_schema.columns WHERE table_schema='public' "
                  "AND column_name IN ('organization_id','id') ORDER BY table_name,column_name")
        tables={name for name,col in c.fetchall() if col=="organization_id" and name.split("_")[0] in
                {"finance","accounts","integration","ingestion","fx","reporting","organizations"}}
        assert len(tables)>20
        for table in sorted(tables):
            c.execute("SELECT row_to_json(r)::text FROM "+connection.ops.quote_name(table)+
                      ' AS r WHERE organization_id=%s ORDER BY row_to_json(r)::text COLLATE "C"',[org.pk])
            h.update(table.encode())
            for row, in c: h.update(row.encode()+b"\n"); rows+=1
    h.update(str(org.data_revision).encode());print(h.hexdigest())
elif op=="abandon" and len(sys.argv)==4:
    j=AssistantJob.objects.get(organization=org,turn_id=UUID(sys.argv[3]))
    assert j.state=="queued" and j.attempts==0 and j.created_at>=timezone.now()-timedelta(minutes=3)
    assert jobs.claim(org.pk,j.pk)
    os._exit(73)  # real DB claim committed, process disappears without ack or result
elif op=="attempts" and len(sys.argv)==4:
    j=AssistantJob.objects.get(organization=org,turn_id=UUID(sys.argv[3]));print(j.attempts)
elif op=="short-capture" and len(sys.argv)==4:
    email=sys.argv[3];assert email.startswith("assistant-") and email.endswith("@example.test")
    u=User.objects.get(email=email,is_active=True)
    assert membership(u,org.pk,owner=True).organization_id==org.pk
    # Preserve the actual immutable database constraint expires_at = captured_at + 24h.
    # Backdate ONLY creation of an entirely new synthetic workspace and its captured source
    # in THIS fixture process. No existing customer/source, server clock or stored timestamp is edited.
    recorded=timezone.now()-timedelta(hours=24)+timedelta(seconds=48)
    with patch("django.utils.timezone.now",return_value=recorded):
        expired_org=create_org(u,{"name":"Synthetic assistant expiring capture","timezone":"UTC","base_currency":"USD",
                               "reporting_start":"2020-01-01"},uuid4())
        accts.create(u,expired_org.pk,{"name":"Synthetic expiring source","type":"bank","currency":"USD",
                     "opening_balance":"7.00","opening_on":"2020-01-01"},str(uuid4()),uuid4())
        q={"from":"2024-04-01","to_exclusive":"2024-05-01"};kind="cash-flow"
        r=reporting.project(u,expired_org.pk,kind,q)
        b={"type":kind,"query":q,"report_token":issue(u,expired_org.pk,kind,q,r),
           "expected_fingerprint":r["fingerprint"],"expected_data_revision":r["scope"]["data_revision"]}
        src=services.capture(u,expired_org.pk,b,uuid4())
    assert src.expires_at-src.captured_at==timedelta(hours=24) and src.expires_at>timezone.now()
    print(str(expired_org.pk)+":"+str(src.pk))
else:
    raise SystemExit("Bounded operation not recognized.")
