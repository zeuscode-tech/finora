# Stage 10 operations and reliability

## Operator checks

From the trusted backend runtime, with its normal configuration and network,
run `PYTHONPATH=backend python tests/release/operations/collect.py`. Do not
publish this command through an HTTP endpoint. Exit 2 means one or more fixed
alert names require triage; it is not an external page. The output has no
tenant/object identifiers, payloads, raw errors, DSNs, credentials, or key
values. It gives database, Redis cache, private bucket and import-key probe
latency and availability, active queue depth, oldest age, maximum attempt and
expired leases for five queue types. Queue age is from enqueue, not execution
time. The private bucket check is a read-only credential probe, not proof of
encrypted object roundtrip. Thresholds 100 pending jobs or 300 seconds are
initial engineering defaults, not an SLA. The command is not a long-running
collector; use a trusted periodic scheduler once an operator is assigned.

| Signal | First safe action |
| --- | --- |
| Database unavailable | Stop enqueue/deploy activity; verify the intended database and readiness from the private network. Keep the database authoritative. Never reset rows or force a downgrade. |
| Redis/cache unavailable | Treat dependent writes and dispatch as degraded. Check Redis/worker/Beat from the private runtime; avoid guessing whether a job completed. |
| Object store or key unavailable | Suspend workers that publish or consume those objects; verify approved key versions and storage readiness. Never regenerate a key to make historic encrypted objects readable. |
| Queue backlog or expired lease | First identify affected queue and exact image/checkout. Inspect aggregate status and existing audit entries through operator-authorized tools. Restore dependencies and restart regular workers; let Beat use the queue-specific recovery path. Do not manually set success or steal a still-active lease. |
| Suspected account compromise | Revoke relevant sessions and memberships through supported controls, preserve protected audit history, then inspect pending work and its final authorization check. |
| Provider outage or lost scope | Keep production provider modes disabled. Never enable a connection merely to clear a queue or infer a successful charge from a redirect. |

Inspect one scheduler, supported deployment settings, private dependency health,
migrations, and clean queue baselines on day one. Daily: inspect aggregate
health, queue backlog, failure classes, and newest verified backup evidence.
Weekly: rehearse restore and key retrieval on disposable infrastructure, review
access grants, and verify retention handling. Before a new release: examine
prior migration evidence and take a verified recoverable backup. Follow the
deployment and backup runbooks for rollback/restore; use a reviewed forward fix
if a downgrade would lose historical state. Operator, security reviewer and
backup/key custodian are separate roles; actual people remain to be assigned.

## Independent verification and gaps

Run the opt-in test module on disposable PostgreSQL and localhost Redis:
`cd backend && DJANGO_SETTINGS_MODULE=config.settings.ci FINORA_STAGE10_REDIS_DRILL=1 python manage.py test tests.test_stage10_reliability --noinput`.
It contains a synthetic dependency-fault redaction check and a billing drill
that kills a real prefork worker process group after an uncommitted projection,
waits for actual lease expiry and submits the ordinary Beat task through Redis
to a replacement worker. The drill does not run a separate periodic Beat daemon.
The injected short billing lease is test-only. The existing Stage 09 billing
tests further exercise stale lease token rejection and replay.

The other import/export/bank/assistant process-kill matrix, live dependency
outages, scheduler recovery, process-wide continuous latency/error metrics,
backup freshness and source gaps are still separate evidence obligations.
The redaction check injects faults at the probe boundary; it does not claim a
real Redis/MinIO outage or an external delivered alert.

### Report/export process-loss drill

Run `cd backend && DJANGO_SETTINGS_MODULE=config.settings.ci FINORA_STAGE10_EXPORT_DRILL=1 python manage.py test tests.test_stage10_reliability_report --noinput`
with disposable PostgreSQL, localhost Redis and a pre-created private S3 bucket
on a loopback-only listener using isolated `FINORA_STATEMENT_*` credentials.
Never point the drill at an existing environment; the harness rejects non-local
object or broker endpoints. Its test-only lease is ten seconds, distinct from
the normal five-minute report lease and the billing lease.

The drill requests a sealed snapshot and CSV export using actual HTTP handlers.
It waits for the first Redis-backed prefork worker to upload and authenticate
the encrypted object and kills the process group before publication. A second
worker receives the ordinary recovery sweep through Redis after the elapsed
lease, publishes exactly one new reservation and serves an authenticated
download with the original digest and expected literal financial row.
The old fence cannot publish and its object remains authenticated but
unattached. The drill removes only its two explicitly reserved fixture
objects during cleanup; this does not demonstrate time-based orphan cleanup.
The opt-in emits only a small fixed outcome record for evidence collection.
The Redis task simulates Beat's periodic dispatch; a running Beat daemon is
still a distinct test obligation.

Pre-integration evidence: one execution passed in 13.134 seconds against local
PostgreSQL 16.2, Redis 6.2.14, real Celery prefork workers and a disposable HTTP
S3 transport stand-in. The application used its actual encryption and artifact
checks on both attempts. That transport does not verify provider authentication
or MinIO deployment; rerun the same test with real private MinIO in hosted CI.

### Controlled Redis connectivity loss

The release-hardening job also runs `tests.test_stage10_redis_outage` against
the disposable CI services. It stops a private loopback transport, not the
Redis server or a shared proxy. An observed local run checked safe 503s on
login and password reset, no new session/token/email on failure, unchanged
read access for an existing session, and successful recovery of both
operations after reconnect. This does not measure Redis restart durability.
