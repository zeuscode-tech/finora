"""Run after the exact populated Stage 05.7 migration exercise on disposable CI."""
from hashlib import sha256
import os
from pathlib import Path
import sys
from uuid import uuid4

if (
    os.getenv("FINORA_DISPOSABLE_MIGRATION_TEST") != "1"
    or os.getenv("DJANGO_SETTINGS_MODULE") != "config.settings.ci"
    or os.getenv("POSTGRES_DB") != "finora_test"
    or os.getenv("POSTGRES_HOST") not in {"localhost", "127.0.0.1", "::1"}
    or sys.flags.optimize
):
    raise SystemExit("Requires the marked loopback finora_test migration chain.")

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))
import django
django.setup()

from django.core.management import call_command
from django.db import DatabaseError, connection
from django.db.migrations.recorder import MigrationRecorder
from rest_framework.test import APIClient
from apps.finance.models import Reconciliation, ReconciliationEvidence
from apps.identity.models import User
from apps.organizations.models import Organization

TARGET = ("reporting", "0001_initial")


def installed():
    return set(MigrationRecorder(connection).applied_migrations())


def tables():
    with connection.cursor() as c:
        c.execute("""
            SELECT tablename FROM pg_tables WHERE schemaname = current_schema()
            -- Django post_migrate legitimately adds content types and permissions
            -- for new reporting models. These catalogs are not financial facts.
            AND tablename NOT IN ('django_migrations', 'django_session', 'django_content_type', 'auth_permission')
            ORDER BY tablename
        """)
        return [row[0] for row in c]


def state(names):
    with connection.cursor() as c:
        digests = {}
        for name in names:
            table_name = connection.ops.quote_name(name)
            c.execute(f'SELECT row_to_json(t)::text FROM {table_name} t ORDER BY row_to_json(t)::text COLLATE "C"')
            h = sha256()
            for (row,) in c:
                h.update(row.encode() + b"\n")
            digests[name] = h.hexdigest()
        c.execute("""
            SELECT rel.relname, t.tgname, t.tgenabled, pg_get_triggerdef(t.oid), pg_get_functiondef(t.tgfoid)
              FROM pg_trigger t JOIN pg_class rel ON rel.oid = t.tgrelid
              JOIN pg_namespace ns ON ns.oid = rel.relnamespace
             WHERE ns.nspname = current_schema() AND NOT t.tgisinternal AND rel.relname = ANY(%s) ORDER BY 1,2
        """, [names])
        triggers = c.fetchall()
        c.execute("""
            SELECT rel.relname, k.conname, k.convalidated, pg_get_constraintdef(k.oid)
              FROM pg_constraint k JOIN pg_class rel ON rel.oid = k.conrelid
              JOIN pg_namespace ns ON ns.oid = rel.relnamespace
             WHERE ns.nspname = current_schema() AND rel.relname = ANY(%s) ORDER BY 1,2
        """, [names])
        return digests, triggers, c.fetchall()


def migrate(target):
    call_command("migrate", "reporting", target, interactive=False, verbosity=0)


def main():
    assert connection.vendor == "postgresql"
    old_migrations = installed()
    assert ("finance", "0010_rec_coverage") in old_migrations and TARGET not in old_migrations
    assert User.objects.count() == 1 and Organization.objects.count() == 1
    user = User.objects.get(email="upgrade-fixture@example.test")
    org = Organization.objects.get(name="Upgrade fixture")
    assert Reconciliation.objects.filter(organization=org).exists()
    assert ReconciliationEvidence.objects.filter(kind="posting").exists()
    old_tables = tables()
    baseline = state(old_tables)
    migrate("0001_initial")
    assert TARGET in installed() and state(old_tables) == baseline
    migrate("zero")
    assert installed() == old_migrations and tables() == old_tables and state(old_tables) == baseline
    migrate("0001_initial")
    assert state(old_tables) == baseline

    client = APIClient()
    client.force_login(user)
    route = f"/api/v1/organizations/{org.pk}/reports"
    current = client.get(route + "/cash-flow", {"from": "2024-04-01", "to_exclusive": "2024-05-01"})
    assert current.status_code == 200, f"Unexpected current report HTTP {current.status_code}"
    result = current.json()
    saved = client.post(route + "/snapshots", {
        "type": "cash-flow", "query": result["query"], "report_token": result["report_token"],
        "expected_data_revision": result["scope"]["data_revision"], "expected_fingerprint": result["fingerprint"],
    }, format="json", HTTP_IDEMPOTENCY_KEY=str(uuid4()))
    assert saved.status_code == 201, f"Unexpected snapshot HTTP {saved.status_code}"

    all_tables, all_migrations = tables(), installed()
    after = state(all_tables)
    try:
        migrate("zero")
    except DatabaseError as exc:
        reason = str(exc).lower()
        assert "report" in reason and ("rollback" in reason or "downgrade" in reason)
    else:
        raise AssertionError("A populated reporting downgrade was not refused.")
    assert tables() == all_tables and installed() == all_migrations and state(all_tables) == after
    print("Stage 06 migration: exact 05.7 rows and guards preserved; empty reverse/reapply and populated refusal passed.")


if __name__ == "__main__":
    main()
