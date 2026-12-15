"""Celery transports only opaque scoped IDs; private storage cleanup is always on."""
from celery import shared_task
from django.db import transaction
from django.db.models import F, Q
from django.utils import timezone

from apps.organizations.services import locked_org
from . import jobs, lifecycle as life
from .models import ACTIVE, AssistantJob as Job, AssistantThread as Thread, AssistantTurn as Turn


def dispatch(org_id,job_id):
    try:
        process_assistant_job.apply_async(args=[str(org_id),str(job_id)],retry=False,ignore_result=True)
    except Exception:
        pass  # Durable pending row; bounded Beat recovery will redeliver.


@shared_task(ignore_result=True)
def process_assistant_job(org_id,job_id):
    jobs.run(org_id,job_id)


@shared_task(ignore_result=True)
def recover_assistant_jobs(limit=50):
    n=max(1,min(100,int(limit)))
    now=timezone.now()
    due=Job.objects.filter(Q(state="queued",not_before__lte=now)|Q(state="processing",lease_until__lte=now))
    for org_id,pk in due.order_by("not_before","pk").values_list("organization_id","pk")[:n]:dispatch(org_id,pk)


@shared_task(ignore_result=True)
def purge_assistant_content(limit=50):
    """Incremental SQL ciphertext erasure, including revoked generation; no provider/custody/broker reads."""
    n=max(1,min(100,int(limit))); now=timezone.now()
    hidden=Thread.objects.filter(state="active").filter(Q(expires_at__lte=now)|
        ~Q(generation=F("membership__grantepoch__generation")))
    for org_id,pk in hidden.order_by("expires_at","pk").values_list("organization_id","pk")[:n]:
        with transaction.atomic():
            org=locked_org(org_id)
            t=hidden.filter(organization=org,pk=pk).first()
            if not t:continue
            t.state="expired";t.hidden_at=timezone.now();t.title_box=None;t.version+=1
            t.save(update_fields=["state","hidden_at","title_box","version"])
            life.audit(org,None,"thread_expired",t.pk)
    due=Turn.objects.filter(purged_at__isnull=True).filter(Q(expires_at__lte=now)|~Q(thread__state="active"))
    for org_id,pk in due.order_by("expires_at","pk").values_list("organization_id","pk")[:n]:
        with transaction.atomic():
            org=locked_org(org_id)
            v=due.filter(organization=org,pk=pk).first()
            if not v:continue
            if v.state in ACTIVE:
                life._end(v,Job.objects.get(turn=v),"expired","RETENTION_ENDED",timezone.now())
            v.request_box=None;v.answer_box=None;v.purged_at=timezone.now();v.version+=1
            v.save(update_fields=["request_box","answer_box","purged_at","version"])
            life.audit(org,None,"content_purged",v.pk)
