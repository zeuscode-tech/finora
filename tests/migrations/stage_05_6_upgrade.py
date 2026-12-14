"""Populated Stage 05.5 -> 05.6 with no destructive rollback. Disposable CI database only.

Run the 05.2, 05.3, 05.4 and 05.5 exercises first in the same disposable DB.
The old statement is posted by *the exact released 05.5 code*, not reconstructed
by the candidate's implementation. File storage and broker dispatch are local
test transports here; the end-to-end job exercises the real private services.
"""
from base64 import b64encode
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
BASE = "865141ebf89db1ea69b9ebe3a3428f58aeb516b3"
OLD = ("finance", "0005_relationship_integrity")
LEAVES_55 = {OLD, ("fx", "0003_frozen_guards"), ("ingestion", "0004_statement_guards")}
SEED = sys.argv[1:2] == ["--old-code-seed"]
if (
    os.environ.get("FINORA_DISPOSABLE_MIGRATION_TEST") != "1"
    or os.environ.get("DJANGO_SETTINGS_MODULE") != "config.settings.ci"
    or os.environ.get("POSTGRES_DB") != "finora_test"
    or os.environ.get("POSTGRES_HOST") not in {"localhost", "127.0.0.1", "::1"}
    or sys.flags.optimize
):
    raise SystemExit("Requires explicitly marked, disposable loopback finora_test and CI settings; do not use -O.")
sys.path.insert(0, str(Path(sys.argv[2]) if SEED else ROOT / "backend"))
import django

django.setup()
from django.core.management import call_command
from django.db import connection, DatabaseError
from django.db.migrations.recorder import MigrationRecorder
from django.db.migrations.executor import MigrationExecutor
from apps.identity.models import User
from apps.organizations.models import Organization
from apps.accounts.models import FinancialAccount, OpeningBalance
from apps.ingestion.models import (Transaction, TransactionSource, ImportBatch, ImportJob,
    ImportPreview, ImportRecord, ImportOutcome, ImportMapping)
from apps.finance.models import TransactionClassification, Transfer, Refund, Loan
from apps.fx.models import ExchangeRateSnapshot


def check_fixture_identity():
    if (
        connection.vendor != "postgresql" or connection.settings_dict["NAME"] != "finora_test"
        or User.objects.count() != 1 or Organization.objects.count() != 1
        or not User.objects.filter(email="upgrade-fixture@example.test").exists()
        or not Organization.objects.filter(name="Upgrade fixture").exists()
        or not FinancialAccount.objects.filter(name="Existing cash", currency_id="KWD").exists()
        or not FinancialAccount.objects.filter(name="Historical EUR fixture", currency_id="EUR").exists()
        or not ImportBatch.objects.filter(filename="synthetic.csv").exists()
    ):
        raise SystemExit("Expected the marked 05.2-05.5 synthetic fixtures; refusing to migrate.")


def migration_records():
    return set(MigrationRecorder(connection).applied_migrations())


def at_55():
    applied = migration_records()
    return LEAVES_55 <= applied and not any(
        app == "finance" and name[:4] > "0005" for app, name in applied
    )


def seed_import_with_55():
    from django.core.files.uploadedfile import SimpleUploadedFile
    from apps.ingestion import services, tasks
    assert at_55(), "The 05.5 seed process must not see the obligations schema."
    u, org = User.objects.get(), Organization.objects.get()
    a = FinancialAccount.objects.get(name="Existing cash")
    # Same upstream fact reappears in a second file alongside a distinct fact:
    # two owning source records and one non-owning reference to the first.
    header = b"Date,Description,Amount,ID\n"
    first = b"2024-06-04,Stage 05.5 migration sale,1.321,SYN-1\n"
    second = b"2024-06-05,Stage 05.5 migration fee,-0.210,SYN-2\n"
    cfg = dict(columns={"date": 0, "description": 1, "amount": 2, "external_id": 3},
               timezone="Asia/Bishkek", assume_currency=True, scheme="upgrade-fixture")
    objs = {}
    with (
        patch.dict(os.environ, {"FINORA_STATEMENT_KEY": b64encode(secrets.token_bytes(32)).decode()}),
        patch.object(services.storage, "put", side_effect=objs.__setitem__),
        patch.object(services.storage, "get", side_effect=objs.__getitem__),
        patch.object(services.storage, "delete", side_effect=lambda k: objs.pop(k, None)),
        patch.object(tasks, "dispatch"),
    ):
        for i, data in enumerate((first, first + second)):
            b = services.upload(u, org.pk, a.pk, SimpleUploadedFile(
                f"migration-05-6-{i}.csv", header + data, content_type="text/csv"
            ), str(uuid4()), uuid4())
            for verb in ("inspect", "preview", "post"):
                if verb != "inspect":
                    body = ({"inline_mapping": cfg} if verb == "preview" else
                            {"digest": b["digest"], "expected_rows": 1, "accept_errors": False})
                    services.action(u, org.pk, b["id"], "preview" if verb == "preview" else "confirm",
                                    body, str(uuid4()), f'"{b["revision"]}"', uuid4())
                j = ImportJob.objects.get(batch_id=b["id"], verb=verb)
                tasks.execute(str(org.pk), str(j.pk))
                j.refresh_from_db()
                assert (j.phase, j.error) == ("done", ""), (verb, j.phase, j.error)
                b = services.serial(services.find(org.pk, b["id"]))
            assert (b["status"], b["counts"]["posted"], b["counts"]["skipped"]) == ("completed", 1, i)
    skipped = ImportOutcome.objects.get(result="skipped")
    assert skipped.movement.source.import_record_id != skipped.record_id
    assert skipped.movement.source.import_record.batch_id != skipped.record.batch_id
    assert ImportOutcome.objects.filter(result="posted", movement=skipped.movement).count() == 1


