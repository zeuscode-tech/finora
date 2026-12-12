"""Disposable upgrade: never reset pre-existing facts. Explicitly refuse a populated downgrade."""

import os, sys, hashlib
from pathlib import Path
from datetime import timedelta
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "backend"))
import django

django.setup()
from django.core.management import call_command
from django.db import connection, DatabaseError
from django.utils import timezone
from apps.identity.models import User
from apps.accounts.models import (
    FinancialAccount,
    AccountBalanceSnapshot,
    OpeningBalance,
)
from apps.finance.models import Transfer, Refund, Loan, TransactionClassification
from apps.fx.models import ExchangeRateSnapshot
from apps.organizations.models import Organization
from apps.ingestion.models import TransactionSource, Transaction, ImportBatch

if (
    os.getenv("FINORA_DISPOSABLE_MIGRATION_TEST") != "1"
    or connection.settings_dict["NAME"] != "finora_test"
    or User.objects.count() != 1
    or not User.objects.filter(email="upgrade-fixture@example.test").exists()
):
    raise SystemExit(
        "Requires the previous disposable Stage 05.4 numerical fixture only."
    )
call_command("migrate", verbosity=0, interactive=False)
# Seed one genuine superseding Stage 05.4 rate before testing the new migration.
from apps.accounts import services as accounts
from apps.finance import services as posting
from apps.fx import services as fx

call_command("seed_currencies", verbosity=0)
u = User.objects.get()
o = Organization.objects.get()
a = accounts.create(
    u,
    o.id,
    dict(
        name="Historical EUR fixture",
        type="bank",
        currency="EUR",
        opening_balance="0",
        opening_on="2024-03-01",
    ),
    str(uuid4()),
    uuid4(),
)
tx = posting.create(
    u,
    o.id,
    dict(
        account_id=a["id"],
        currency="EUR",
        amount="20",
        effective_at="2024-04-01T00:00:00Z",
        description="Synthetic pre-import FX fixture",
    ),
    str(uuid4()),
    uuid4(),
)
fx.correct(
    u,
    o.id,
    dict(
        transaction_id=tx["id"],
        reason="Approved synthetic historical closing reference",
        rate="1.20",
        rate_on=tx["valuation"]["business_date"],
    ),
    str(uuid4()),
    tx["valuation"]["etag"],
    uuid4(),
    manual=True,
)
assert ExchangeRateSnapshot.objects.filter(
    transaction_id=tx["id"], kind="manual", supersedes__isnull=False
).exists()


def snapshot():
    cols = [
        (FinancialAccount, ("id", "currency_id")),
        (AccountBalanceSnapshot, ("id", "amount")),
        (OpeningBalance, ("id", "amount")),
        (Transaction, ("id", "amount", "source_id", "revision")),
        (TransactionSource, ("id", "event_id", "fingerprint", "source_type")),
        (TransactionClassification, ("id", "amount", "revision")),
        (Transfer, ("id", "state")),
        (Refund, ("id", "original_allocation_id")),
        (Loan, ("id", "opening_principal")),
        (
            ExchangeRateSnapshot,
            ("id", "transaction_id", "kind", "revision", "rate", "base_amount"),
        ),
    ]
    return [
        list(table.objects.order_by("id").values_list(*keys)) for table, keys in cols
    ]


before = snapshot()
assert all(
    before
), "Previous stages must seed stocks, native movements, relationships, classification and frozen valuations"
call_command("migrate", "ingestion", "0002", verbosity=0, interactive=False)
assert snapshot() == before
call_command("migrate", verbosity=0, interactive=False)
assert snapshot() == before
u = User.objects.get()
a = FinancialAccount.objects.first()
now = timezone.now()
b = ImportBatch.objects.create(
    organization_id=a.organization_id,
    account=a,
    actor=u,
    filename="synthetic.csv",
    object_key="fixture/" + uuid4().hex,
    sha256=hashlib.sha256(b"synthetic migration marker").hexdigest(),
    byte_length=1,
    format="csv",
    original_expires=now + timedelta(hours=24),
    raw_expires=now + timedelta(days=90),
)
try:
    call_command("migrate", "ingestion", "0002", verbosity=0, interactive=False)
except DatabaseError as exc:
    assert "populated statement history" in str(exc)
else:
    raise AssertionError("Populated downgrade erased history")
assert ImportBatch.objects.filter(pk=b.pk).exists() and snapshot() == before
print(
    "Stage 05.5 forward, empty reversal, re-upgrade, populated downgrade refusal and preservation of Stage 05.4 facts verified."
)
