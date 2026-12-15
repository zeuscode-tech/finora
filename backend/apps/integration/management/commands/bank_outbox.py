"""Bounded, redacted operator status. Read-only without explicit --dispatch."""
from django.core.management.base import BaseCommand, CommandError
from django.db.models import Count,Q
from django.utils import timezone

from apps.integration.common import adapter,mode,Unavailable
from apps.integration.models import CleanupCredential,ConsentAttempt,IntegrationConnection,SyncJob,SyncRound,WebhookReceipt


class Command(BaseCommand):
    help="Show safe bank outbox counts. --dispatch recovers only on an enabled isolated test installation."
    def add_arguments(self,parser):
        parser.add_argument("--dispatch",action="store_true")
        parser.add_argument("--limit",type=int,default=50)
    def handle(self,*args,**opts):
        import json
        n=opts["limit"]
        if not 1<=n<=100:raise CommandError("Use --limit between 1 and 100.")
        now=timezone.now()
        def groups(model,column):
            return {r[column]:r["total"] for r in model.objects.values(column).annotate(total=Count("pk"))}
        from apps.integration.event_models import ProviderEvent
        result={
            "mode":mode(),"dry_run":not opts["dispatch"],"connections":groups(IntegrationConnection,"state"),
            "jobs":groups(SyncJob,"state"),"rounds":groups(SyncRound,"state"),
            "cleanup":groups(CleanupCredential,"state"),
            "expired_leases":SyncJob.objects.filter(state="running",lease_until__lte=now).count(),
            "unhandled_hints":WebhookReceipt.objects.filter(processed_at__isnull=True).count(),
            "ambiguous_exchanges":ConsentAttempt.objects.filter(phase="ambiguous").count(),
            "rate_limited_jobs":SyncJob.objects.filter(error_code__icontains="rate").count(),
            "generation_or_permission_stale":SyncJob.objects.filter(state="stale").count(),
            "unresolved_source_versions":ProviderEvent.objects.exclude(issue="").count(),
            "last_success_at":IntegrationConnection.objects.filter(last_success_at__isnull=False).order_by("-last_success_at").values_list("last_success_at",flat=True).first(),
            "remote_revocation_unconfirmed":CleanupCredential.objects.filter(state="unconfirmed").count(),
        }
        if opts["dispatch"]:
            try:adapter(mode())
            except Unavailable:raise CommandError("An enabled isolated bank mode is required.") from None
            from apps.integration.tasks import recover
            recover(n)
        self.stdout.write(json.dumps(result,sort_keys=True,default=str))
