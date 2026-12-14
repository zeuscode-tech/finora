"""Synthetic register/read benchmark, never a production load test.

Run once against a new, empty, explicitly marked PostgreSQL finora_test with CI
settings. It refuses a populated schema, seeds through real domain commands and
does not emit tenant IDs, tokens, SQL text, customer names or request payloads.
"""
from datetime import date
import json
import os
from pathlib import Path
from statistics import median
import sys
from time import perf_counter
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[2]
if (os.environ.get("FINORA_DISPOSABLE_REGISTER_TEST") != "1"
    or os.environ.get("DJANGO_SETTINGS_MODULE") != "config.settings.ci"
    or os.environ.get("POSTGRES_DB") != "finora_test"
    or os.environ.get("POSTGRES_HOST") not in {"localhost", "127.0.0.1", "::1"}
    or sys.argv[1:] not in ([], ["--planner"]) or sys.flags.optimize):
    raise SystemExit("A new marked loopback finora_test and CI settings are required; optional flag: --planner.")
sys.path.insert(0, str(ROOT / "backend"))
import django
django.setup()
from django.core.management import call_command
from django.db import connection
from django.http import QueryDict
from django.utils import timezone
from apps.accounts import services as accounts
from apps.finance import obligations as ob, obligation_reads as reads, services as postings
from apps.finance.obligation_models import Obligation, ObligationEvent, ObligationSettlement
from apps.identity.models import User
from apps.ingestion.models import Transaction
from apps.organizations.models import Organization, OrganizationMembership


def params(**values):
    q = QueryDict("", mutable=True)
    q.update(values)
    return q


def key():
    return str(uuid4())


def build():
    if connection.vendor != "postgresql" or connection.settings_dict["NAME"] != "finora_test":
        raise SystemExit("Only disposable PostgreSQL finora_test is supported.")
    if connection.introspection.table_names():
        raise SystemExit("Refusing to seed a nonempty schema.")
    call_command("migrate", verbosity=0, interactive=False)
    call_command("seed_currencies", verbosity=0)
    user = User.objects.create_user("synthetic-register@example.test", verified_at=timezone.now())
    org = Organization.objects.create(name="Synthetic register", base_currency_id="USD",
                                      timezone="UTC", reporting_start=date(2020, 1, 1))
    OrganizationMembership.objects.create(organization=org, user=user, role="owner")
    a = accounts.create(user, org.pk, {"name":"Benchmark synthetic bank", "type":"bank",
        "currency":"USD", "opening_balance":"1000.00", "opening_on":"2024-01-01"}, key(), uuid4())
    t = postings.create(user, org.pk, {"account_id":a["id"], "amount":"500.00", "currency":"USD",
        "effective_at":"2024-04-01T00:00:00+00:00", "description":"Synthetic receipt"}, key(), uuid4())
    t = postings.classify(user, org.pk, t["id"], {"expected_revision": t["current_revision"],
        "reason":"Synthetic revenue classification",
        "allocations":[{"component_no":1, "amount":"500.00", "kind":"operating_revenue"}]},
        f'"{t["revision"]}"', key(), uuid4())["transaction"]
    amount = {"transaction_id":t["id"], "classification_revision":t["current_revision"],
              "valuation_revision":1, "classification_component_no":1,
              "amount_native":"2.00","amount_obligation_currency":"2.00"}
    sample = None
    for i in range(1024):
        row = ob.create(user, org.pk, {"direction":"payable" if i % 4 == 0 else "receivable",
            "currency":"USD", "total_amount":"100.00", "counterparty":f"Synthetic {i:04d}",
            "issued_on":"2024-03-01", "due_on":"2024-06-01"}, key(), uuid4())
        if i % 8 == 1:
            out = ob.attach(user, org.pk, row["id"], amount, f'"{row["revision"]}"', key(), uuid4())
            if sample is None:
                sample = (row["id"], out)
    # One commitment now has enough *real* history to test continuation pages,
    # replay pins and response bounds. One shared component has 128 active links.
    pk, out = sample
    for _ in range(60):
        out = ob.release(user, org.pk, pk, out["settlement_id"],
            {"classification_revision":t["current_revision"],"valuation_revision":1,
             "reason":"Synthetic reviewed allocation correction"}, f'"{out["revision"]}"', key(), uuid4())
        out = ob.attach(user, org.pk, pk, amount, f'"{out["revision"]}"', key(), uuid4())
    assert (Obligation.objects.count(), ObligationSettlement.objects.count(),
            ObligationEvent.objects.count(), ob.active_settlements(org).count()) == (1024,188,1272,128)
    assert Transaction.objects.count() == 1
    return user, org.pk, pk


