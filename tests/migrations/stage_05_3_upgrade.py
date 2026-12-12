"""Run directly after stage_05_2_upgrade.py on its marked disposable fixture DB only.
Build real 05.2 source/transaction/revisions with historical models, then exercise both directions.
"""

import os, sys
from pathlib import Path
from datetime import datetime, timezone
from decimal import Decimal
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "backend"))
import django

django.setup()
from django.db import connection, transaction
from django.db.migrations.executor import MigrationExecutor
from django.core.management import call_command

if (
    os.getenv("FINORA_DISPOSABLE_MIGRATION_TEST") != "1"
    or connection.settings_dict["NAME"] != "finora_test"
):
    raise SystemExit("Requires an explicitly marked disposable finora_test database.")
from apps.identity.models import User

if (
    not User.objects.filter(email="upgrade-fixture@example.test").exists()
    or User.objects.count() != 1
):
    raise SystemExit(
        "Expected only the synthetic 05.2 upgrade fixture, refusing to downgrade."
    )
baseline = ("finance", "0003_integrity")


def previous():
    call_command("migrate", *baseline, verbosity=0, interactive=False)
    return MigrationExecutor(connection).loader.project_state([baseline]).apps


h = previous()
a = h.get_model("accounts", "FinancialAccount").objects.get(name="Existing cash")
u = h.get_model("identity", "User").objects.get(email="upgrade-fixture@example.test")
o = a.organization
src = h.get_model("ingestion", "TransactionSource")
tx = h.get_model("ingestion", "Transaction")
alloc = h.get_model("finance", "TransactionClassification")
with transaction.atomic():
    source = src.objects.create(
        organization_id=o.id,
        author_id=u.id,
        account_id=a.id,
        currency_id="KWD",
        original_amount=Decimal("1.111"),
        event_id=uuid4(),
        fingerprint="1" * 64,
        payload_digest="2" * 64,
    )
    t = tx.objects.create(
        organization_id=o.id,
        source_id=source.id,
        currency_id="KWD",
        account_id=a.id,
        amount=Decimal("1.111"),
        effective_at=datetime(2024, 1, 1, 6, tzinfo=timezone.utc),
        description="Existing 05.2 fixture",
    )
    p = alloc.objects.create(
        organization_id=o.id,
        transaction_id=t.id,
        revision=1,
        component_no=1,
        amount=t.amount,
        kind="unclassified",
        author_id=u.id,
    )


def assert_values(reg):
    assert (
        reg.get_model("ingestion", "TransactionSource")
        .objects.get(pk=source.id)
        .event_id
        == source.event_id
    )
    assert reg.get_model("ingestion", "Transaction").objects.get(
        pk=t.id
    ).amount == Decimal("1.111")
    assert (
        reg.get_model("finance", "TransactionClassification")
        .objects.get(pk=p.id)
        .revision
        == 1
    )
    assert reg.get_model("accounts", "OpeningBalance").objects.get(
        account_id=a.id
    ).amount == Decimal("1.234")
    assert reg.get_model("accounts", "AccountBalanceSnapshot").objects.get(
        account_id=a.id
    ).amount == Decimal("9.876")


from django.apps import apps

call_command("migrate", verbosity=0, interactive=False)
assert_values(apps)
assert (
    apps.get_model("finance", "TransactionClassification").objects.get(pk=p.id).loan_id
    is None
)
assert_values(previous())
call_command("migrate", verbosity=0, interactive=False)
assert_values(apps)
print(
    "Stage 05.2 source identity, signed movement, immutable revision and prior stocks survived forward, reverse and re-upgrade. No historical data reset."
)
