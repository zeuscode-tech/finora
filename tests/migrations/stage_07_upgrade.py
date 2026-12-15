"""Pinned Stage 06 -> 07 on the inherited, populated upgrade fixture. Disposable PostgreSQL only.

The old backend seeds and reads its own schema in another process. The current process
compares every former column, frozen report and source ID, without logging protected data.
Call --released-seed as documented by the banking-migration job; never on a working DB.
"""
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
import sys
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[2]
BASE = "05b8305dc5e1fa5f0d7125749a404322ac0d9e0f"
SEED = sys.argv[1:2] == ["--released-seed"]
if (os.environ.get("FINORA_DISPOSABLE_MIGRATION_TEST") != "1"
    or os.environ.get("DJANGO_SETTINGS_MODULE") != "config.settings.ci"
    or os.environ.get("POSTGRES_DB") != "finora_test"
    or os.environ.get("POSTGRES_HOST") not in {"127.0.0.1", "::1", "localhost"}
    or sys.flags.optimize or len(sys.argv) != (4 if SEED else 2)):
    raise SystemExit("Requires the marked, populated loopback finora_test database and active assertions.")
if SEED:
    baseline = Path(sys.argv[2]).resolve()
    if subprocess.check_output(["git", "-C", str(baseline), "rev-parse", "HEAD"], text=True).strip() != BASE:
        raise SystemExit("Not the accepted Stage 06 worktree.")
    sys.path.insert(0, str(baseline / "backend"))
else:
    sys.path.insert(0, str(ROOT / "backend"))

import django
django.setup()
from django.core.management import call_command
from django.db import DatabaseError, connection
from django.db.migrations.executor import MigrationExecutor
from django.db.migrations.recorder import MigrationRecorder
from django.db.migrations.exceptions import IrreversibleError
from django.test import Client
from rest_framework.test import APIClient
from apps.identity.models import User
from apps.reporting.models import ReportSnapshot, ReportExportJob
from apps.organizations.models import Organization

EXCLUDE = {"auth_permission", "django_content_type", "django_migrations", "django_session"}


def installed():
    return set(MigrationRecorder(connection).applied_migrations())


def schema():
    with connection.cursor() as c:
        c.execute("""SELECT table_name, column_name, data_type, is_nullable, character_maximum_length, numeric_precision, numeric_scale, collation_name
            FROM information_schema.columns WHERE table_schema=current_schema()
            ORDER BY table_name, ordinal_position""")
        result = {}
        for table, col, *typ in c:
            if table not in EXCLUDE:
                result.setdefault(table, {})[col] = typ
        return result


def content(columns):
    """Use only pre-existing columns on both sides; added nullable origin FKs are not rewritten rows."""
    q = connection.ops.quote_name
    with connection.cursor() as c:
        result = {}
        for table, cols in columns.items():
            projection = ",".join(q(k) for k in cols)
            c.execute(f'SELECT row_to_json(r)::text FROM (SELECT {projection} FROM {q(table)}) AS r '
                      'ORDER BY row_to_json(r)::text COLLATE "C"')
            h = sha256()
            count = 0
            for (row,) in c:
                h.update(row.encode() + b"\n")
                count += 1
            result[table] = [count, h.hexdigest()]
        return result


def guards():
    with connection.cursor() as c:
        c.execute("""SELECT cl.relname || ':' || t.tgname, t.tgenabled, pg_get_triggerdef(t.oid),
              pg_get_functiondef(t.tgfoid) FROM pg_trigger t JOIN pg_class cl ON cl.oid=t.tgrelid
              JOIN pg_namespace ns ON ns.oid=cl.relnamespace WHERE ns.nspname=current_schema() AND NOT t.tgisinternal
              ORDER BY 1""")
        values = {k: list(v) for k,*v in c}
        c.execute("""SELECT cl.relname || ':' || k.conname, k.convalidated, pg_get_constraintdef(k.oid)
            FROM pg_constraint k JOIN pg_class cl ON cl.oid=k.conrelid JOIN pg_namespace ns ON ns.oid=cl.relnamespace
            WHERE ns.nspname=current_schema() ORDER BY 1""")
        return values | {k: list(v) for k,*v in c}


def indexes():
    with connection.cursor() as c:
        c.execute("SELECT tablename||':'||indexname,indexdef FROM pg_indexes WHERE schemaname=current_schema() ORDER BY 1")
        return dict(c.fetchall())


