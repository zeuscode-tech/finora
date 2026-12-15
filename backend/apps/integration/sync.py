"""Leased durable item-level sync. Only the final coherent seal publishes inbox facts.
All provider calls execute outside transactions. Celery payloads contain only scoped IDs.
"""
from datetime import timedelta
import json
import random
import uuid

from django.db import connection as database, transaction
from django.db.models import Q
from django.utils import timezone
from django.utils.dateparse import parse_datetime
from rest_framework.exceptions import APIException, NotFound, PermissionDenied, Throttled

from apps.organizations.services import locked_org
from . import lifecycle
from .common import adapter, canonical, ctx, current_role, digest, uid, audit, revise, Conflict, Stale, Unavailable
from .models import IntegrationConnection, ExternalAccount, SyncJob, SyncRound, SyncPage, ACTIVE_JOBS
from .providers import ProviderError
from .providers.vault import lookup,seal,unseal


LEASE_SECONDS=55
MAX_ATTEMPTS=5
MAX_PAGES=50
MAX_EVENTS=5000
MAX_PAGE_BYTES=1024*1024
MAX_ROUND_BYTES=12*1024*1024
MAX_ROUND_SECONDS=900


def _eligible(org,c,actor,origin,*,job=None):
    role=current_role(actor,org)
    current_role(c.authorized_by,org,owner=True)
    if c.state not in ("active","degraded") or (c.consent_expires_at and c.consent_expires_at<=timezone.now()):
        raise Stale("Current bank consent required.")
    if (origin in ("schedule","webhook") and role!="owner") or (origin=="webhook" and actor.pk!=c.authorized_by_id):
        raise PermissionDenied("Connection authorizer is no longer current.")
    if origin=="manual" and role!="owner" and not (role=="editor" and c.delegated_sync and
            ExternalAccount.objects.filter(organization=org,connection=c,active=True,financial_account__state="active").exists()):
        raise PermissionDenied("Sync requires owner or delegated editor on a mapped connection.")
    if job:
        if (c.generation,c.scope_revision,org.authorization_revision)!=(job.generation,job.scope_revision,job.actor_revision):
            raise Stale("Banking scope changed after enqueue.")
        if origin=="schedule":
            from .scheduling import validate_scheduled_job
            validate_scheduled_job(org,c,job)
    if c.provider_mode!=lifecycle.mode(): raise Unavailable()
    from apps.billing.quota import require_growth
    require_growth(org, "bank.sync")


def enqueue(org,connection,actor,*,request_key,origin="manual",intent=None):
    """Requires organization lock. Callers must derive the connection from scoped lookup."""
    if not transaction.get_connection().in_atomic_block or org.pk!=connection.organization_id:
        raise ValueError("A scoped banking transaction is required.")
    c=connection
    if origin not in ("schedule","manual","webhook"):raise ValueError("Unknown sync origin.")
    _eligible(org,c,actor,origin)
    k=uid(request_key); safe_intent=intent or {}
    h=digest({"connection":str(c.pk),"origin":origin,"intent":safe_intent})
    old=SyncJob.objects.filter(organization=org,actor=actor,request_key=k).first()
    if old:
        if old.intent_digest!=h:raise Conflict("Sync key is already bound to another intent.")
        if (c.generation,c.scope_revision,org.authorization_revision)!=(old.generation,old.scope_revision,old.actor_revision):
            raise Stale("Prior sync belongs to a different scope.")
        return old
    if SyncJob.objects.filter(connection=c,state__in=ACTIVE_JOBS).exists():
        raise Conflict("A sync for this connection is already pending.")
    if SyncJob.objects.filter(organization=org,state__in=ACTIVE_JOBS).count()>=8:
        raise Throttled(30)
    if SyncJob.objects.filter(organization=org,created_at__gte=timezone.now()-timedelta(minutes=1)).count()>=30:
        raise Throttled(60)
    obj=SyncJob.objects.create(organization=org,connection=c,actor=actor,generation=c.generation,scope_revision=c.scope_revision,
        actor_revision=org.authorization_revision,request_key=k,origin=origin,intent=safe_intent,intent_digest=h)
    if origin=="schedule":
        from .scheduling import validate_scheduled_job
        validate_scheduled_job(org,c,obj)
    audit(org,actor if origin=="manual" else None,"sync_queued",obj.pk,after={"origin":origin,"authorizer":str(actor.pk)})
    from .tasks import dispatch
    transaction.on_commit(lambda: dispatch(org.pk,obj.pk))
    return obj


def _abandon(j):
    ids=list(SyncRound.objects.filter(job=j,state="staging").values_list("pk",flat=True))
    SyncPage.objects.filter(round_id__in=ids,envelope__isnull=False).update(envelope=None)
    SyncRound.objects.filter(pk__in=ids).update(state="abandoned")


def _end(j,state,code):
    j.state=state;j.error_code=code;j.lease_id=None;j.lease_until=None;j.completed_at=timezone.now()
    j.save()
    if state!="success":_abandon(j)


