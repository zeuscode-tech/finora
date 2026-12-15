"""Offline assistant load/financial-invariance probe. Never run against an existing customer DB.

Default: create an empty, fixed-name loopback DB, migrate, and reuse the real
Stage 06 20,000-posting fixture. --banking-readback: only the synthetic DB just
built by stage_07_banking.py. No full-ledger export, external AI, or dropping
a database. HTTP uses CSRF/session; worker timings invoke the real task body
in-process (broker delivery and real worker loss are separate browser gates).
"""
import base64
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from dataclasses import dataclass
import functools
import hashlib
import http.client
import json
import logging
import os
from pathlib import Path
import resource
import secrets
from statistics import median
import sys
import tempfile
from threading import Barrier, local
from time import perf_counter
import traceback
from unittest.mock import patch
from urllib.parse import urlparse
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[2]
HOSTS = {"127.0.0.1", "::1", "localhost"}
BANK = sys.argv[1:] == ["--banking-readback"]
DB = "finora_banking_benchmark_test" if BANK else "finora_assistant_benchmark_test"


def guard():
    if (sys.argv[1:] not in ([], ["--banking-readback"]) or sys.flags.optimize or
        os.getenv("FINORA_DISPOSABLE_ASSISTANT_TEST") != "1" or
        os.getenv("DJANGO_SETTINGS_MODULE") != "config.settings.ci" or
        os.getenv("POSTGRES_DB") != DB or os.getenv("POSTGRES_HOST") not in HOSTS or
        os.getenv("POSTGRES_USER") != "finora" or
        urlparse(os.getenv("REDIS_URL", "")).hostname not in HOSTS or
        os.getenv("FINORA_ASSISTANT_MODE", "deterministic") != "deterministic" or
        os.getenv("FINORA_ASSISTANT_NETWORK_PERMITTED", "0") not in ("", "0") or
        os.getenv("FINORA_BANK_MODE", "disabled") not in ("disabled", "synthetic_test")):
        raise SystemExit("Requires designated loopback disposable DB/Redis, asserts, CI and local-only assistant.")


guard()
logging.disable(logging.CRITICAL)  # never log request paths, SQL values or real service responses
sys.path.insert(0, str(ROOT / "backend"))
import django
django.setup()
import psycopg
from psycopg import sql
from django.apps import apps
from django.core.management import call_command
from django.core.serializers.json import DjangoJSONEncoder
from django.db import close_old_connections, connection, connections, transaction
from django.db.models import Sum
from django.test import Client
from django.utils import timezone

from apps.assistant import engine, evidence, tasks
from apps.assistant.intents import BY_ID
from apps.assistant.models import AssistantJob, AssistantThread
from apps.identity.models import User
from apps.ingestion.models import Transaction as Posting
from apps.integration.event_models import ProviderEvent, ProviderIdentity, ReviewDecision
from apps.organizations.models import Organization, OrganizationMembership
from stage_06_population import PERIOD, populate


def check(ok, label):
    if not ok:
        raise ValueError(label)


def prepare():
    cfg = connection.settings_dict
    check(connection.vendor == "postgresql" and cfg["NAME"] == DB and cfg["USER"] == "finora"
          and cfg["HOST"] in HOSTS, "Database scope")
    with psycopg.connect(dbname="postgres", host=cfg["HOST"], port=cfg["PORT"], user=cfg["USER"],
                         password=cfg["PASSWORD"], autocommit=True) as admin:
        check(admin.execute("SELECT current_setting('log_min_error_statement'),current_setting('log_statement'),"
              "current_setting('log_parameter_max_length_on_error')").fetchone() == ("panic","none","0"),
              "Unsafe disposable database logging")
        if not BANK:
            # This deliberately errors on pre-existing names, never reuse/reset/drop.
            admin.execute(sql.SQL("CREATE DATABASE {} TEMPLATE template0").format(sql.Identifier(DB)))
    with connection.cursor() as cur:
        cur.execute("SELECT current_database(),current_schema()")
        check(cur.fetchone() == (DB, "public"), "Unexpected schema")
    if not BANK:
        check(not connection.introspection.table_names(), "Nonempty schema")
        call_command("migrate", interactive=False, verbosity=0)
        call_command("seed_currencies", verbosity=0)
    else:
        check(not AssistantThread.objects.exists(), "Bank readback must be the first Stage 08 workload on Stage 07 fixture")


