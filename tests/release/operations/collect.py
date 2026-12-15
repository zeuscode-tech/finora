"""Operator-only health snapshot. Run within the trusted backend runtime, not over HTTP."""
import argparse
import json
import os
import time


def collect(max_pending, max_age):
    from django.core.cache import cache
    from django.db import connection
    from django.db.models import Count, Min, Max
    from django.utils import timezone
    from apps.assistant.models import AssistantJob
    from apps.billing.models import BillingDelivery
    from apps.ingestion.import_models import ImportJob
    from apps.ingestion.storage import master, client, BUCKET
    from apps.integration.models import SyncJob
    from apps.reporting.models import ReportExportJob

    def db():
        with connection.cursor() as cursor:
            cursor.execute("SELECT 1")
            return cursor.fetchone() == (1,)

    def storage():
        client().head_bucket(Bucket=BUCKET)
        return True

    def probe(f):
        t = time.monotonic()
        try:
            status = "ok" if f() else "unavailable"
        except Exception:
            # No exception strings, URLs, tenant values, parameters or credentials.
            status = "unavailable"
        return {"status": status, "elapsed_ms": round((time.monotonic() - t) * 1000, 2)}

    services = {"database": probe(db), "cache": probe(lambda: cache.get("ops-read-probe", True) is True),
                "object_store": probe(storage), "import_key": probe(lambda: master() is not None)}
    queues, alerts = {}, []
    keys = [
        ("import", ImportJob, "phase", ["queued", "running"], "attempt"),
        ("export", ReportExportJob, "status", ["queued", "processing"], "attempt"),
        ("bank", SyncJob, "state", ["queued", "running"], "attempts"),
        ("assistant", AssistantJob, "state", ["queued", "processing"], "attempts"),
        ("billing", BillingDelivery, "status", ["pending", "leased", "retry"], "attempts"),
    ]
    now = timezone.now()
    for label, model, field, states, attempts in keys:
        try:
            queryset = model.objects.filter(**{field + "__in": states})
            values = queryset.aggregate(depth=Count("pk"), oldest=Min("created_at"), max_attempt=Max(attempts))
            age = max(0, (now - values["oldest"]).total_seconds()) if values["oldest"] else 0
            stale = queryset.filter(lease_until__lte=now).count()
            queues[label] = {"depth": values["depth"], "oldest_seconds": int(age),
                             "max_attempt": values["max_attempt"] or 0, "expired_leases": stale}
            if values["depth"] >= max_pending or age >= max_age:
                alerts.append(label + "_backlog")
        except Exception:
            queues[label] = {"status": "unavailable"}
            alerts.append(label + "_probe_unavailable")
    alerts += [name + "_unavailable" for name, v in services.items() if v["status"] != "ok"]
    return {"services": services, "queues": queues, "alerts": alerts}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--max-pending", type=int, default=100)
    p.add_argument("--max-age-seconds", type=int, default=300)
    a = p.parse_args()
    if a.max_pending < 1 or a.max_age_seconds < 1:
        p.error("alert thresholds must be positive")
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings.production")
    import django
    django.setup()
    result = collect(a.max_pending, a.max_age_seconds)
    print(json.dumps(result, sort_keys=True))
    raise SystemExit(2 if result["alerts"] else 0)


if __name__ == "__main__":
    main()
