"""Check the fully populated accepted Stage 08 database before/after additive billing migration."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys

import psycopg
from psycopg import sql

ROOT = Path(__file__).resolve().parents[2]
APPENDED_TABLES = {"billing_plan", "django_migrations", "auth_permission", "django_content_type"}
PREVIOUS_BILLING = {"0001_initial", "0002_initial"}


def required_environment():
    if (sys.flags.optimize or os.environ.get("FINORA_DISPOSABLE_MIGRATION_TEST") != "1"
            or os.environ.get("DJANGO_SETTINGS_MODULE") != "config.settings.ci"
            or os.environ.get("POSTGRES_DB") != "finora_test"
            or os.environ.get("POSTGRES_HOST") not in {"localhost","127.0.0.1","::1"}):
        raise SystemExit("This probe requires the marked populated loopback Stage 08 fixture.")


def connect():
    return psycopg.connect(host=os.environ["POSTGRES_HOST"],dbname=os.environ["POSTGRES_DB"],
                           user=os.environ["POSTGRES_USER"],password=os.environ["POSTGRES_PASSWORD"],
                           port=os.environ.get("POSTGRES_PORT") or 5432)


def columns(db):
    rows = db.execute("""
        SELECT table_name, column_name, data_type, udt_name, is_nullable,
               column_default, character_maximum_length, numeric_precision, numeric_scale
          FROM information_schema.columns
         WHERE table_schema = 'public' ORDER BY table_name, ordinal_position
    """)
    result = {}
    for table, *col in rows:
        result.setdefault(table, []).append(tuple(col))
    return result


def guards(db):
    def get(query):
        return set(db.execute(query).fetchall())
    return (
        get("""SELECT t.relname, o.conname, pg_get_constraintdef(o.oid)
                FROM pg_constraint o JOIN pg_class t ON t.oid=o.conrelid
                WHERE t.relnamespace='public'::regnamespace"""),
        get("""SELECT t.relname, o.tgname, pg_get_triggerdef(o.oid), o.tgenabled
                FROM pg_trigger o JOIN pg_class t ON t.oid=o.tgrelid
                WHERE t.relnamespace='public'::regnamespace AND NOT o.tgisinternal"""),
        get("""SELECT tablename,indexname,indexdef FROM pg_indexes WHERE schemaname='public'"""),
    )


def rows_digest(db, table, names, kept_ids=None):
    projection = sql.SQL(",").join(sql.Identifier(name) for name in names)
    statement = sql.SQL("SELECT (row_to_json(r)::text) AS document FROM (SELECT {} FROM {}{}) r ORDER BY (row_to_json(r)::text) COLLATE \"C\"").format(
        projection, sql.Identifier("public",table), sql.SQL(" WHERE id = ANY(%s)") if kept_ids is not None else sql.SQL(""))
    arguments = (list(kept_ids),) if kept_ids is not None else ()
    hashed, count = hashlib.sha256(), 0
    for (document,) in db.execute(statement, arguments):
        data = document.encode()
        hashed.update(len(data).to_bytes(8,"big"))
        hashed.update(data)
        count += 1
    return count, hashed.hexdigest()


def main():
    required_environment()
    with connect() as db:
        before = columns(db)
        assert db.execute("SELECT 1 FROM django_migrations WHERE app='assistant' LIMIT 1").fetchone()
        actual_billing = {name for (name,) in db.execute("SELECT name FROM django_migrations WHERE app='billing'")}
        assert actual_billing == PREVIOUS_BILLING, "Expected exact historical billing schema before upgrade"
        kept = {table:{entry[0] for entry in db.execute(
            sql.SQL("SELECT id FROM {}").format(sql.Identifier("public",table)))} for table in APPENDED_TABLES}
        old_guards = guards(db)
        digests = {table:rows_digest(db,table,[c[0] for c in cols],kept.get(table))
                   for table,cols in before.items()}
        assert len(before)>=60 and sum(count for count,_ in digests.values())>=200
    env = dict(os.environ, FINORA_BANK_MODE="disabled", FINORA_ASSISTANT_MODE="deterministic",
               FINORA_BILLING_MODE="disabled")
    subprocess.run([sys.executable,"backend/manage.py","migrate","--noinput"],cwd=ROOT,env=env,check=True)
    with connect() as db:
        after = columns(db)
        for table, cols in before.items():
            assert table in after, "Historical table removed: "+table
            metadata = dict((col[0],col[1:]) for col in after[table])
            assert all(metadata.get(col[0])==col[1:] for col in cols), "Historical column changed: "+table
            assert rows_digest(db,table,[c[0] for c in cols],kept.get(table))==digests[table], "Historical row changed: "+table
        new_content = set(db.execute(
            "SELECT id, model FROM django_content_type WHERE NOT (id=ANY(%s)) AND app_label='billing'",
            (list(kept["django_content_type"]),),
        ).fetchall())
        expected_models = {"billingdelivery","billinginvoice","billingproviderevent","checkoutintent",
                           "subscriptionevent","usageevent","usagewindow"}
        assert {model for _,model in new_content} == expected_models
        assert db.execute("SELECT COUNT(*) FROM django_content_type WHERE NOT(id=ANY(%s))",
                          (list(kept["django_content_type"]),)).fetchone()[0] == len(new_content)
        permissions = set(db.execute(
            "SELECT content_type_id,codename FROM auth_permission WHERE NOT (id=ANY(%s))",
            (list(kept["auth_permission"]),),
        ).fetchall())
        assert permissions == {(pk,f"{verb}_{model}") for pk,model in new_content
                              for verb in ("add","change","delete","view")}
        fresh_guards = guards(db)
        assert all(old <= new for old,new in zip(old_guards,fresh_guards)), "Historical guard changed"
        plans = set(db.execute("SELECT code, monthly_price_cents FROM billing_plan WHERE catalog_digest <> ''").fetchall())
        assert plans == {("starter",2900),("team",5900),("scale",11900)}
        assert not db.execute("SELECT 1 FROM billing_subscription WHERE source_mode <> 'legacy' LIMIT 1").fetchone()
    print(json.dumps(dict(historical_tables=len(before), rows=sum(x[0] for x in digests.values()),
                          guards=sum(map(len,old_guards)), preserved=True), sort_keys=True))


if __name__=="__main__":
    main()
