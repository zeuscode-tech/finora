from django.core.management.base import BaseCommand
from django.utils import timezone
from apps.accounts.models import WriteReceipt


class Command(BaseCommand):
    help = "Delete expired idempotency receipts only; never touches accounts, evidence or audit."

    def handle(self, **options):
        # Small batches avoid holding a large delete transaction in a busy workspace.
        cutoff = timezone.now()
        total = 0
        while True:
            ids = list(
                WriteReceipt.objects.filter(expires_at__lte=cutoff)
                .order_by("expires_at", "pk")
                .values_list("pk", flat=True)[:500]
            )
            if not ids:
                break
            deleted, _ = WriteReceipt.objects.filter(
                pk__in=ids, expires_at__lte=cutoff
            ).delete()
            total += deleted
        self.stdout.write(f"Removed {total} expired response receipts")
