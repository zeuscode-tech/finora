from django.core.management.base import BaseCommand
from apps.ingestion.retention import sweep
from apps.ingestion.tasks import recover


class Command(BaseCommand):
    help = "Inspect expired private artifacts (default dry run), purge, or redeliver queued jobs."

    def add_arguments(self, p):
        p.add_argument(
            "--cursor", help="Private S3 continuation token from previous orphan scan"
        )
        p.add_argument("--apply", action="store_true")
        p.add_argument("--orphans", action="store_true")
        p.add_argument("--recover", action="store_true")
        p.add_argument("--limit", type=int, default=100)

    def handle(self, *args, **opts):
        if opts["recover"]:
            recover(min(opts["limit"], 200))
        else:
            self.stdout.write(
                str(
                    sweep(
                        dry=not opts["apply"],
                        limit=opts["limit"],
                        orphans=opts["orphans"],
                        cursor=opts["cursor"],
                    )
                )
            )