def seed_from_frozen_commit():
    # Shallow checkouts must fetch the referenced baseline. Never read customer
    # statements, use a user's working tree, or substitute HEAD if it is missing.
    archive = subprocess.run(["git", "-C", str(ROOT), "archive", BASE, "backend"],
                             check=True, stdout=subprocess.PIPE).stdout
    with tempfile.TemporaryDirectory(prefix="finora-05-5-source-") as tmp:
        with tarfile.open(fileobj=io.BytesIO(archive)) as tf:
            tf.extractall(tmp, filter="data")
        subprocess.run([sys.executable, __file__, "--old-code-seed", str(Path(tmp) / "backend")],
                       check=True)


def financial_evidence():
    # Includes all persisted columns of the preexisting financial facts, exact
    # Decimals, account/opening/observation timestamps and all lineage IDs.
    # The 05.7 correction lineage adds snapshot fields. Preserve this exercise's
    # complete 05.5 snapshot columns even while running under the latest code.
    historical = MigrationExecutor(connection).loader.project_state([OLD]).apps
    snapshots = historical.get_model("accounts", "AccountBalanceSnapshot")
    tables = (FinancialAccount, OpeningBalance, snapshots, TransactionSource,
              Transaction, TransactionClassification, Transfer, Refund, Loan,
              ExchangeRateSnapshot, ImportBatch, ImportMapping, ImportPreview,
              ImportRecord, ImportOutcome, ImportJob)
    rows = {m._meta.label: list(m.objects.order_by("pk").values_list()) for m in tables}
    assert all(rows.values()), "Each prior financial proof category must be populated."
    assert ExchangeRateSnapshot.objects.filter(kind="manual", supersedes__isnull=False).exists()
    assert TransactionSource.objects.filter(source_type="manual").exists()
    assert TransactionSource.objects.filter(source_type="statement").count() == 2
    assert ImportOutcome.objects.filter(result="skipped").count() == 1
    return rows


def trigger_state():
    with connection.cursor() as cur:
        cur.execute("""SELECT c.relname, t.tgname, t.tgenabled, pg_get_triggerdef(t.oid)
                       FROM pg_trigger t JOIN pg_class c ON t.tgrelid=c.oid
                       JOIN pg_namespace n ON n.oid=c.relnamespace
                       WHERE NOT t.tgisinternal AND n.nspname=current_schema()
                       ORDER BY c.relname, t.tgname""")
        return tuple(cur.fetchall())


def previous():
    call_command("migrate", *OLD, verbosity=0, interactive=False)
    assert at_55()


def current():
    # Exercise exactly the released 05.6 protections. Later versions would be
    # removed first on reverse, before the 05.6 guard can reject the downgrade.
    call_command("migrate", "finance", "0008_settlement_dependencies", verbosity=0, interactive=False)
    assert ("finance", "0008_settlement_dependencies") in migration_records()


def main():
    check_fixture_identity()
    if SEED:
        seed_import_with_55()
        return
    previous()
    seed_from_frozen_commit()
    before = financial_evidence()
    current()
    assert financial_evidence() == before
    previous()  # Reversal is allowed only while 05.6 has no evidence.
    assert financial_evidence() == before
    current()
    assert financial_evidence() == before
    from apps.finance import obligations
    from apps.finance.models import Obligation, ObligationEvent
    user, org = User.objects.get(), Organization.objects.get()
    obligations.create(user, org.pk, dict(direction="payable", counterparty="Synthetic migration party",
                       currency="KWD", total_amount="1.235"), str(uuid4()), uuid4())
    evidence = list(Obligation.objects.values_list())
    events = list(ObligationEvent.objects.order_by("pk").values_list())
    assert len(evidence) == len(events) == 1
    installed, guards = migration_records(), trigger_state()
    try:
        previous()
    except DatabaseError as exc:
        # A real connection error or unrelated SQL failure must not pass as the guard.
        assert "downgrade" in str(exc).lower() or "rollback" in str(exc).lower(), type(exc).__name__
    else:
        raise AssertionError("Populated obligation downgrade was not refused.")
    assert installed == migration_records() and guards == trigger_state(), "Partially removed protections!"
    assert list(Obligation.objects.values_list()) == evidence
    assert list(ObligationEvent.objects.order_by("pk").values_list()) == events
    assert financial_evidence() == before
    print("05.6 populated 05.5 forward / empty reverse / reapply / non-destructive refusal: PASS; "
          "pre-existing sources, native cash, stocks, allocation revisions, relationships, "
          "FX overrides, owned import rows and skipped reference unchanged.")


if __name__ == "__main__":
    main()