def measured(fn):
    count = 0
    def note(execute, sql, ps, many, context):
        nonlocal count
        count += 1
        return execute(sql, ps, many, context)
    with connection.execute_wrapper(note):
        t0 = perf_counter()
        value = fn()
        ms = (perf_counter() - t0) * 1000
    return value, ms, count


def samples(fn):
    fn()  # explicit warm-up excluded
    timings = [measured(fn)[1:] for _ in range(8)]
    return {"runs": len(timings), "warm_median_ms": round(median(x[0] for x in timings),2),
            "warm_max_ms": round(max(x[0] for x in timings),2),
            "sql_min": min(x[1] for x in timings), "sql_max": max(x[1] for x in timings)}


def planner_evidence(fn):
    """Inspect only SELECTs from this synthetic read; never print SQL or its parameters."""
    queries = []
    def capture(execute, sql, ps, many, context):
        if sql.lstrip().upper().startswith("SELECT") and '"finance_obligation' in sql:
            queries.append((sql, ps))
        return execute(sql, ps, many, context)
    with connection.execute_wrapper(capture):
        fn()
    timings = []
    with connection.cursor() as cur:
        for sql, ps in queries:
            cur.execute("EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) " + sql, ps)
            payload = cur.fetchone()[0]
            plan = (json.loads(payload) if isinstance(payload, str) else payload)[0]
            timings.append({"execution_ms": round(plan["Execution Time"], 2),
                            "shared_hits": plan["Plan"].get("Shared Hit Blocks", 0)})
    return timings


def analyze_fixture_tables():
    # Only catalog statistics for this new, identity-checked synthetic database.
    # Do not change autovacuum, JIT, indexes or application/database settings.
    with connection.cursor() as cur:
        for table in ("finance_obligation", "finance_obligationevent", "finance_obligationsettlement",
                      "finance_transactionclassification", "ingestion_transaction",
                      "organizations_organization", "organizations_organizationmembership"):
            cur.execute("ANALYZE " + connection.ops.quote_name(table))


def main():
    user, org, pk = build()
    reg = lambda **q: reads.listing(user, org, params(**q))
    detail = lambda **q: reads.detail(user, org, pk, params(**q))
    expected = {"receivable": (768, "76800.00", "256.00", "76544.00"),
                "payable": (256, "25600.00", "0.00", "25600.00")}
    ids, c, pin = [], None, None
    while True:
        b = reg(limit="100", **({"cursor": c} if c else {}))
        assert {g["direction"]: (g["count"],g["face_amount"],g["settled_amount"],g["outstanding_amount"])
                for g in b["totals"]} == expected
        assert pin is None or b["meta"]["known_at"] == pin
        pin = b["meta"]["known_at"]
        ids.extend(x["id"] for x in b["items"])
        c = b["meta"].get("next_cursor")
        if c is None: break
    assert len(set(ids)) == len(ids) == 1024 and ids == sorted(ids)
    revisions, c, pin = [], None, None
    while True:
        b = detail(history_limit="25", **({"history_cursor": c} if c else {}))
        assert len(b["history"]) <= 25 and len(b["settlements"]) <= 25
        assert pin is None or b["known_at"] == pin
        pin = b["known_at"]
        revisions.extend(e["revision"] for e in b["history"])
        c = b["history_meta"].get("next_cursor")
        if c is None: break
    assert revisions == list(range(122,0,-1))
    result = {"obligations":1024,"historical_settlements":188,"active_settlements":128,
              "total_lifecycle_events":1272,"history_for_hot_item":122,"cash_postings":1,
              "register_50": samples(lambda: reg(limit="50")),
              "history_25": samples(lambda: detail(history_limit="25")),
              "query_counts_by_page_size": {n: measured(lambda: reg(limit=n))[2] for n in ("1","50","100")}}
    assert len(set(result["query_counts_by_page_size"].values())) == 1, "register N+1 by page size"
    if "--planner" in sys.argv[1:]:
        result["pre_analyze_sql"] = {"register": planner_evidence(lambda: reg(limit="50")),
                                     "history": planner_evidence(lambda: detail(history_limit="25"))}
    analyze_fixture_tables()
    result["after_analyze"] = {"register_50": samples(lambda: reg(limit="50")),
                               "history_25": samples(lambda: detail(history_limit="25"))}
    if "--planner" in sys.argv[1:]:
        result["post_analyze_sql"] = {"register": planner_evidence(lambda: reg(limit="50")),
                                      "history": planner_evidence(lambda: detail(history_limit="25"))}
    with connection.cursor() as cur:
        cur.execute("SHOW server_version"); result["postgres_version"]=cur.fetchone()[0]
    print(json.dumps(result, sort_keys=True))


if __name__ == "__main__":
    main()
