"""Operator-only global reference import. No caller-supplied URL or financial records."""

from datetime import date
from django.core.management.base import BaseCommand, CommandError
from apps.fx.provider import fetch_ecb, SourceError
from apps.fx.services import ingest
from apps.fx.availability import note


class Command(BaseCommand):
    help = "Load one exact public ECB observation (target units per EUR). Never writes tenant valuations."

    def add_arguments(self, p):
        p.add_argument("day", type=date.fromisoformat)
        p.add_argument("source")
        p.add_argument("target")

    def handle(self, *args, **opts):
        try:
            # The outbound request finishes before opening any transaction.
            q = fetch_ecb(opts["source"], opts["target"], opts["day"])
            row, new = ingest(q)
            note(q.source, q.target, q.requested, None)
        except SourceError as e:
            note(opts["source"], opts["target"], opts["day"], e.code)
            raise CommandError(str(e))
        except ValueError as e:
            raise CommandError(str(e))
        self.stdout.write(
            f"ECB {q.source}/{q.target} {q.effective} {q.rate}: {'inserted' if new else 'unchanged'} public revision {row.pk}"
        )
