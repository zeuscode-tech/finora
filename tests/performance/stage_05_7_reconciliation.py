"""Opt-in disposable scale exercise, not a production performance guarantee.

Synthetic speed fixture: batch via the real PostgreSQL models with *all* triggers
enabled. Measurement calls the same preview/save/evidence entry points as the UI.
No log of query text, parameters, row data, secrets, snapshots or document names.
--statistics explicitly requests a second measurement after planner statistics
are collected on a guarded NEW local synthetic database only (never automatic).
"""

from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from hashlib import sha256
import json
import os
from pathlib import Path
import resource
from statistics import median
import sys
import traceback
from time import perf_counter
from urllib.parse import urlencode
from uuid import NAMESPACE_URL, uuid4, uuid5

ROOT = Path(__file__).resolve().parents[2]
DATABASE = os.environ.get("POSTGRES_DB")
LOCAL_DB = "finora_test"
CI_DB = "finora_reconciliation_benchmark_test"
if (os.environ.get("FINORA_DISPOSABLE_RECONCILIATION_TEST") != "1"
        or os.environ.get("DJANGO_SETTINGS_MODULE") != "config.settings.ci"
        or DATABASE not in (LOCAL_DB, CI_DB)
        or (DATABASE == CI_DB and sys.argv[1:])
        or os.environ.get("POSTGRES_HOST") not in {"localhost", "127.0.0.1", "::1"}
        or sys.argv[1:] not in ([], ["--statistics"]) or sys.flags.optimize):
    raise SystemExit("Requires a named, empty loopback test database, CI settings and assertions.")
sys.path.insert(0, str(ROOT / "backend"))
import django
django.setup()
from django.core.management import call_command
from django.db import connection, transaction
from django.http import QueryDict
from django.utils import timezone as clock
from apps.accounts import services as accounts
from apps.accounts.models import FinancialAccount
from apps.finance.models import TransactionClassification as Component, Transfer
from apps.finance.rec_coverage_models import CoverageDeclaration
from apps.fx.models import ExchangeRateSnapshot as FX
from apps.identity.models import User
from apps.ingestion.models import Transaction as Posting, TransactionSource as Source
from apps.organizations.models import Organization, OrganizationMembership

START = datetime(2024, 4, 1, tzinfo=timezone.utc)
END = datetime(2024, 5, 1, tzinfo=timezone.utc)
HOT, TRANSFERS, OVERLAPS, NEIGHBOR = 20000, 2500, 2500, 64


def digest(label):
    return sha256(label.encode()).hexdigest()


def identity(label):
    return uuid5(NAMESPACE_URL, "finora-synthetic-reconciliation/" + label)


def account(user, org, name, opening):
    a = accounts.create(user, org.pk, {"name": name, "type": "bank", "currency": "USD",
        "opening_balance": opening, "opening_on": "2024-01-01"}, str(uuid4()), uuid4())
    return FinancialAccount.objects.get(pk=a["id"])


def owner(label):
    user = User.objects.create_user(f"fixture-{label}@example.test", verified_at=clock.now())
    org = Organization.objects.create(name="Synthetic " + label, base_currency_id="USD",
                                      timezone="UTC", reporting_start=date(2020, 1, 1))
    OrganizationMembership.objects.create(organization=org, user=user, role="owner")
    return user, org


def add(rows):
    if rows:
        rows[0].__class__.objects.bulk_create(rows, batch_size=250)


