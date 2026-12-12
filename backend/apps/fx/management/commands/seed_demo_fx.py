from datetime import date
from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from apps.finance.services import digest
from apps.fx.provider import Quote
from apps.fx.services import ingest


class Command(BaseCommand):
    help = "Insert explicitly synthetic global quotes ONLY in a dedicated opt-in test/demo database."

    def add_arguments(self, p):
        p.add_argument("day", type=date.fromisoformat)
        p.add_argument("source")
        p.add_argument("target")
        p.add_argument("rate")
        p.add_argument("--revision", default="demo-1")

    def handle(self, *args, **o):
        if not settings.FX_FIXTURE_MODE:
            raise CommandError("Synthetic fixture mode is disabled.")
        d = o["day"]
        v = o["rate"]
        src = o["source"]
        dst = o["target"]
        rev = o["revision"]
        _, new = ingest(
            Quote(
                src,
                dst,
                d,
                d,
                v,
                "DEMO",
                rev,
                digest(["synthetic", src, dst, str(d), v, rev]),
            )
        )
        self.stdout.write(
            "Synthetic observation inserted"
            if new
            else "Unchanged synthetic observation"
        )
