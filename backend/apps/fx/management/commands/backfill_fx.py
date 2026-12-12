from uuid import UUID, uuid4
from django.core.management.base import BaseCommand, CommandError
from django.contrib.auth import get_user_model
from apps.fx.services import backfill


class Command(BaseCommand):
    help = "One bounded, resumable batch of missing initial valuations. Use an authorized service member."

    def add_arguments(self, p):
        p.add_argument("organization", type=UUID)
        p.add_argument("actor", type=UUID)
        p.add_argument("--limit", type=int, default=50)
        p.add_argument("--after", type=UUID)

    def handle(self, *args, **o):
        user = get_user_model().objects.filter(pk=o["actor"], is_active=True).first()
        if not user:
            raise CommandError("Service member unavailable.")
        result = backfill(user, o["organization"], o["limit"], o["after"], str(uuid4()))
        self.stdout.write(str(result))