def ledger_state():
    """A row's PostgreSQL transaction version changes on update. No data values/keys read."""
    labels = {"accounts", "finance", "ingestion", "integration", "organizations", "reporting", "fx", "billing"}
    result = {}
    with connection.cursor() as cur:
        for model in apps.get_models():
            m = model._meta
            if m.app_label not in labels and m.label_lower != "audit.auditlog":
                continue
            # Assistant operational audit is allowed, not financial audit changes.
            audit = sql.SQL(" WHERE NOT action LIKE 'assistant.%%'") if m.label_lower == "audit.auditlog" else sql.SQL("")
            cur.execute(sql.SQL("SELECT count(*),md5(coalesce(string_agg(md5({}::text || ':' || xmin::text),'' "
                        "ORDER BY {}),'')) FROM {}{}").format(
                sql.Identifier(m.pk.column), sql.Identifier(m.pk.column), sql.Identifier(m.db_table), audit))
            result[m.label_lower] = cur.fetchone()
    check(len(result) >= 45, "Insufficient historical tables compared")
    return result


def json_size(value):
    return len(json.dumps(value, cls=DjangoJSONEncoder, ensure_ascii=False, allow_nan=False,
                          separators=(",", ":")).encode())


def session(user):
    c = Client(enforce_csrf_checks=True, HTTP_HOST="localhost")
    c.force_login(user)
    check(c.get("/api/v1/auth/csrf").status_code == 200, "Session/CSRF")
    return c


def post(c, url, body):
    return c.post(url, body, content_type="application/json", HTTP_X_CSRFTOKEN=c.cookies["csrftoken"].value,
                  HTTP_IDEMPOTENCY_KEY=str(uuid4()))


def thread(c, org):
    url = f"/api/v1/organizations/{org.pk}/assistant/threads"
    response = post(c, url, {})
    check(response.status_code == 201, "Create private thread")
    return f"{url}/{response.json()['id']}/turns"


def body(intent, scope):
    return {"question": BY_ID[intent].prompt, "guided_intent": intent, "scope": scope}


def timed(func):
    sql_count = 0
    scans = 0
    ack = None
    holds = []
    waits = []
    def wrap(run, query, params, many, ctx):
        nonlocal sql_count, scans, ack
        sql_count += 1
        scans += any(token in query for token in ('"ingestion_transaction"', '"finance_transactionclassification"',
                                                  '"fx_exchangeratesnapshot"'))
        started = perf_counter()
        result = run(query, params, many, ctx)
        if ack is None and "organizations_organization" in query and "FOR UPDATE" in query:
            ack = perf_counter()
            waits.append((ack-started)*1000)
            def committed():
                nonlocal ack
                if ack is not None:
                    holds.append((perf_counter()-ack)*1000)
                    ack = None
            transaction.on_commit(committed)
        return result
    started = perf_counter()
    with connection.execute_wrapper(wrap):
        result = func()
    now = perf_counter()
    if ack is not None:
        # A rolled-back quota request has no on_commit callback. Bound by return.
        holds.append((now-ack)*1000)
    rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / (1024**(2 if sys.platform == "darwin" else 1))
    return result, {"ms": round((now-started)*1000, 2), "sql": sql_count, "ledger_statements": scans,
                    "org_lock_acquire_max_ms": round(max(waits, default=0), 2),
                    "org_lock_ack_to_commit_or_return_upper_ms": round(max(holds, default=0), 2),
                    "process_peak_mib": round(rss, 2)}


def series(samples):
    return {"n": len(samples), "p50_ms": round(median(x["ms"] for x in samples), 2),
            "max_ms": max(x["ms"] for x in samples), "min_sql": min(x["sql"] for x in samples),
            "max_sql": max(x["sql"] for x in samples), "max_lock_upper_ms":
            max(x["org_lock_ack_to_commit_or_return_upper_ms"] for x in samples),
            "process_peak_mib": max(x["process_peak_mib"] for x in samples)}


PROFILE = local()


def profiled(f, name):
    """Time the unmodified implementation while executing a real job, per thread."""
    @functools.wraps(f)
    def run(*args, **kwargs):
        v, cost = timed(lambda: f(*args, **kwargs))
        cost["bytes"] = json_size(v)
        PROFILE.current[name] = cost
        return v
    return run


