"""Disposable 05.6 -> 05.7 upgrade on the populated 05.2–05.6 exercise chain.

Create more history using ONLY the merged 05.6 backend. Verify every pre-05.7
column including ciphertext, audit hashes, original and compensating source IDs.
No statements, keys, raw rows or account identifiers are emitted.
"""

from decimal import Decimal
import io
import os
from pathlib import Path
import secrets
import subprocess
import sys
import tarfile
import tempfile
from unittest.mock import patch
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[2]
BASE = "ecacfc1d0583a6597f54201d6e57f15d157f131a"
OLD = ("finance", "0008_settlement_dependencies")
NEW = ("finance", "0010_rec_coverage")
SEED = sys.argv[1:2] == ["--released-seed"]
if (
    os.getenv("FINORA_DISPOSABLE_MIGRATION_TEST") != "1"
    or os.getenv("DJANGO_SETTINGS_MODULE") != "config.settings.ci"
    or os.getenv("POSTGRES_DB") != "finora_test"
    or os.getenv("POSTGRES_HOST") not in {"localhost", "127.0.0.1", "::1"}
    or sys.flags.optimize
):
    raise SystemExit("Requires the marked loopback finora_test migration chain, CI settings and assertions.")
sys.path.insert(0, str(Path(sys.argv[2]) if SEED else ROOT / "backend"))
import django

django.setup()
from django.core.management import call_command
from django.db import connection, DatabaseError
from django.db.migrations.executor import MigrationExecutor
from django.db.migrations.recorder import MigrationRecorder

from apps.accounts.models import FinancialAccount
from apps.audit.models import AuditLog
from apps.finance.models import Obligation, ObligationEvent, ObligationSettlement
from apps.fx.models import ExchangeRateSnapshot
from apps.identity.models import User
from apps.ingestion.models import ImportBatch, ImportJob, ImportOutcome, ImportRaw, Transaction
from apps.organizations.models import Organization


def installed():
    return set(MigrationRecorder(connection).applied_migrations())


def at_56():
    return OLD in installed() and not any(
        app == "finance" and name[:4] > "0008" or app == "accounts" and name[:4] > "0003"
        for app, name in installed()
    )


def fixture():
    if (
        connection.vendor != "postgresql"
        or connection.settings_dict["NAME"] != "finora_test"
        or not at_56()
        or User.objects.count() != 1
        or not User.objects.filter(email="upgrade-fixture@example.test", verified_at__isnull=False).exists()
        or Organization.objects.count() != 1
        or not Organization.objects.filter(name="Upgrade fixture").exists()
        or not FinancialAccount.objects.filter(name="Existing cash", currency_id="KWD").exists()
        or not ImportBatch.objects.filter(filename="migration-05-6-1.csv", status="completed").exists()
        or not Obligation.objects.filter(counterparty="Synthetic migration party").exists()
        or ObligationSettlement.objects.exists()
    ):
        raise SystemExit("Refusing to seed anything except the existing, unmodified 05.6 upgrade fixture.")


