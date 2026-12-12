from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from apps.fx.models import Currency
from apps.fx.reference import CURRENCIES


class Command(BaseCommand):
    help = "Insert missing ISO currencies; never overwrite existing precision or enabled state."

    @transaction.atomic
    def handle(self, **options):
        for code, (name, units) in CURRENCIES.items():
            obj, _ = Currency.objects.get_or_create(
                code=code, defaults={"name": name, "minor_units": units}
            )
            if obj.minor_units != units:
                raise CommandError(
                    f"{code}: stored exponent differs from ISO; reviewed migration required"
                )
        self.stdout.write(f"Verified {len(CURRENCIES)} currency exponents")
