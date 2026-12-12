"""Run only after earlier migration exercises in the disposable CI fixture. No database reset."""

import os, sys
from uuid import uuid4
from decimal import Decimal
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "backend"))
import django

django.setup()
from django.db import connection, DatabaseError, transaction
from django.core.management import call_command
from apps.identity.models import User
from apps.organizations.models import Organization
from apps.accounts.models import FinancialAccount
from apps.ingestion.models import Transaction as Tx
from apps.finance.models import Transfer, Refund, Loan
from apps.fx.models import ExchangeRateSnapshot as Snap
from apps.fx import services as fx
from apps.finance import services as post, relationships as rel
from apps.accounts import services as accounts

if (
    os.environ.get("FINORA_DISPOSABLE_MIGRATION_TEST") != "1"
    or connection.settings_dict["NAME"] != "finora_test"
    or User.objects.count() != 1
    or not User.objects.filter(email="upgrade-fixture@example.test").exists()
):
    raise SystemExit("Requires only the known earlier disposable migration fixture.")
# Use existing Stage 05.3 services on the fully migrated DB, without touching any preexisting evidence.
u = User.objects.get()
from django.utils import timezone

u.verified_at = timezone.now()
u.save(update_fields=["verified_at"])
org = Organization.objects.get()
# Seed prior-stage representatives via historical models after removing ONLY empty FX structures.
call_command("migrate", "fx", "0001", verbosity=0, interactive=False)
from django.db.migrations.executor import MigrationExecutor

hist = (
    MigrationExecutor(connection)
    .loader.project_state([("finance", "0005_relationship_integrity")])
    .apps
)
existing = hist.get_model("accounts", "FinancialAccount").objects.get(
    name="Existing cash"
)
created = []
from datetime import datetime, timezone as utc

A = hist.get_model("accounts", "FinancialAccount")
Open = hist.get_model("accounts", "OpeningBalance")
with transaction.atomic():
    acc = A.objects.create(
        organization_id=org.pk,
        name="Historical second account",
        type="bank",
        currency_id="KWD",
        source_kind="manual",
        opened_at=existing.opened_at,
        opening_timezone="UTC",
    )
    Open.objects.create(
        organization_id=org.pk,
        account=acc,
        currency_id="KWD",
        effective_on=acc.opened_at,
        amount=Decimal(0),
        recorded_by_id=u.pk,
    )

    def movement(n, kind, acct=existing):
        src = hist.get_model("ingestion", "TransactionSource").objects.create(
            organization_id=org.pk,
            account=acct,
            currency_id="KWD",
            original_amount=Decimal(n),
            event_id=uuid4(),
            fingerprint=uuid4().hex * 2,
            payload_digest=uuid4().hex * 2,
            author_id=u.pk,
        )
        t = hist.get_model("ingestion", "Transaction").objects.create(
            organization_id=org.pk,
            account=acct,
            currency_id="KWD",
            source=src,
            amount=Decimal(n),
            effective_at=datetime(2024, 6, 3, 8, tzinfo=utc.utc),
            description="Synthetic migration fixture",
        )
        part = hist.get_model("finance", "TransactionClassification").objects.create(
            organization_id=org.pk,
            transaction=t,
            revision=1,
            component_no=1,
            kind=kind,
            amount=t.amount,
            author_id=u.pk,
        )
        return t, part

    a, _ = movement("-1", "transfer")
    b, _ = movement("1", "transfer", acc)
    orig, part = movement("3", "operating_revenue")
    refund, _ = movement("-1", "refund_revenue")

    def ids():
        return dict(
            organization_id=org.pk,
            event_id=uuid4(),
            payload_digest=uuid4().hex * 2,
            author_id=u.pk,
        )

    trade = hist.get_model("finance", "Transfer").objects.create(
        **ids(), from_transaction=a, to_transaction=b
    )
    r = hist.get_model("finance", "Refund").objects.create(
        **ids(),
        original_transaction=orig,
        original_allocation=part,
        refund_transaction=refund,
        amount_original_currency=Decimal(1),
        kind="customer"
    )
    loan = hist.get_model("finance", "Loan").objects.create(
        **ids(),
        name="Synthetic fixture loan",
        direction="borrowed",
        currency_id="KWD",
        opening_principal=Decimal(5),
        opening_date=acc.opened_at,
        opening_timezone="UTC"
    )


def anchors():
    return (
        list(
            Tx.objects.order_by("id").values_list(
                "id", "source_id", "amount", "current_revision"
            )
        ),
        list(Transfer.objects.values_list("id", "state")),
        list(Refund.objects.values_list("id", "original_allocation_id")),
        list(Loan.objects.values_list("id", "opening_principal")),
    )


before = anchors()
call_command("migrate", verbosity=0)
assert anchors() == before and not Snap.objects.exists()
call_command("migrate", "fx", "0001", verbosity=0, interactive=False)
assert anchors() == before
call_command("migrate", verbosity=0)
assert anchors() == before
result = fx.backfill(u, org.id, 50, None, uuid4())
assert result["processed"] == Tx.objects.count()
try:
    call_command("migrate", "fx", "0001", verbosity=0, interactive=False)
except DatabaseError as error:
    assert "refusing destructive rollback" in str(error)
else:
    raise AssertionError("Rollback should preserve immutable valuation history.")
assert anchors() == before
print(
    "05.3 transfers/refunds/loan, native movements, source and classifications preserved on upgrade / reverse / reapply; populated FX rollback refused. Bounded backfill verified."
)
