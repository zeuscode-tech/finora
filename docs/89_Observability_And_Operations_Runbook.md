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