@dataclass
class Actor:
    client: Client
    org: Organization
    url: str


def process(a, turn, expect):
    PROFILE.current = {}
    job = AssistantJob.objects.get(organization=a.org, turn_id=turn["id"])
    result, measures = timed(lambda: tasks.process_assistant_job(str(a.org.pk), str(job.pk)))
    path = a.url + "/" + turn["id"]
    r, read = timed(lambda: a.client.get(path))
    check(r.status_code == 200, "Read turn")
    dto = r.json()
    check(dto["state"] == "ready" and dto["mode"] == "deterministic" and dto["answer"] is not None,
          "Worker did not finish local evidence")
    answer = dto["answer"]
    check(answer["scope"]["organization_id"] == str(a.org.pk) and 0 < len(answer["facts"]) <= 50,
          "Missing or mis-scoped facts")
    for metric, unit, expected in expect:
        matching = [f for f in answer["facts"] if f["metric"] == metric and f["unit"] == unit]
        check(len(matching) == 1 and matching[0]["value"] == expected, "Literal aggregate mismatch: " + metric)
    check(set(PROFILE.current) == {"evidence", "render"}, "Both real worker phases required")
    render = PROFILE.current["render"]
    check(render["sql"] == 0, "Local wording triggered SQL")
    job.refresh_from_db()
    check(not job.external_reserved and job.reserved_tokens == job.reserved_microusd == 0
          and job.input_tokens is None and job.output_tokens is None,
          "Unapproved external activity/usage")
    response_size = len(r.content)
    ref, citation = timed(lambda: a.client.get(path + "/evidence", {"handle": answer["facts"][0]["handle"]}))
    check(ref.status_code == 200 and ref.json()["total"] == 1, "Actor citation validation")
    check(citation["ledger_statements"] == 0, "Current citation rescanned full posting facts")
    report = {"worker": measures, **PROFILE.current, "read": read, "citation": citation,
              "response_bytes": response_size, "source_response_bytes": len(ref.content),
              "fact_count": len(answer["facts"]), "validated_source_count": ref.json()["total"]}
    return path, report


def one(a, request, expect):
    started = perf_counter()
    r, enqueue = timed(lambda: post(a.client, a.url, request))
    check(r.status_code == 202 and r.json()["state"] == "queued", "Queue must accept asynchronously")
    path, report = process(a, r.json(), expect)
    report["queue"] = enqueue
    report["request_through_first_citation_ms"] = round((perf_counter()-started)*1000, 2)
    return path, report
def concurrent(people, expects, request):
    gate = Barrier(len(people))
    def submit(a):
        close_old_connections()
        try:
            gate.wait(timeout=25)
            r, cost = timed(lambda: post(a.client, a.url, request))
            check(r.status_code in (202, 429), "Unexpected concurrent submission status")
            return a, (r.json() if r.status_code == 202 else None), cost
        finally:
            connections.close_all()
    with ThreadPoolExecutor(max_workers=len(people)) as ex:
        rows = list(ex.map(submit, people))
    accepted = Counter(a.org.pk for a, result, _ in rows if result is not None)
    check(len(accepted) == 2 and sorted(accepted.values()) == [4, 4], "Concurrent org caps not enforced")
    for a, r, _ in rows:
        if r is None:
            outstanding = AssistantJob.objects.filter(organization=a.org, thread_id=a.url.split("/")[-2])
            check(not outstanding.exists(), "Throttled input acquired a job")
    def execute(row):
        a, result, _ = row
        close_old_connections()
        try:
            return a, *process(a, result, expects[a.org.pk])
        finally:
            connections.close_all()
    # Interleave both tenants and use two independent real DB sessions.
    pending = sorted((x for x in rows if x[1] is not None), key=lambda x: people.index(x[0]))
    began = perf_counter()
    with ThreadPoolExecutor(max_workers=2) as ex:
        completed = list(ex.map(execute, pending))
    checks = 0
    for a, path, report in completed:
        for peer in (next(p for p in people if p.org.pk != a.org.pk),
                     next(p for p in people if p is not a and p.org.pk == a.org.pk)):
            for target in (path, path + "/evidence"):
                denied = peer.client.get(target)
                check(denied.status_code == 404 and b'"facts"' not in denied.content, "Private answer/source crossing")
                checks += 1
    return {"simultaneous_requests": len(people), "orgs": len(accepted), "accepted_per_org": sorted(accepted.values()),
            "throttled": len(people)-len(completed), "denial_checks": checks,
            "submit": series([row[2] for row in rows]), "worker": series([row[2]["worker"] for row in completed]),
            "concurrent_real_worker_slots": 2, "drain_seconds": round(perf_counter()-began, 3)}