def seed():
    """Classification revisions, linked/released and active allocations, owned rollback + skip."""
    from apps.finance import services as postings, obligations
    from apps.ingestion import services as imports, tasks

    u, o = User.objects.get(), Organization.objects.get()
    skip = ImportOutcome.objects.select_related("movement").get(result="skipped")
    t = skip.movement
    assert t.amount == Decimal("1.321") and t.source.import_record.batch_id != skip.record.batch_id
    postings.classify(
        u, o.pk, t.pk,
        {"expected_revision": 1, "reason": "Synthetic pre-upgrade allocation",
         "allocations": [{"component_no": 1, "amount": "1.321", "kind": "operating_revenue"}]},
        '"1"', str(uuid4()), uuid4(),
    )
    face = obligations.create(
        u, o.pk, {"direction": "receivable", "currency": "KWD", "total_amount": "1.321",
                   "counterparty": "Synthetic prior settlement"}, str(uuid4()), uuid4(),
    )
    terms = {"transaction_id": str(t.pk), "classification_revision": 2, "valuation_revision": 1,
             "classification_component_no": 1, "amount_native": "1.000", "amount_obligation_currency": "1.000"}
    attached = obligations.attach(u, o.pk, face["id"], terms, '"1"', str(uuid4()), uuid4())
    obligations.release(
        u, o.pk, face["id"], attached["settlement_id"],
        {"reason": "Synthetic prior correction", "classification_revision": 2, "valuation_revision": 1},
        '"2"', str(uuid4()), uuid4(),
    )
    obligations.attach(u, o.pk, face["id"], terms, '"3"', str(uuid4()), uuid4())
    # The linked movement is only referenced, never owned, by the rolled-back batch.
    b = imports.find(o.pk, skip.record.batch_id)
    synthetic_password = secrets.token_urlsafe(36)
    u.set_password(synthetic_password)
    u.save(update_fields=["password"])
    with patch.object(tasks, "dispatch"):  # local broker only; execute the real worker immediately
        imports.action(
            u, o.pk, b.pk, "rollback",
            {"confirm": True, "password": synthetic_password, "reason": "Synthetic migration reversal"},
            str(uuid4()), f'"{b.public_revision}"', uuid4(),
        )
    job = ImportJob.objects.get(batch=b, verb="rollback")
    tasks.execute(str(o.pk), str(job.pk))
    job.refresh_from_db()
    assert (job.phase, job.error) == ("done", "")
    assert Transaction.objects.get(reverses__isnull=False).amount == Decimal("0.210")
    assert not Transaction.objects.filter(reverses=t).exists()
    assert ObligationSettlement.objects.count() == 2 and ObligationEvent.objects.filter(kind="released").count() == 1


def released_code():
    data = subprocess.check_output(["git", "-C", str(ROOT), "archive", BASE, "backend"])
    with tempfile.TemporaryDirectory(prefix="finora-05-6-backend-") as tmp:
        with tarfile.open(fileobj=io.BytesIO(data)) as archive:
            archive.extractall(tmp, filter="data")
        subprocess.run([sys.executable, __file__, "--released-seed", str(Path(tmp) / "backend")], check=True)


def frozen_rows():
    # Use historical models, including exactly the former snapshot fields, not
    # the current ORM looking up fields that did not exist in the 05.6 schema.
    old = MigrationExecutor(connection).loader.project_state([OLD]).apps
    labels = (
        "accounts.FinancialAccount", "accounts.OpeningBalance", "accounts.AccountBalanceSnapshot",
        "accounts.WriteReceipt", "ingestion.TransactionSource", "ingestion.Transaction",
        "finance.TransactionClassification", "finance.Transfer", "finance.Refund", "finance.Loan",
        "fx.ExchangeRateSnapshot", "ingestion.ImportBatch", "ingestion.ImportMapping",
        "ingestion.ImportPreview", "ingestion.ImportRecord", "ingestion.ImportRaw",
        "ingestion.ImportOutcome", "ingestion.ImportJob",
        "finance.Obligation", "finance.ObligationSettlement", "finance.ObligationEvent",
    )
    proof = {k: tuple(old.get_model(k).objects.order_by("pk").values_list()) for k in labels}
    proof["audit.AuditLog"] = tuple(AuditLog.objects.order_by("pk").values_list())
    assert all(proof.values())
    assert ExchangeRateSnapshot.objects.filter(kind="manual", supersedes__isnull=False).exists()
    assert ImportRaw.objects.filter(ciphertext__isnull=False).exists()
    assert Transaction.objects.filter(source__source_type="import_reversal", reverses__isnull=False).count() == 1
    assert ImportOutcome.objects.filter(result="skipped").count() == 1
    return proof


