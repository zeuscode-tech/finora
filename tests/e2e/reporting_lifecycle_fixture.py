"""Guarded synthetic fixtures for lease-loss and 24-hour browser expiry gates.

This is a test-only subprocess, never registered as an endpoint or management
command. No time change in any running server, no direct expiry/status edits,
no SQL modification or purge of other jobs. Source and rendered bytes are not
returned. Expired is checked against REAL wall time by the browser.
"""
from datetime import timedelta
import os
import re
import sys
from unittest.mock import patch
from uuid import UUID, uuid4

if (os.getenv("FINORA_DISPOSABLE_REPORT_E2E")!="1" or len(sys.argv) not in (3,4) or sys.flags.optimize
    or not re.fullmatch(r"report-owner-[a-f0-9]{10}@example[.]test",sys.argv[2])
    or os.getenv("DJANGO_SETTINGS_MODULE") not in {"config.settings.development","config.settings.ci"}
    or os.getenv("POSTGRES_HOST") not in {"db","127.0.0.1","localhost"}):
    raise SystemExit("Disposable browser fixture only.")

import django
django.setup()
from django.utils import timezone
from apps.finance import reporting
from apps.identity.models import User
from apps.organizations.services import create_org, membership
from apps.reporting import services
from apps.reporting.report_token import issue

u=User.objects.get(email=sys.argv[2],is_active=True)
previous=membership(u,UUID(sys.argv[1]),owner=True).organization
assert previous.name=="Northstar reporting"
if len(sys.argv)==4:
    # Emulate a worker lost *after* committing its real reservation, before
    # it could render/acknowledge a file. Exit the isolated helper only.
    # No lease shortening, fence theft, clock advance or DB row patch.
    from apps.reporting import tasks
    j=services.owned_job(u,previous.pk,UUID(sys.argv[3]))
    assert j.status=="queued" and j.attempt==0 and j.actor_id==u.pk
    assert j.created_at>=timezone.now()-timedelta(minutes=5) and j.report_type=="cash-flow"
    reservation=tasks.claim(str(previous.pk),str(j.pk))
    assert reservation is not None and reservation[0].attempt==1
    os._exit(73)
instant=timezone.now()-timedelta(hours=25)
# Freeze ONLY this setup process while constructing a new empty synthetic
# workspace, reviewed view and durable job accepted there by the real services.
# No read is backdated against the mutable financial facts of another workspace.
with patch("django.utils.timezone.now",return_value=instant):
    o=create_org(u,{"name":"Synthetic reporting expiry fixture","timezone":"UTC",
                     "reporting_start":"2020-01-01","base_currency":"USD"},uuid4())
    query={"from":"2024-04-01","to_exclusive":"2024-05-01"}
    typ="cash-flow"
    r=reporting.project(u,o.pk,typ,query)
    assert r["evidence_count"]==0 and "NO_ACCOUNTS" in r["issues"]
    body={"type":typ,"format":"csv","acknowledge_incomplete":True,"query":query,
          "report_token":issue(u,o.pk,typ,query,r),"expected_fingerprint":r["fingerprint"],
          "expected_data_revision":r["scope"]["data_revision"]}
    j=services.enqueue(u,o.pk,body,str(uuid4()),uuid4())
assert services.effective(j)=="expired" and j.expires_at<timezone.now()
print(str(o.pk)+":"+str(j.pk))