def report_mode():
    primary, org, _ = populate()
    neighbor = User.objects.get(email="report-neighbor@example.test")
    org2 = Organization.objects.get(name="Synthetic neighbor")
    scale = json.loads((ROOT / "tests/fixtures/stage-06-report-oracle.json").read_text())["scale"]
    check(Posting.objects.filter(organization=org).count() == scale["period_postings"] == 20000 and
          Posting.objects.filter(organization=org2).count() == scale["foreign_tenant"] == 64, "Exact population")
    people = []
    for i in range(5):
        for j, target in enumerate((org, org2)):
            user = User.objects.create_user(f"assistant-benchmark-{j}-{i}@example.test", verified_at=timezone.now())
            OrganizationMembership.objects.create(organization=target, user=user, role="viewer")
            c = session(user)
            people.append(Actor(c, target, thread(c, target)))
    primary_c = session(primary)
    lead = Actor(primary_c, org, thread(primary_c, org))
    c2 = session(neighbor)
    second = Actor(c2, org2, thread(c2, org2))
    before = ledger_state()
    expect = {org.pk: [("closing", c, scale[c]["closing"]) for c in ("USD", "EUR")],
              org2.pk: [("closing", "USD", "63936.00")]}  # 64 known foreign postings of USD 999
    request = body("cash_position", PERIOD)
    series_rows = []
    for _ in range(4):
        _, single = one(lead, request, expect[org.pk])
        series_rows.append(single)
    op = scale["operating_known"]
    _, operating = one(lead, body("operating_performance", dict(PERIOD, display="base_flow")),
                       [(k, "USD", op[k]) for k in ("revenue", "expense", "surplus")] +
                       [("margin_percent", "percent", None)])
    _, flows = one(lead, body("cash_flow", dict(PERIOD, display="base_flow")),
                   [(k, "USD", scale["base_flow"][k]) for k in ("inflows", "outflows", "net")])
    # The actor cap is tested independently of the simultaneous five-actors-per-org cap.
    r = post(second.client, second.url, request)
    check(r.status_code == 202, "Neighbor accept")
    duplicate_actor = post(second.client, second.url, request)
    check(duplicate_actor.status_code == 429, "One-active-turn-per-actor cap")
    process(second, r.json(), expect[org2.pk])
    distribution = concurrent(people, expect, request)
    check(before == ledger_state(), "Historical rows/revisions changed while asking questions")
    return {"workload": "stage06-exact-20000-approved-postings", "financial_rows": 20000, "neighbor_postings": 64,
            "historical_tables_unchanged": len(before), "first_after_seed_not_os_cold": series_rows[0],
            "warm": {k: series([v[k] for v in series_rows[1:]]) for k in ("queue", "worker", "evidence", "render", "read", "citation")},
            "warm_max_catalog_bytes": max(x["evidence"]["bytes"] for x in series_rows[1:]),
            "warm_max_answer_response_bytes": max(x["response_bytes"] for x in series_rows[1:]),
            "warm_envelope_to_first_citation_p50_ms": round(median(x["request_through_first_citation_ms"] for x in series_rows[1:]),2),
            "warm_envelope_to_first_citation_max_ms": max(x["request_through_first_citation_ms"] for x in series_rows[1:]),
            "historical_base_flow": flows, "operating_known": operating, "ten_simultaneous": distribution}