@transaction.atomic
def postings(user, org, bank, clearing, label, offset, count):
    """Generate 500-row groups, with one matched contra leg for every eighth event."""
    org.refresh_from_db()
    common = {"organization": org, "currency_id": "USD"}
    srcs, txs, parts, valuations, links = [], [], [], [], []

    def movement(a, n, amount, kind, when):
        tag = label + ":" + str(n)
        src = Source(**common, account=a, id=identity("src:" + tag), author=user,
                     original_amount=amount, event_id=identity("source:" + tag),
                     fingerprint=digest("fact:" + tag), payload_digest=digest("payload:" + tag))
        srcs.append(src)
        tx = Posting(**common, account=a, id=identity("posting:" + tag), source=src,
                     amount=amount, effective_at=when, description="Synthetic benchmark entry")
        txs.append(tx)
        parts.append(Component(organization=org, transaction=tx, author=user,
                               amount=amount, kind=kind, component_no=1, revision=1))
        valuations.append(FX(organization=org, transaction=tx, source=src, original_amount=amount,
            source_currency_id="USD", target_currency_id="USD", source_units=2, target_units=2,
            effective_at=when, reporting_timezone="UTC", business_date=when.date(),
            kind="identity", rate=Decimal(1), rate_on=when.date(), base_amount=amount,
            method="identity", policy="dated-flow-half-even-largest-remainder-v1",
            revision=1, classification_revision=1, org_revision=org.data_revision + 1,
            event_id=identity("valuation:" + tag), request_digest=digest("value:" + tag)))
        return tx

    for i in range(offset, offset + count):
        when = START + timedelta(seconds=125 * i)
        if i % 2 == 0:
            movement(bank, i, Decimal("3.00"), "operating_revenue", when)
        elif clearing and i % 8 == 1:
            outgoing = movement(bank, i, Decimal("-1.00"), "transfer", when)
            incoming = movement(clearing, f"peer-{i}", Decimal("1.00"), "transfer", when)
            links.append(Transfer(organization=org, author=user, event_id=identity(f"link-{i}"),
                payload_digest=digest(f"link-{i}"), from_transaction=outgoing, to_transaction=incoming))
        else:
            movement(bank, i, Decimal("-1.00"), "operating_expense", when)
    for rows in (srcs, txs, parts, valuations, links):
        add(rows)
    touch(org, bank, clearing)


def touch(org, *affected):
    from django.db.models import F
    FinancialAccount.objects.filter(pk__in=[a.pk for a in affected if a]).update(revision=F("revision") + 1)
    Organization.objects.filter(pk=org.pk).update(data_revision=F("data_revision") + 1)


def seed():
    if (connection.vendor != "postgresql" or connection.settings_dict["NAME"] != DATABASE
            or connection.settings_dict["HOST"] not in {"localhost", "127.0.0.1", "::1"}
            or connection.introspection.table_names()):
        raise SystemExit("Refusing outside the empty disposable PostgreSQL test database.")
    with connection.cursor() as db:
        db.execute("SELECT current_database(), current_schema()")
        if db.fetchone() != (DATABASE, "public"):
            raise SystemExit("Unexpected PostgreSQL database or schema.")
    call_command("migrate", verbosity=0, interactive=False)
    call_command("seed_currencies", verbosity=0)
    user, org = owner("primary")
    bank = account(user, org, "Primary bank", "1000.00")
    clearing = account(user, org, "Offset bank", "0.00")
    other, neighbor = owner("neighbor")
    foreign = account(other, neighbor, "Other bank", "77.00")
    postings(other, neighbor, foreign, None, "other", 0, NEIGHBOR)
    for offset in range(0, HOT, 500):
        postings(user, org, bank, clearing, "scope", offset, 500)
    # Genuine bounded manual declaration rows, not one bulk attestation endpoint.
    with transaction.atomic():
        for offset in range(0, OVERLAPS, 250):
            rows = []
            for n in range(offset, offset + 250):
                ref = f"Synthetic manual register segment {n:05d}"
                first = START + timedelta(days=n % 29)
                rows.append(CoverageDeclaration(organization=org, account=bank, currency_id="USD",
                    reporting_timezone="UTC", period_start=first, period_end=first + timedelta(days=2),
                    actor=user, source_type="manual", source_reference=ref,
                    reason="Synthetic two-day source review", event_id=identity(ref),
                    request_key_hash=digest("key/" + ref), payload_digest=digest("payload/" + ref),
                    reviewed_fingerprint=digest("review/" + ref), source_digest=digest(ref)))
            add(rows)
        touch(org, bank)
    assert Organization.objects.count() == 2
    assert Posting.objects.filter(account=bank).count() == HOT
    assert Posting.objects.count() == FX.objects.count() == HOT + TRANSFERS + NEIGHBOR
    assert Transfer.objects.count() == TRANSFERS and CoverageDeclaration.objects.count() == OVERLAPS
    return user, org.pk, bank.pk


