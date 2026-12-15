"""Durable PostgreSQL job/outbox; no financial lock is held across parsing, scans or provider I/O."""
from datetime import datetime, timedelta, timezone as dtz
import os
from uuid import uuid4

from django.contrib.auth import get_user_model
from django.db import transaction
from django.utils import timezone
from rest_framework.exceptions import APIException, NotFound, PermissionDenied

from apps.organizations.services import locked_org
from . import lifecycle as life, privacy
from .models import ACTIVE, AssistantJob as Job, AssistantThread as Thread, AssistantTurn as Turn, ExternalDay, GrantEpoch


class Fenced(Exception):
    """Opaque internal interruption, not a claim about third-party cancellation."""


def lease_seconds():
    if os.getenv("FINORA_ASSISTANT_ISOLATED_TEST")!="1":return 60
    try:return max(3,min(120,int(os.getenv("FINORA_ASSISTANT_LEASE_SECONDS","60"))))
    except ValueError:return 60


def route(org_id,job_id):
    org=locked_org(org_id)
    j=Job.objects.select_related("actor","thread","turn").filter(organization=org,pk=job_id).first()
    if not j:return None
    return org,j,j.turn,j.thread


def _valid(org,j,v,t):
    now=timezone.now()
    if v.purged_at or t.expires_at<=now or v.expires_at<=now:return "expired","SOURCE_EXPIRED"
    if t.state!="active":return "canceled","THREAD_DELETED"
    try:
        scope=life.auth(j.actor,org.pk,lock=True)
        if t.membership_id!=scope[2].pk or t.generation!=scope[3]:return "canceled","ACCESS_REVOKED"
        life.guard_mode(v.mode)
    except (PermissionDenied,NotFound):return "canceled","ACCESS_REVOKED"
    except life.Disabled:return "canceled","ASSISTANT_DISABLED"
    return None


@transaction.atomic
def claim(org_id,job_id):
    result=route(org_id,job_id)
    if not result:return None
    org,j,v,t=result
    if j.state not in ACTIVE or v.state not in ACTIVE:return None
    now=timezone.now()
    denied=_valid(org,j,v,t)
    if denied:
        life._end(v,j,*denied,now);life.audit(org,None,"job_fenced",v.pk);return None
    if j.not_before>now or (j.state=="processing" and j.lease_until>now):return None
    if j.external_reserved or j.attempts>=3:
        life._end(v,j,"failed","PROVIDER_RESULT_UNKNOWN" if j.external_reserved else "ATTEMPTS_EXHAUSTED",now)
        life.audit(org,None,"job_failed",v.pk);return None
    lease=uuid4()
    j.state="processing";j.lease=lease;j.lease_until=min(v.expires_at,now+timedelta(seconds=lease_seconds()))
    j.attempts+=1;j.save(update_fields=["state","lease","lease_until","attempts"])
    if v.state!="processing":
        v.state="processing";v.version+=1;v.save(update_fields=["state","version"])
    life.audit(org,None,"job_claimed",v.pk)
    return lease


def fence(org_id,job_id,lease):
    """Caller owns short atomic block. NULL return NEVER authorizes an operation."""
    result=route(org_id,job_id)
    if not result:return None
    org,j,v,t=result
    if j.state!="processing" or v.state!="processing" or j.lease!=lease or j.lease_until<=timezone.now():return None
    denied=_valid(org,j,v,t)
    if denied:
        life._end(v,j,*denied,timezone.now());life.audit(org,None,"job_fenced",v.pk);return None
    return org,j,v,t


@transaction.atomic
def input_boundary(org_id,job_id,lease):
    result=fence(org_id,job_id,lease)
    if not result:return None
    org,j,v,t=result
    req=privacy.unseal(v.request_box,life._ctx(v,"request"))
    if req["scope"].get("snapshot_id"):
        life._request_deadline((org,j.actor,None,None),req)
    return j.actor, v.mode, req


@transaction.atomic
def reserve_external(org_id,job_id,lease,*,tokens,microusd,token_cap,cost_cap):
    # Global commit before I/O, including ambiguous outcomes. Independent of
    # billing and tenant financial ledgers. No budget credited on timeout.
    args=(tokens,microusd,token_cap,cost_cap)
    if any(type(x) is not int or not 0<x<2**62 for x in args) or tokens>70000:return False
    result=fence(org_id,job_id,lease)
    if not result:return False
    org,j,v,t=result
    if v.mode!="external" or j.external_reserved or not life._external_at_org(org.pk):return False
    from .intents import parse_prompt
    req=privacy.unseal(v.request_box,life._ctx(v,"request"))
    if not req["provider_disclosure"] or not parse_prompt(req["question"],guided_intent=req["guided_intent"]).guided:return False
    if req["scope"].get("snapshot_id"):life._request_deadline((org,j.actor,None,None),req)
    # Enforce the runtime's limits, even if an adapter passes less restrictive caps.
    try:
        cap=min(token_cap,int(os.environ["FINORA_ASSISTANT_GLOBAL_TOKEN_CAP"]))
        cost=min(cost_cap,int(os.environ["FINORA_ASSISTANT_GLOBAL_COST_CAP_MICROUSD"]))
    except (KeyError,ValueError):return False
    day=timezone.now().astimezone(dtz.utc).date()
    ExternalDay.objects.get_or_create(day=day)
    quota=ExternalDay.objects.select_for_update().get(day=day)
    if quota.tokens+tokens>cap or quota.microusd+microusd>cost:return False
    quota.tokens+=tokens;quota.microusd+=microusd;quota.save(update_fields=["tokens","microusd"])
    j.external_reserved=True;j.reserved_tokens=tokens;j.reserved_microusd=microusd
    j.save(update_fields=["external_reserved","reserved_tokens","reserved_microusd"])
    life.audit(org,None,"external_reserved",v.pk)
    return True