def protections():
    with connection.cursor() as c:
        c.execute("""
            SELECT cls.relname, t.tgname, t.tgenabled, pg_get_triggerdef(t.oid), pg_get_functiondef(t.tgfoid)
              FROM pg_trigger t JOIN pg_class cls ON t.tgrelid = cls.oid
              JOIN pg_namespace ns ON cls.relnamespace = ns.oid
             WHERE ns.nspname = current_schema() AND NOT t.tgisinternal ORDER BY 1,2
        """)
        triggers = tuple(c.fetchall())
        c.execute("""
            SELECT cls.relname, k.conname, pg_get_constraintdef(k.oid)
              FROM pg_constraint k JOIN pg_class cls ON k.conrelid = cls.oid
              JOIN pg_namespace ns ON cls.relnamespace = ns.oid
             WHERE ns.nspname = current_schema() ORDER BY 1,2
        """)
        return triggers, tuple(c.fetchall())


def reverse():
    # 0004 is an accounts migration; targeting finance alone leaves it behind.
    call_command("migrate", "accounts", "0003_opening_timezone", verbosity=0, interactive=False)
    assert at_56()


def forward():
    # Exercise the accepted 05.7 leaf. Applying later reporting first would
    # allow Django to reverse an unrelated migration before the 05.7 guard.
    call_command("migrate", *NEW, verbosity=0, interactive=False)
    assert NEW in installed()


def main():
    fixture()
    if SEED:
        seed()
        return
    released_code()
    before, previous_guards, previous_migrations = frozen_rows(), protections(), installed()
    forward()
    from apps.accounts.models import AccountBalanceSnapshot
    from apps.finance import reconciliation as rec
    from apps.finance.models import Reconciliation, ReconciliationEvidence
    from apps.finance.rec_coverage_models import CoverageDeclaration
    assert not Reconciliation.objects.exists() and not CoverageDeclaration.objects.exists()
    assert frozen_rows() == before
    assert AccountBalanceSnapshot.objects.exists() and not AccountBalanceSnapshot.objects.exclude(version=1).exists()
    reverse()
    assert previous_migrations == installed() and previous_guards == protections()
    assert frozen_rows() == before
    forward()
    assert frozen_rows() == before
    # Pin an independently known old EUR transaction and both its frozen FX versions.
    u, o = User.objects.get(), Organization.objects.get()
    a = FinancialAccount.objects.get(name="Historical EUR fixture")
    scope = {"account_id": str(a.pk), "period_start": "2024-04-01", "period_end": "2024-05-01"}
    score = rec.preview(u, o.pk, scope)
    saved = rec.create(u, o.pk, {**scope, "observed_closing": None}, str(uuid4()), uuid4(),
                       etag=f'"{score["fingerprint"]}"')
    assert saved["expected_closing"] == "20.00" and saved["variance"] is None
    pin = ReconciliationEvidence.objects.get(reconciliation_id=saved["id"], kind="posting")
    assert rec.verify(pin.reconciliation)
    assert pin.transaction.account_id == a.pk and pin.fx_snapshot.revision == 2
    assert pin.fx_snapshot.supersedes_id is not None
    assert pin.fx_snapshot.base_amount == Decimal("24.000")
    changed = (Reconciliation, ReconciliationEvidence, CoverageDeclaration, AccountBalanceSnapshot)

    def state():
        return (installed(), protections(), frozen_rows(),
                [tuple(model.objects.order_by("pk").values_list()) for model in changed])

    after = state()
    try:
        reverse()
    except DatabaseError as exc:
        info = str(exc).lower()
        assert ("downgrade" in info or "rollback" in info) and ("reconcil" in info or "05.7" in info)
    else:
        raise AssertionError("Populated reconciliation rollback was not refused.")
    assert state() == after, "A refused downgrade changed financial evidence or its protections"
    print("05.7 preserved populated 05.6 sources, classifications, compensation, FX, linked/released "
          "settlements, encrypted metadata and audit; empty reverse/reapply and populated refusal "
          "with unchanged migration records, constraints and triggers: PASS.")


if __name__ == "__main__":
    main()