def measured(fn):
    count = 0
    lock_ack = mode = None
    phases = {}

    def count_only(execute, sql, params, many, context):
        nonlocal count, lock_ack, mode
        count += 1
        # No SQL text or parameters leave this wrapper. Time database calls,
        # not just statement construction. Total write also includes commit.
        statement = sql.lstrip()
        phase = None
        if statement.startswith("CREATE TEMP TABLE fin57_stage"):
            phase = "materialize"
        elif statement.startswith(("INSERT INTO finance_reconciliationevidence",
                                   'INSERT INTO "finance_reconciliationevidence"')):
            phase = "insert_posts_and_links" if "FROM pg_temp.fin57_stage" in sql else "insert_coverage"
        elif statement.startswith("SET CONSTRAINTS") and "IMMEDIATE" in sql:
            phase = "seal"
        started = perf_counter()
        result = execute(sql, params, many, context)
        if phase:
            phases[phase] = phases.get(phase, 0) + perf_counter() - started
        if (lock_ack is None and "organizations_organization" in sql
                and ("FOR UPDATE" in sql or "FOR SHARE" in sql)):
            lock_ack = perf_counter()
            mode = "update" if "FOR UPDATE" in sql else "share"
        elif "SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY" in sql:
            mode = "read-only snapshot"
        return result

    with connection.execute_wrapper(count_only):
        started = perf_counter()
        value = fn()
        finished = perf_counter()
        elapsed = round((finished - started) * 1000, 2)
    # Proxy: statement acknowledgement to service return (normally just after
    # commit). Not direct pg_locks sampling; excludes waiting for acquisition.
    assert mode is not None, "Expected a consistent snapshot or an organization-level lock"
    lock_window = round((finished - lock_ack) * 1000, 2) if lock_ack is not None else None
    size = len(json.dumps(value, separators=(",", ":"), ensure_ascii=False).encode("utf-8"))
    # Linux ru_maxrss = KiB (macOS gives bytes). Whole-process high-water, not allocation delta.
    rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    timing = dict(ms=elapsed, sql=count, response_bytes=size, mode=mode, lock_window_ms=lock_window,
                  process_peak_mib=round(rss / (1024 ** (2 if sys.platform == "darwin" else 1)), 2))
    if phases:
        timing["selected_sql_ms"] = {key: round(value * 1000, 2) for key, value in phases.items()}
    return value, timing


def summarize(runs):
    modes = sorted({x["mode"] for x in runs})
    windows = [x["lock_window_ms"] for x in runs if x["lock_window_ms"] is not None]
    return dict(runs=len(runs), modes=modes, median_ms=round(median(x["ms"] for x in runs), 2),
                max_ms=max(x["ms"] for x in runs),
                max_lock_window_ms=max(windows, default=None), sql_min=min(x["sql"] for x in runs),
                sql_max=max(x["sql"] for x in runs), response_max_bytes=max(x["response_bytes"] for x in runs),
                process_peak_mib=max(x["process_peak_mib"] for x in runs))


def plan_for_first_page(fn):
    """Inspect the actual bounded detail SELECT, never print SQL or its parameters."""
    queries = []

    def capture(execute, sql, params, many, context):
        if sql.lstrip().startswith("SELECT") and 'FROM "finance_reconciliationevidence"' in sql:
            queries.append((sql, params))
        return execute(sql, params, many, context)

    with connection.execute_wrapper(capture):
        fn()
    assert len(queries) == 1
    with connection.cursor() as c:
        sql, params = queries[0]
        c.execute("EXPLAIN (FORMAT JSON) " + sql, params)
        value = c.fetchone()[0]
        root = (json.loads(value) if isinstance(value, str) else value)[0]["Plan"]

    def nodes(p):
        if p.get("Relation Name") == "finance_reconciliationevidence" or "Index Name" in p:
            yield {k: p[k] for k in ("Node Type", "Index Name", "Plan Rows") if k in p}
        for sub in p.get("Plans", []):
            yield from nodes(sub)

    return list(nodes(root))


