"""Durable, bounded bank outbox dispatch. Never put credentials, cursors or raw events on Redis."""
from datetime import timedelta
import uuid

from celery import shared_task
from django.db import transaction
from django.db.models import Q
from django.utils import timezone
from rest_framework.exceptions import APIException

from apps.organizations.services import locked_org
from . import sync
from .common import adapter, ctx, audit
from .models import (CleanupCredential, ConsentAttempt, IntegrationConnection, SyncJob, WebhookReceipt, ACTIVE_JOBS)
from .providers import ProviderError
from .providers.vault import unseal


def dispatch(org_id,job_id):
    try: execute.apply_async(args=[str(org_id),str(job_id)],retry=False,ignore_result=True)
    except Exception: pass  # The durable row remains; Beat recovers it.


def dispatch_cleanup(pk):
    try: revoke.apply_async(args=[str(pk)],retry=False,ignore_result=True)
    except Exception: pass


@shared_task(ignore_result=True)
def execute(org_id,job_id):
    sync.run(org_id,job_id)


@shared_task(ignore_result=True)
def revoke(pk):
    locator=CleanupCredential.objects.filter(pk=pk).values("organization_id").first()
    if not locator: return
    with transaction.atomic():
        org=locked_org(locator["organization_id"])
        row=CleanupCredential.objects.select_for_update().get(pk=pk,organization=org)
        now=timezone.now()
        if row.state not in ("escrow","queued","running") or row.next_try_at>now:return
        if row.deadline<=now or row.attempts>=5:
            _finish_cleanup(org,row,False);return
        lease=uuid.uuid4();row.lease_id=lease;row.state="running";row.attempts+=1
        row.next_try_at=now+timedelta(seconds=70);row.save()
    try:
        provider=adapter(row.provider_mode)
        if row.credential_context=="detached":
            context=ctx(row.organization_id,row.provider_mode,row.target_id,"credential",generation=row.generation-1)
        else:
            context=ctx(row.organization_id,row.provider_mode,row.pk,"revoke-only")
        provider.revoke(unseal(row.envelope,context))
        success=True
    except Exception:
        success=False
    with transaction.atomic():
        org=locked_org(row.organization_id)
        row=CleanupCredential.objects.select_for_update().get(pk=pk,organization=org)
        if row.state!="running" or row.lease_id!=lease:return
        if success or row.deadline<=timezone.now() or row.attempts>=5:
            _finish_cleanup(org,row,success)
        else:
            row.state="queued";row.lease_id=None
            row.next_try_at=timezone.now()+timedelta(seconds=min(3600,30*2**row.attempts));row.save()


def _finish_cleanup(org,row,success):
    row.envelope=None;row.lease_id=None;row.state="confirmed" if success else "unconfirmed";row.save()
    if row.disconnect:
        c=IntegrationConnection.objects.filter(organization=org,pk=row.target_id,generation=row.generation,state="revoked").first()
        if c:
            c.remote_revocation=row.state;c.revision+=1;c.save(update_fields=["remote_revocation","revision"])
    audit(org,None,"remote_revoke_"+row.state,row.target_id)


@transaction.atomic
def process_hint(pk):
    loc=WebhookReceipt.objects.filter(pk=pk).values("organization_id").first()
    if not loc:return
    org=locked_org(loc["organization_id"])
    hint=WebhookReceipt.objects.select_related("connection__authorized_by").filter(pk=pk,organization=org,processed_at__isnull=True).first()
    if not hint:return
    c=hint.connection
    if c.generation!=hint.generation or c.state not in ("active","degraded"):
        hint.processed_at=timezone.now();hint.save(update_fields=["processed_at"]);return
    if SyncJob.objects.filter(connection=c,state__in=ACTIVE_JOBS).exists():return
    try:
        sync.enqueue(org,c,c.authorized_by,origin="webhook",request_key=hint.pk,intent={"hint":str(hint.pk)})
    except APIException as exc:
        if exc.status_code==429:return
    else:
        # All verified hints already received for this generation are covered by the queued fetch.
        WebhookReceipt.objects.filter(connection=c,generation=c.generation,processed_at__isnull=True).update(processed_at=timezone.now())
        return
    hint.processed_at=timezone.now();hint.save(update_fields=["processed_at"])