def abandon_jobs(c,code):
    for j in SyncJob.objects.filter(connection=c,state__in=ACTIVE_JOBS):_end(j,"stale",code)


def _job(org_id,job_id):
    org=locked_org(org_id)
    j=SyncJob.objects.filter(organization=org,pk=job_id).select_related("connection","actor","connection__authorized_by").first()
    if not j:raise NotFound("Sync not found.")
    return org,j,j.connection


@transaction.atomic
def claim(org_id,job_id):
    org,j,c=_job(org_id,job_id);now=timezone.now()
    if j.state not in ACTIVE_JOBS or j.next_try_at>now or (j.state=="running" and j.lease_until>now):
        return None
    if j.attempts>=MAX_ATTEMPTS:
        _end(j,"failed","ATTEMPTS_EXHAUSTED");return None
    try:_eligible(org,c,j.actor,j.origin,job=j)
    except APIException:
        _end(j,"stale","AUTHORITY_CHANGED");return None
    # Serialize slot admission, not requests or financial processing. Never take another org lock here.
    with database.cursor() as cur:
        cur.execute("SELECT pg_advisory_xact_lock(%s)",[7200407])
    if SyncJob.objects.filter(state="running",lease_until__gt=now).count()>=8:
        return None
    _abandon(j)
    j.lease_id=uuid.uuid4();j.lease_until=now+timedelta(seconds=LEASE_SECONDS);j.attempts+=1
    j.state="running";j.error_code="";j.staged=0;j.fetched=0;j.save()
    SyncRound.objects.create(organization=org,job=j,connection=c,generation=c.generation,attempt=j.attempts,start_cursor_digest=c.cursor_digest)
    c.last_attempt_at=now;c.save(update_fields=["last_attempt_at"])
    return j.lease_id


def _fenced(org_id,job_id,fence):
    org,j,c=_job(org_id,job_id)
    if j.state!="running" or j.lease_id!=fence or j.lease_until<=timezone.now():
        raise Stale("Bank worker lost lease.")
    _eligible(org,c,j.actor,j.origin,job=j)
    r=SyncRound.objects.get(job=j,attempt=j.attempts,state="staging")
    if r.start_cursor_digest!=c.cursor_digest: raise Stale("Committed cursor changed.")
    if r.created_at+timedelta(seconds=MAX_ROUND_SECONDS)<timezone.now():raise Conflict("Round time limit.")
    return org,j,c,r


def _cursor_ctx(c):
    return ctx(c.organization_id,c.provider_mode,c.id,"cursor",generation=c.generation)


@transaction.atomic
def _before(org_id,job_id,fence):
    _,j,c,_=_fenced(org_id,job_id,fence)
    # Heartbeat acquired just before each bounded external operation.
    j.lease_until=timezone.now()+timedelta(seconds=LEASE_SECONDS);j.save(update_fields=["lease_until"])
    return (c.provider_mode,lifecycle.access(c),
            unseal(c.cursor_envelope,_cursor_ctx(c)) if c.cursor_envelope is not None else None)


def _page_context(c,r,page_id):
    return ctx(c.organization_id,c.provider_mode,page_id,"staged-page",round=r.pk,generation=c.generation)


def _cursor_hash(c,cursor):
    return lookup(cursor,ctx(c.organization_id,c.provider_mode,c.pk,"cursor-digest",generation=c.generation))


@transaction.atomic
def _stage(org_id,job_id,fence,page):
    _,j,c,r=_fenced(org_id,job_id,fence)
    content=canonical(list(page.events)); size=len(content.encode())
    n=len(page.events); limit=MAX_EVENTS
    if (n>500 or size>MAX_PAGE_BYTES or r.page_count>=MAX_PAGES or r.event_count+n>limit or r.byte_count+size>MAX_ROUND_BYTES
          or (page.has_more and (r.page_count+1>=MAX_PAGES or r.event_count+n>=limit))):
        raise Conflict("Provider round limit exceeded; no partial result was committed.")
    ch=_cursor_hash(c,page.next_cursor)
    if page.has_more and (ch==r.start_cursor_digest or SyncPage.objects.filter(round=r,cursor_digest=ch).exists()):
        raise Conflict("Provider cursor did not make progress.")
    p=SyncPage(organization_id=c.organization_id,connection=c,round=r,number=r.page_count+1,count=n,
        byte_count=size,cursor_digest=ch,digest=digest(list(page.events)),has_more=page.has_more)
    p.envelope=seal(content,_page_context(c,r,p.pk));p.save(force_insert=True)
    r.page_count+=1;r.event_count+=n;r.byte_count+=size;r.save()
    j.staged=r.event_count;j.fetched=r.event_count;j.lease_until=timezone.now()+timedelta(seconds=LEASE_SECONDS);j.save()


