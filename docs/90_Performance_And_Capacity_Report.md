# Stage 10 performance acceptance

Keep the existing full-replay workloads and their exact hosted jobs; none can
be replaced with the bounded concurrent probe. Baseline Stage 09 evidence is
[run 49527710679](https://github.com/zeuscode-tech/finora/actions/runs/49527710679).
Reconciliation reads 25,001 positions/501 pages; reporting reads 20,033 positions
across 401 pages and decodes real CSV and PDF; bank processes 20,000 identities
and 100 accepted originals; assistant measures frozen readback and admissions;
billing settles 20,000 synthetic deliveries and 20,000 admissions plus replays.
The separately published baseline billing workload charged no card and changed
none of the six checked customer-financial fingerprints.

The opt-in release probe in `backend/tests/test_stage10_reliability.py` runs
four independently authenticated HTTP clients concurrently against a disposable
PostgreSQL-backed Django live server. Each creates a native account, reads it
12 times, verifies 12 expected 404 responses in another workspace and requests
three real cash-flow reports. The 124-request summary includes 12 login/CSRF
setup requests, four account writes, 48 authorized reads, 48 expected denials and
12 reports. This intentionally small dataset stresses tenant/authorization
correctness under concurrent activity, not statement parsing throughput or
export/assistant queue saturation. It measures local HTTP end-to-end using a
monotonic clock and reports count, nearest-rank p50, p95 and maximum per
operation; for four-write/four-login groups p95 is effectively the maximum.
The timeout of 20 seconds per request is a bounded engineering guard, not an
SLA. The synthetic fixture has no warm-up; earlier and later operations are
mixed and no cold/warm speedup is asserted.

Local synthetic checkpoint: on disposable PostgreSQL 16.2 and Redis 6.2.14, all three focused operations tests passed in 12.440 s. The concurrent probe issued 124 HTTP requests including all 48 expected cross-tenant denials. Measured local p95: reads 69.41 ms, reports 191.53 ms, writes 99.24 ms. These are not hosted results or engineering capacity targets.

Runner evidence is the `FINORA_RELEASE_CONCURRENT` record from the exact
candidate and resulting main runs; no numerical Stage 10 result is claimed in
advance. The probe does not yet measure worker queue drain, DB lock times,
connection/lane saturation, CPU/RSS or large-file mixed workloads, and does not
prove production capacity. Existing large workload and release environments
must be identified separately in acceptance.