def banking_mode():
    # Verify this is the precise Stage 07 workload independently of the assistant.
    u = User.objects.get(email="bank-scale-primary@example.test")
    org = Organization.objects.get(name="Synthetic banking primary")
    o2 = Organization.objects.get(name="Synthetic banking neighbor")
    u2 = User.objects.get(email="bank-scale-neighbor@example.test")
    check(OrganizationMembership.objects.filter(organization=org, user=u, role="owner", state="active").exists(),
          "Missing known synthetic primary membership")
    e = ProviderEvent.objects.filter(organization=org)
    ids = ProviderIdentity.objects.filter(organization=org).count()
    posting = Posting.objects.filter(organization=org)
    check(e.filter(description__startswith="Synthetic workload ").count() == 20000
          and ids >= 20000 and posting.count() == 100 and posting.aggregate(value=Sum("amount"))["value"] == 100
          and ReviewDecision.objects.filter(organization=org, action="exclude").count() == 2
          and not Posting.objects.filter(organization=o2).exists(), "Incomplete inherited banking fixture")
    c, c2 = session(u), session(u2)
    a, b = Actor(c, org, thread(c, org)), Actor(c2, o2, thread(c2, o2))
    before = ledger_state()
    req = body("banking_status", {})
    expected = [("bank.approved_original_postings", "count", "100"), ("bank.sources.identities", "count", str(ids)),
                ("bank.review.exclude", "count", "2")]
    _, cold = one(a, req, expected)
    warm = [one(a, req, expected)[1] for _ in range(3)]
    neighbor = ProviderIdentity.objects.filter(organization=o2).count()
    _, other = one(b, req, [("bank.approved_original_postings", "count", "0"), ("bank.sources.identities", "count", str(neighbor))])
    check(before == ledger_state(), "Bank event, consent, financial or report rows changed")
    return {"workload": "same-database-after-unmodified-stage07-20000-event-benchmark", "primary_benchmark_events": 20000,
            "including_separate_seed_identities": ids, "approved_originals": 100, "explicit_exclusions": 2,
            "neighbor_approved_originals": 0, "historical_tables_unchanged": len(before), "first_after_prior_rehearsal": cold,
            "warm_worker": series([r["worker"] for r in warm]), "warm_evidence": series([r["evidence"] for r in warm]),
            "neighbor": other}


def main():
    guard()
    def key():
        return base64.b64encode(secrets.token_bytes(32)).decode("ascii")
    external_attempts = []
    def block_https(*args, **kwargs):
        external_attempts.append(1)
        raise RuntimeError("No HTTPS or external inference during the offline benchmark")
    with tempfile.TemporaryDirectory(prefix="finora-assistant-synthetic-") as temp, ExitStack() as stack:
        # Test-only keyring exists just for this process and the dedicated DB rows it creates.
        ring = Path(temp) / "assistant.json"
        with os.fdopen(os.open(ring, os.O_WRONLY | os.O_EXCL | os.O_CREAT, 0o600), "w") as f:
            json.dump({"active": "v1", "keys": {"v1": key()}, "lookup": key()}, f)
        overrides = {"FINORA_ASSISTANT_KEYRING_FILE": str(ring), "FINORA_ASSISTANT_MODE":"deterministic"}
        if not BANK:
            overrides["FINORA_STATEMENT_KEY"] = key()
        stack.enter_context(patch.dict(os.environ, overrides))
        stack.enter_context(patch.object(http.client.HTTPSConnection, "connect", block_https))
        stack.enter_context(patch.object(evidence, "build_catalog", profiled(evidence.build_catalog, "evidence")))
        stack.enter_context(patch.object(engine, "render", profiled(engine.render, "render")))
        prepare()
        summary = banking_mode() if BANK else report_mode()
        check(not external_attempts and not AssistantJob.objects.filter(external_reserved=True).exists(),
              "Network attempt/reservation in local-only test")
        print(json.dumps(dict(summary, python=sys.version.split()[0], postgresql=connection.pg_version,
                             external_http_attempts=len(external_attempts), external_requests_sent=0, external_request_bytes=0,
                             reserved_external_tokens=0, reserved_external_microusd=0,
                             actual_external_model_latency_ms=None, actual_provider_bill=None,
                             interpretation="Synthetic CI process measurements, not live inference, network transit or production SLA."),
                         sort_keys=True))


if __name__ == "__main__":
    try:
        main()
    except Exception as err:
        # CI prints only exception class, an allowlisted source filename and line numbers, not SQL, payload or identities.
        frames = [f.lineno for f in traceback.extract_tb(err.__traceback__) if Path(f.filename).name == Path(__file__).name]
        raise SystemExit(f"Stage 08 workload failed: {type(err).__name__}; benchmark lines {frames}") from None