def main():
    user, org, account_id = seed()
    from apps.finance import reconciliation as rec
    from apps.finance.rec_reads import evidence
    from apps.finance.models import Reconciliation, ReconciliationEvidence

    scope = {"account_id": str(account_id), "period_start": "2024-04-01", "period_end": "2024-05-01"}

    def preview():
        row = rec.preview(user, org, scope)
        assert (row["opening"], row["inflows"], row["outflows"], row["net"], row["expected_closing"]) == (
            "1000.00", "30000.00", "10000.00", "20000.00", "21000.00")
        return row

    print("Synthetic 20k hot-account population persisted.", file=sys.stderr, flush=True)
    first, cold = measured(preview)
    print("First preview (after fixture creation):", cold, file=sys.stderr, flush=True)
    warm = [measured(preview) for _ in range(3)]
    assert all(x["fingerprint"] == first["fingerprint"] for x, _ in warm)
    print("Warm previews:", summarize([r for _, r in warm]), file=sys.stderr, flush=True)
    saved, commit = measured(lambda: rec.create(
        user, org, {**scope, "observed_closing": "21000.00", "boundary_claim": "before_exclusive_end",
                    "reason": "Independent synthetic closing balance"}, str(uuid4()), uuid4(),
        etag=f'"{first["fingerprint"]}"'))
    assert commit["mode"] == "update"
    assert (saved["expected_closing"], saved["variance"], saved["coverage"]) == ("21000.00", "0.00", "attested")
    print("Save including commit:", commit, file=sys.stderr, flush=True)
    row = Reconciliation.objects.get(pk=saved["id"])
    assert row.evidence_count == HOT + TRANSFERS + OVERLAPS + 1
    assert rec.verify(row), "Saved proof must recompute from immutable pins"

    def page(n=50, cursor=None):
        params = {"limit": n}
        if cursor is not None:
            params["cursor"] = cursor
        return evidence(user, org, saved["id"], QueryDict(urlencode(params)))

    def page_profile():
        q = {n: measured(lambda: page(n))[1]["sql"] for n in (1, 20, 50)}
        assert len(set(q.values())) == 1, "Paging the saved evidence must not issue per-row queries"
        return {"queries_by_limit": q, "plan": plan_for_first_page(page),
                "first_page_50": summarize([measured(page)[1] for _ in range(7)])}

    stats = {"accounts": 3, "tenants": 2, "hot_postings": HOT, "other_tenant_postings": NEIGHBOR,
             "transfers": TRANSFERS, "identity_valuations": FX.objects.count(), "overlaps": OVERLAPS,
             "preview_first": cold, "preview_warm": summarize([r for _, r in warm]), "save": commit,
             "page_initial": measured(page)[1], "unmodified_statistics": page_profile()}
    if "--statistics" in sys.argv[1:]:
        # Explicit option only, on the new schema whose fixture has just been verified.
        with connection.cursor() as c:
            for table in (ReconciliationEvidence, Posting, Source, Component, FX, Transfer, CoverageDeclaration):
                c.execute("ANALYZE " + connection.ops.quote_name(table._meta.db_table))
        stats["refreshed_statistics"] = page_profile()
        stats["refreshed_preview"] = summarize([measured(preview)[1] for _ in range(3)])

    cursor = None
    count = entries = relationships = coverage = 0
    last = 0
    inflow = outflow = Decimal(0)
    pages = []
    while True:
        result, timing = measured(lambda: page(cursor=cursor))
        pages.append(timing)
        meta = result["meta"]
        assert meta["fingerprint"] == saved["fingerprint"]
        assert 1 <= len(result["items"]) <= 50
        for item in result["items"]:
            assert item["position"] == last + 1
            last = item["position"]
            count += 1
            if item["kind"] == "posting":
                entries += 1
                x = Decimal(item["amount"])
                if x > 0:
                    inflow += x
                else:
                    outflow -= x
            elif item["kind"] == "relationship":
                relationships += 1
                chunk = item["details"]
                assert chunk["chunk"] == 1 and len(chunk["events"]) == 1
                event = chunk["events"][0]
                assert (event["kind"], event["state"]) == ("transfer", "matched")
            else:
                assert item["kind"] == "coverage"
                coverage += 1
        cursor = meta.get("next_cursor")
        if cursor is None:
            break
        assert count < meta["total"]
    assert count == meta["total"] == row.evidence_count and entries == HOT
    assert relationships == TRANSFERS and coverage == OVERLAPS + 1
    assert (inflow, outflow) == (Decimal("30000.00"), Decimal("10000.00"))
    stats["distinct_evidence"] = count
    stats["all_pages_50"] = summarize(pages)
    with connection.cursor() as c:
        c.execute("SHOW server_version")
        stats["postgres_version"] = c.fetchone()[0]
    stats["python"] = sys.version.split()[0]
    print(json.dumps(stats, sort_keys=True))


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        # Preserve failure and source locations without leaking exception
        # messages, parameter values, generated SQL, statement rows or traces.
        lines = [frame.lineno for frame in traceback.extract_tb(error.__traceback__)
                 if Path(frame.filename).resolve() == Path(__file__).resolve()]
        raise SystemExit(f"Reconciliation benchmark failed: {type(error).__name__}, lines {lines}") from None