@transaction.atomic
def _seal(org_id,job_id,fence,accounts,last):
    org,j,c,r=_fenced(org_id,job_id,fence)
    if last.has_more or not r.page_count:raise Conflict("Cannot seal an incomplete round.")
    lifecycle.accounts_from_provider(c,accounts)
    ext={lifecycle.external_identity(a):a for a in ExternalAccount.objects.filter(organization=org,connection=c).select_related("connection").order_by("id")}
    from .event_seal import seal_page_facts
    added=seen=0
    for p in SyncPage.objects.filter(organization=org,round=r).order_by("number").iterator(chunk_size=10):
        if p.number!=seen+1 or p.has_more!=(p.number<r.page_count):raise Conflict("Noncontiguous bank round.")
        values=json.loads(unseal(p.envelope,_page_context(c,r,p.pk)))
        if p.digest!=digest(values) or len(values)!=p.count:raise Conflict("Staged page verification failed.")
        added+=seal_page_facts(org,c,r.pk,ext,values) or 0
        seen+=1
    if seen!=r.page_count or _cursor_hash(c,last.next_cursor)!=p.cursor_digest:raise Conflict("Missing final page evidence.")
    # Atomic sealing can itself take time. No new facts escape if the lease or policy expired while sealing.
    _fenced(org_id,job_id,fence)
    was=c.state
    c.cursor_envelope=seal(last.next_cursor,_cursor_ctx(c)); c.cursor_digest=p.cursor_digest
    c.last_success_at=timezone.now(); c.state="active";c.last_error=""
    c.provider_updated_at=parse_datetime(last.provider_updated_at) if last.provider_updated_at else None
    c.save()
    r.state="sealed";r.final_cursor_digest=c.cursor_digest;r.updated_status=last.update_status;r.sealed_at=c.last_success_at;r.save()
    SyncPage.objects.filter(round=r).update(envelope=None)
    j.new_facts=added;_end(j,"success","")
    if added or was!="active":revise(org)
    audit(org,None,"sync_sealed",j.pk,after={"round":str(r.pk),"events":r.event_count,"new":added,"coverage":"unknown"})


@transaction.atomic
def fail(org_id,job_id,fence,kind,code,retry_after=None):
    org,j,c=_job(org_id,job_id)
    if j.state!="running" or j.lease_id!=fence:return
    try:_eligible(org,c,j.actor,j.origin,job=j)
    except APIException:
        _end(j,"stale","AUTHORITY_CHANGED");return
    code=code if isinstance(code,str) and len(code)<=64 and code.replace("_","").isalnum() else "PROVIDER_RESPONSE_FAILED"
    if kind in ("transient","mutation") and j.attempts<MAX_ATTEMPTS:
        _abandon(j);j.lease_id=None;j.lease_until=None;j.state="retry_wait";j.error_code=code
        backoff=min(300,max(2**j.attempts,int(retry_after or 0)))+random.SystemRandom().randint(0,3)
        j.next_try_at=timezone.now()+timedelta(seconds=backoff);j.save()
    else:
        _end(j,"stale" if kind=="stale" else ("blocked" if kind in ("unsupported","invalid","ambiguous","mutation") else "failed"),code)
    if kind=="revoked":
        c.state="reconnect_required";c.revision+=1
    elif kind!="stale" and c.state=="active":
        c.state="degraded";c.revision+=1
    c.last_error=code;c.save()
    revise(org)
    audit(org,None,"sync_interrupted",j.pk,after={"state":j.state,"code":code})


def run(org_id,job_id):
    fence=claim(org_id,job_id)
    if fence is None:return
    try:
        name,token,cursor=_before(org_id,job_id,fence)
        p=adapter(name)
        accounts=p.list_accounts(token)
        while True:
            name,token,_=_before(org_id,job_id,fence)
            page=p.fetch_changes(token,cursor,count=100)
            if not page.next_cursor:
                # Plaid may return an empty initial cursor while transaction history is being prepared.
                # Absence of a checkpoint is not an empty complete period or a successful sync.
                if not page.events and not page.has_more and page.update_status in ("NOT_READY","TRANSACTIONS_UPDATE_STATUS_UNKNOWN"):
                    raise ProviderError("transient","provider_history_not_ready")
                raise ProviderError("invalid","provider_cursor_missing")
            _stage(org_id,job_id,fence,page)
            if not page.has_more:
                _seal(org_id,job_id,fence,accounts,page);return
            cursor=page.next_cursor
    except ProviderError as exc:fail(org_id,job_id,fence,exc.kind,exc.code,exc.retry_after)
    except Stale:fail(org_id,job_id,fence,"stale","STALE_AUTHORITY")
    except (PermissionDenied,NotFound):fail(org_id,job_id,fence,"stale","AUTHORITY_CHANGED")
    except (Conflict,ValueError):fail(org_id,job_id,fence,"invalid","ROUND_BLOCKED")
    except Unavailable:fail(org_id,job_id,fence,"unavailable","INTEGRATION_UNAVAILABLE")
    # Unexpected fault must be observable, but never leak provider payloads/tokens via Celery tracebacks.
    except Exception:
        fail(org_id,job_id,fence,"transient","BANK_WORKER_FAULT")
