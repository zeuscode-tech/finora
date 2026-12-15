"""Stage 10 adds no migrations: preserve the populated accepted Stage 09 tree."""
import json
from pathlib import Path
import subprocess
import sys

from stage_09_preserve_history import columns, connect, guards, required_environment, rows_digest

ROOT = Path(__file__).resolve().parents[2]
BASELINE = "10723b4fef2e340c640eecd5de878ceb8fe8d9e7"


def git(*args):
    return subprocess.check_output(["git", *args], cwd=ROOT, text=True).strip()


def snapshot(db):
    cols = columns(db)
    return cols, guards(db), {
        table: rows_digest(db, table, [column[0] for column in fields])
        for table, fields in cols.items()
    }


def main():
    required_environment()
    assert git("rev-parse", BASELINE) == BASELINE
    changes = git("diff", "--name-only", BASELINE, "HEAD", "--", "backend")
    assert not any("/migrations/" in path for path in changes.splitlines()), (
        "Stage 10 now changes migrations; update the approved populated oracle."
    )
    with connect() as db:
        before = snapshot(db)
        assert db.execute(
            "SELECT 1 FROM billing_plan WHERE catalog_digest <> '' LIMIT 1"
        ).fetchone(), "The Stage 09 billing upgrade was not applied"
        assert db.execute(
            "SELECT 1 FROM django_migrations WHERE app='assistant' LIMIT 1"
        ).fetchone(), "Accepted historical fixture is missing"
        assert len(before[0]) >= 70
        assert sum(count for count, _ in before[2].values()) >= 200
    subprocess.run([sys.executable, "backend/manage.py", "migrate", "--noinput"], cwd=ROOT, check=True)
    with connect() as db:
        assert snapshot(db) == before, "Populated Stage 09 rows, schema or DB guards changed"
    print(json.dumps({
        "baseline": BASELINE,
        "head": git("rev-parse", "HEAD"),
        "tables": len(before[0]), "rows": sum(count for count, _ in before[2].values()),
        "guards": sum(map(len, before[1])),
        "migration_policy": "no new migrations; existing reverse/refusal guards are inherited",
    }, sort_keys=True))


if __name__ == "__main__":
    main()
