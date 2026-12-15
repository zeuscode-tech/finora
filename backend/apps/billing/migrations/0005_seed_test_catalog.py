"""Seed immutable illustrative plan versions without altering legacy plans."""
import hashlib
import json
from django.db import migrations


def seed(apps, schema_editor):
    Plan = apps.get_model('billing', 'Plan')
    from django.utils import timezone
    for code, price, seats, accounts, postings in (
        ('starter', 2900, 2, 3, 1000),
        ('team', 5900, 7, 10, 5000),
        ('scale', 11900, 20, 30, 20000),
    ):
        limits = {'seats': seats, 'accounts': accounts, 'original_postings': postings}
        digest = hashlib.sha256(json.dumps([code, 1, price, limits], sort_keys=True).encode()).hexdigest()
        if Plan.objects.filter(code=code, catalog_digest=digest).exists():
            continue
        version = 2 if Plan.objects.filter(code=code, version=1).exists() else 1
        if Plan.objects.filter(code=code, version=version).exists():
            raise RuntimeError('Catalog version collision requires operator review')
        Plan.objects.create(code=code, version=version, limits=limits, active=True,
                            currency='USD', monthly_price_cents=price,
                            interval='month', policy_version=1,
                            catalog_digest=digest, published_at=timezone.now())


def unseed(apps, schema_editor):
    Plan = apps.get_model("billing", "Plan")
    for code, price, seats, accounts, postings in (
        ("starter", 2900, 2, 3, 1000),
        ("team", 5900, 7, 10, 5000),
        ("scale", 11900, 20, 30, 20000),
    ):
        limits = {"seats": seats, "accounts": accounts, "original_postings": postings}
        digest = hashlib.sha256(json.dumps([code, 1, price, limits], sort_keys=True).encode()).hexdigest()
        query = Plan.objects.using(schema_editor.connection.alias)
        query.filter(code=code, catalog_digest=digest, monthly_price_cents=price).delete()


class Migration(migrations.Migration):
    dependencies = [('billing', '0004_usageevent_usagewindow_and_more')]
    operations = [migrations.RunPython(seed, unseed)]