def permissions():
    # Django permits new app permissions; historical content type / permission identities must remain.
    with connection.cursor() as c:
        c.execute("""SELECT p.id, t.id, t.app_label, t.model, p.codename, p.name FROM auth_permission p
                        JOIN django_content_type t ON t.id=p.content_type_id ORDER BY p.id""")
        return [list(row) for row in c]


def copy_hash(obj):
    return sha256(json.dumps(obj, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def read_json(client, route):
    resp = client.get(route)
    if resp.status_code != 200:
        raise AssertionError("Historical read failed with HTTP " + str(resp.status_code))
    return resp.json()


def captured_safe(user, org, snap, *, seed_export=False):
    # Real service/query behind an authenticated request; avoid touching the historic
    # user's last_login merely by reading this snapshot in the migration verifier.
    c = APIClient(HTTP_HOST="localhost")
    c.force_authenticate(user=user)
    base = f"/api/v1/organizations/{org.pk}/reports"
    pr = read_json(c, f"{base}/snapshots/{snap.pk}")
    if seed_export:
        body = {"type": snap.report_type, "snapshot_id": str(snap.pk), "expected_fingerprint": snap.fingerprint,
                "expected_data_revision": snap.data_revision, "format": "csv", "acknowledge_incomplete": True}
        r = c.post(base + "/exports", body, content_type="application/json",
                   HTTP_IDEMPOTENCY_KEY=str(uuid4()))
        assert r.status_code == 202, "Historical queued export metadata required"
    job = ReportExportJob.objects.get(organization=org, snapshot=snap)
    items = []
    path = f"{base}/snapshots/{snap.pk}/evidence"
    from urllib.parse import urlencode
    qs = {"limit": 7}
    while True:
        payload = read_json(c, path + "?" + urlencode(qs))
        assert payload["total"] == snap.evidence_count
        items.extend(payload["items"])
        if not payload["next_cursor"]:
            break
        assert len(items) < payload["total"] and payload["next_cursor"] != qs.get("cursor")
        qs["cursor"] = payload["next_cursor"]
    assert len(items) == snap.evidence_count > 0
    return copy_hash([pr["projection"], pr["fingerprint"], items, read_json(c, f"{base}/exports/{job.pk}")])


def report_fixture(seed=False):
    assert connection.vendor == "postgresql" and connection.settings_dict["NAME"] == "finora_test"
    with connection.cursor() as c:
        c.execute("SELECT current_database(), current_schema(),current_setting('log_statement'),"
                  "current_setting('log_min_error_statement'),current_setting('log_parameter_max_length_on_error')")
        assert c.fetchone() == ("finora_test", "public", "none", "panic", "0")
    assert User.objects.count() == Organization.objects.count() == ReportSnapshot.objects.count() == 1
    u = User.objects.get(email="upgrade-fixture@example.test")
    o = Organization.objects.get(name="Upgrade fixture")
    s = ReportSnapshot.objects.get(organization=o, actor=u)
    return captured_safe(u, o, s, seed_export=seed)


def baseline_state(out):
    assert ("reporting", "0001_initial") in installed() and not any(a == "integration" for a,_ in installed())
    released_hash = report_fixture(seed=True)
    tables = schema()
    # write only hashes and schema/guard definitions; no raw rows, tokens or normalized bank evidence
    out.write_text(json.dumps({"columns": tables, "content": content(tables), "guards": guards(),
              "snapshot_hash": released_hash, "old_migrations": sorted(installed()),
              "indexes": indexes(), "permissions": permissions(),
              "targets": MigrationExecutor(connection).loader.graph.leaf_nodes()}, separators=(",", ":")))


def main(path):
    old = json.loads(path.read_text())
    assert set(map(tuple, old["old_migrations"])) == installed()
    columns = old["columns"]
    for t in ("ingestion_transaction", "ingestion_transactionsource", "finance_transfer", "finance_refund",
              "finance_loan", "finance_obligation", "finance_obligationsettlement", "finance_reconciliation",
              "finance_reconciliationevidence", "fx_exchangeratesnapshot", "reporting_reportsnapshot",
              "reporting_reportexportjob", "reporting_reportevidence", "audit_auditlog"):
        assert old["content"][t][0] > 0, "Incomplete prior migration fixture: " + t
    assert content(columns) == old["content"] and old["guards"] == guards()

    def forward():
        call_command("migrate", verbosity=0, interactive=False)
        assert any(a == "integration" for a,_ in installed())
        after = schema()
        assert not {t for t in columns if t not in after}
        for t, cols in columns.items():
            for name, typ in cols.items():
                # The original origin discriminator widens 16 -> 24 characters for provider_reversal.
                if (t, name) == ("ingestion_transactionsource", "source_type"):
                    assert typ[2] == 16 and after[t][name] == typ[:2] + [24] + typ[3:]
                else:
                    assert after[t][name] == typ, "Unexpected historic column shape: " + t + "." + name
        assert set(map(tuple,old["permissions"])) <= set(map(tuple,permissions()))
        idx = indexes()
        assert all(idx.get(k) == v for k,v in old["indexes"].items()), "Unexpected historical index change"
        assert content(columns) == old["content"]
        assert report_fixture() == old["snapshot_hash"]
        now = guards()
        alterations = {k for k,v in old["guards"].items() if now.get(k) != v}
        # Only explicitly reviewed origin and scope guard definitions may change; never
        # silently omit a table's checks. Exact 06 definitions must return on empty downgrade.
        assert not (alterations - CHANGED_GUARDS), "Unexpected historical guard change: " + str(sorted(alterations))
        return now

    forward()
    ex = MigrationExecutor(connection)
    targets = list(map(tuple, old["targets"])) + [("integration", None)]
    ex.migrate(targets)
    assert installed() == set(map(tuple, old["old_migrations"]))
    assert schema() == columns and guards() == old["guards"] and content(columns) == old["content"]
    assert indexes() == old["indexes"]
    forward()
    # Produce one actual banking fact through the application's owner-only mutation.
    seed_banking_history()
    all_columns = schema()
    prior = installed(), all_columns, content(all_columns), guards()
    try:
        call_command("migrate", "integration", "zero", verbosity=0, interactive=False)
    except (DatabaseError, IrreversibleError, RuntimeError) as err:
        msg = str(err).lower()
        assert ("rollback" in msg or "downgrade" in msg or "reverse" in msg) and any(
            x in msg for x in ("bank", "integration", "provider", "history"))
    else:
        raise AssertionError("Populated Stage 07 downgrade not refused")
    assert prior == (installed(), schema(), content(all_columns), guards())
    assert report_fixture() == old["snapshot_hash"]
    print(f"Stage 07: verified {len(columns)} historical tables, {len(old['guards'])} historical guards, "
          "frozen report, full evidence, prior export and unchanged populated downgrade refusal.")


# Audited changes for provider-origin facts; intentionally not a wildcard.
CHANGED_GUARDS = {
    "ingestion_transactionsource:src_origin_nonzero",  # source CHECK extends, does not replace historical XOR
    "ingestion_transactionsource:i55_check_source",   # new origins get separate reciprocal b07 checks
    "finance_obligationsettlement:obls_shape",        # allow only explicitly reviewed provider originals
}


def seed_banking_history():
    # Construct through current service if the model requires additional authenticated evidence;
    # use a real test connection in the exact historical organization, never a live account.
    client = Client(HTTP_HOST="localhost", enforce_csrf_checks=True)
    user = User.objects.get(email="upgrade-fixture@example.test")
    org = Organization.objects.get(name="Upgrade fixture")
    client.force_login(user)
    read_json(client, "/api/v1/auth/csrf")
    header = {"HTTP_X_CSRFTOKEN": client.cookies["csrftoken"].value, "HTTP_IDEMPOTENCY_KEY": str(uuid4())}
    import secrets
    password = secrets.token_urlsafe(32)
    user.set_password(password)
    user.save(update_fields=["password"])
    client.force_login(user)
    read_json(client, "/api/v1/auth/csrf")
    header["HTTP_X_CSRFTOKEN"] = client.cookies["csrftoken"].value
    prefix = f"/api/v1/organizations/{org.pk}/integrations"
    assert client.post(prefix + "/reauthenticate", {"password": password}, content_type="application/json", **header).status_code in (200,204)
    header["HTTP_IDEMPOTENCY_KEY"] = str(uuid4())
    r = client.post(prefix + "/consent/start", {}, content_type="application/json", **header)
    assert r.status_code in (200, 201) and r.json()["mode"] == "synthetic_test"
    from django.apps import apps
    assert apps.get_model("integration", "ConsentAttempt").objects.filter(organization=org).exists()


if __name__ == "__main__":
    target = Path(sys.argv[-1])
    baseline_state(target) if SEED else main(target)