@shared_task(ignore_result=True)
def recover(limit=50):
    n=max(1,min(int(limit),100));now=timezone.now()
    due=SyncJob.objects.filter(Q(state__in=("queued","retry_wait"),next_try_at__lte=now)|Q(state="running",lease_until__lte=now))
    for org,pk in due.order_by("next_try_at","pk").values_list("organization_id","pk")[:n]:dispatch(org,pk)
    for pk in CleanupCredential.objects.filter(state__in=("queued","escrow","running"),next_try_at__lte=now).order_by("next_try_at","pk").values_list("pk",flat=True)[:n]:
        dispatch_cleanup(pk)
    for pk in WebhookReceipt.objects.filter(processed_at__isnull=True).order_by("created_at","pk").values_list("pk",flat=True)[:n]:
        process_hint(pk)
    # Expire Link grants without keeping bearer material. An in-flight exchange with lost response
    # remains visibly ambiguous; never run a second provider exchange on its behalf.
    for old_phase,new_phase in (("pending","expired"),("starting","expired"),("verifying","expired"),("exchanging","ambiguous")):
        ids=list(ConsentAttempt.objects.filter(phase=old_phase,expires_at__lte=now).order_by("expires_at").values_list("pk",flat=True)[:n])
        ConsentAttempt.objects.filter(pk__in=ids,phase=old_phase).update(phase=new_phase,link_envelope=None)
    ids=list(WebhookReceipt.objects.filter(created_at__lt=now-timedelta(hours=24),processed_at__isnull=False).values_list("pk",flat=True)[:n])
    WebhookReceipt.objects.filter(pk__in=ids).delete()
    from .scheduling import poll_due
    poll_due()



@shared_task(ignore_result=True)
def purge_local(limit=50):
    """Terminal erasure only. Runs even when banking is disabled: no provider, broker dispatch or vault read."""
    from .models import SyncPage
    n=max(1,min(int(limit),100));now=timezone.now();cutoff=now-timedelta(hours=24)
    # One org at a time and re-read under lock: no stale expiry may erase a newly authorized grant.
    rows=list(CleanupCredential.objects.filter(state__in=("queued","running","escrow"),deadline__lte=now)
              .order_by("deadline","pk").values_list("organization_id","pk")[:n])
    for org_id,pk in rows:
        with transaction.atomic():
            org=locked_org(org_id)
            row=CleanupCredential.objects.select_for_update().filter(pk=pk,organization=org,state__in=("queued","running","escrow"),deadline__lte=now).first()
            if row:_finish_cleanup(org,row,False)
    # Erasing any expired partial stage fences its job; no partial inbox/cursor publication.
    old=list(SyncPage.objects.filter(envelope__isnull=False,created_at__lte=cutoff)
             .order_by("created_at","pk").values_list("organization_id","pk","round__job_id")[:n])
    for org_id,page_id,job_id in old:
        with transaction.atomic():
            org=locked_org(org_id)
            if not SyncPage.objects.filter(organization=org,pk=page_id,envelope__isnull=False,created_at__lte=cutoff).exists():
                continue
            job=SyncJob.objects.get(organization=org,pk=job_id)
            if job.state in ACTIVE_JOBS:
                sync._end(job,"blocked","STAGED_EVIDENCE_EXPIRED")
            SyncPage.objects.filter(organization=org,pk=page_id).update(envelope=None)
    for old_phase,new_phase in (("pending","expired"),("starting","expired"),("verifying","expired"),("exchanging","ambiguous")):
        ids=list(ConsentAttempt.objects.filter(phase=old_phase,expires_at__lte=now).order_by("expires_at","pk").values_list("pk",flat=True)[:n])
        ConsentAttempt.objects.filter(pk__in=ids,phase=old_phase,expires_at__lte=now).update(
            phase=new_phase,link_envelope=None,verify_lease=None,next_verify_at=None)