def make_packet(rendered,catalog):
    from copy import deepcopy
    public=deepcopy(rendered)
    facts={};refs={}
    for f in catalog.get("facts",[]):
        if len(refs)>=50 or not isinstance(f.get("reference"),dict) or f["key"] in refs:raise ValueError
        k=f["key"];refs[k]=f["reference"];facts[k]={n:v for n,v in f.items() if n!="reference"}|{"handle":k}
    # Models only select templates and aliases. Never expose private source refs.
    public["facts"]=list(facts.values())
    public["scope"]=catalog.get("scope",{})
    public["status"]=catalog.get("status")
    public["reason_codes"]=catalog.get("reason_codes",[])
    public["limitations"]=catalog.get("limitations",[])
    source=catalog.get("source",{})
    current=not source.get("snapshot_id")
    return {"public":public,"references":refs,"current_revision":source.get("revision") if current else None,
            "acl_revision":source.get("authorization_revision"),
            "operational_source":[source["report_type"],source["report_fingerprint"]] if current and
                 source.get("report_type") in ("banking_status","rule_suggestion") else None,
            "org_updated_at":source.get("org_updated_at") if current else None}


@transaction.atomic
def publish(org_id,job_id,lease,packet,deadline=None):
    result=fence(org_id,job_id,lease)
    if not result:return False
    org,j,v,t=result;now=timezone.now()
    if deadline is not None:
        if isinstance(deadline,str):deadline=datetime.fromisoformat(deadline)
        if not isinstance(deadline,datetime) or timezone.is_naive(deadline):raise ValueError
        if deadline<=now:
            life._end(v,j,"expired","SOURCE_EXPIRED",now);return False
        v.expires_at=min(v.expires_at,deadline)
    req=privacy.unseal(v.request_box,life._ctx(v,"request"))
    if req["scope"].get("snapshot_id"):life._request_deadline((org,j.actor,None,None),req)
    if not life.current_matches(org,packet):
        life._end(v,j,"failed","REPORT_EVIDENCE_CHANGED",now);return False
    if v.mode=="external" and not life._external_at_org(org.pk):
        life._end(v,j,"canceled","ASSISTANT_DISABLED",now);return False
    v.answer_box=privacy.seal(packet,life._ctx(v,"answer"))
    v.answer_digest=privacy.blind(packet,life._ctx(v,"answer_digest"))
    v.state="ready";v.version+=1;v.finished_at=now
    v.save(update_fields=["answer_box","answer_digest","state","version","finished_at","expires_at"])
    usage=packet["public"].get("usage") or {}
    for field in ("input_tokens","output_tokens"):
        amount=usage.get(field)
        setattr(j,field,amount if type(amount) is int and 0<=amount<=2**31 else None)
    j.state="ready";j.lease=None;j.lease_until=None
    j.save(update_fields=["state","lease","lease_until","input_tokens","output_tokens"])
    life.audit(org,None,"turn_ready",v.pk)
    return True


@transaction.atomic
def fail(org_id,job_id,lease,code,*,transient=False):
    result=fence(org_id,job_id,lease)
    if not result:return
    org,j,v,t=result;now=timezone.now()
    if transient and not j.external_reserved and j.attempts<3 and v.expires_at>now+timedelta(seconds=8):
        j.state="queued";j.lease=None;j.lease_until=None;j.not_before=now+timedelta(seconds=2**j.attempts)
        j.save(update_fields=["state","lease","lease_until","not_before"])
        v.state="queued";v.version+=1;v.save(update_fields=["state","version"])
    else:
        state="expired" if code=="SOURCE_EXPIRED" else "failed"
        life._end(v,j,state,"PROVIDER_RESULT_UNKNOWN" if j.external_reserved and transient else code,now)
    life.audit(org,None,"job_interrupted",v.pk)


def run(org_id,job_id):
    from .evidence import build_catalog
    from .engine import render
    from .intents import parse_prompt
    lease=claim(org_id,job_id)
    if not lease:return
    try:
        b=input_boundary(org_id,job_id,lease)
        if not b:return
        actor,mode,req=b
        p=parse_prompt(req["question"],guided_intent=req["guided_intent"])
        catalog=build_catalog(actor,org_id,p.intent,req["scope"]) if p.outcome=="answer" else {}
        if not input_boundary(org_id,job_id,lease):return
        adapter=None
        if mode=="external" and p.outcome=="answer":
            from .provider import OpenAIAdapter
            adapter=OpenAIAdapter(org_id=str(org_id),disclosed=req["provider_disclosure"] and p.guided,
                preflight=lambda **kwargs:reserve_external(org_id,job_id,lease,**kwargs))
        elif mode=="synthetic" and p.outcome=="answer":
            from .provider import SyntheticAdapter
            adapter=SyntheticAdapter()
        rendered=render(p,catalog,mode=mode,provider=adapter)
        packet=make_packet(rendered,catalog)
        publish(org_id,job_id,lease,packet,catalog.get("expires_at"))
    except APIException as e:
        # Only status classes are logged/stored, never raw exceptions carrying text or credentials.
        code={400:"SCOPE_INVALID",403:"ACCESS_REVOKED",404:"SOURCE_UNAVAILABLE",409:"REPORT_EVIDENCE_CHANGED",
              410:"SOURCE_EXPIRED",412:"REPORT_EVIDENCE_CHANGED",429:"QUOTA_EXCEEDED",503:"SERVICE_UNAVAILABLE"}.get(e.status_code,"SERVICE_UNAVAILABLE")
        fail(org_id,job_id,lease,code,transient=e.status_code==503)
    except Exception:
        fail(org_id,job_id,lease,"SERVICE_UNAVAILABLE",transient=True)
