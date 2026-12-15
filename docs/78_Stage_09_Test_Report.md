# Stage 09 engineering test report

## Verified engineering acceptance — 15 December 2026

The accepted Stage 09 [PR #13](https://github.com/zeuscode-tech/finora/pull/13)
tested head `83557afe1b24c990467182456fd5b1e307d66900` in [PR run 49519038923](https://github.com/zeuscode-tech/finora/actions/runs/49519038923).
Merge commit `10723b4fef2e340c640eecd5de878ceb8fe8d9e7` independently passed
[main run 49527710679](https://github.com/zeuscode-tech/finora/actions/runs/49527710679),
with identical reviewed tree `bc53c55e56299749f34fce6d92ba44dc19bc8313`.
Both passed 19/19 jobs and 25 distinct billing browser journeys with 28 verified
screenshots. Main baseline: 612 backend, 74 frontend tests and 140 API operations
(139 implemented, account deletion still deferred); 169 cumulative browser
journeys were reported and must be checked against the test inventory for Stage 10.
[Main browser evidence](https://github.com/zeuscode-tech/finora/actions/runs/49527710679/artifacts/16872861164)
and [hosted workload](https://github.com/zeuscode-tech/finora/actions/runs/49527710679/artifacts/16872598527)
were independently checked: 20,000 synthetic events applied once, 20,000
admissions, replay without side effects, six unchanged financial table fingerprints.
This is synthetic engineering evidence, not merchant activation or a Stage 10 pass.

## Earlier checkpoints (historical, not the final verdict)

Evidence applies only to the working feature checkout before final hosted PR validation. Local Python 3.12 dependencies installed from `backend/requirements-dev.txt`; frontend dependencies installed by `npm ci`. Django system check and migration autodetector reported no model changes; database migration history could not be checked locally because PostgreSQL and Docker are absent. OpenAPI validation passed for 1.0.12, 107 paths, 136 operations; API matrix reports 135 implemented (account deletion deferred). Three local provider unit tests and seven pure state tests passed; the 71 inherited and three new billing frontend tests passed, as did frontend typecheck, lint and production build. Six PostgreSQL quota and seven billing HTTP/provider integration tests have been written but not run locally. New browser job currently covers one owner/catalog responsive smoke journey, not the required 20. The Stage 08 release self-tests pass locally after extending their exact CI inventory to the 17 inherited and two new named jobs.

Not verified: a successful full 556+ backend regression, 144 inherited browser journeys on a final head, real PostgreSQL contention, populated migration with the new published-plan SQL guard, Celery recovery, 20,000 billing/usage events, screenshots/manifest and 19/19 CI jobs. Preliminary PR run [49506710111](https://github.com/zeuscode-tech/finora/actions/runs/49506710111) on remote head `40f2513584ef97ecc41c05298e2881114f784782` completed 16/19 jobs successfully. `assistant-migration` failed because its frozen Stage 08 inventory expected exactly 17 jobs; the updated test now requires exactly those 17 plus the two billing jobs while preserving every old step. `billing-browser` failed because a legacy owner lacked the visible empty invoice history; the UI and browser assertion now cover that state. The backend ran 572 tests with one failure: an inherited OpenAPI inventory asserted 104/133/132 after the three billing operations increased the exact inventory to 107/136/135; the test now asserts the new counts while retaining route/deferred-operation checks. `billing-migration` and Compose/MinIO checks passed on that preliminary head, but the newer migration 0006 and additional tests await a fresh run. No merge or Stage 09 acceptance can follow this checkpoint alone.

Reproduction: `python backend/manage.py check`, `python backend/manage.py makemigrations --check --dry-run`, `python backend/manage.py test tests.test_billing_state tests.test_billing_provider`, `python tests/contracts/validate_contract.py`; from `frontend/`, run `npm ci`, `npm test`, `npm run typecheck`, `npm run lint`, `npm run build`. Real PostgreSQL tests require the CI service or isolated Compose environment. Do not substitute a local storage emulator for required private MinIO evidence.

### Local synthetic integration evidence (not hosted release acceptance)

- Chromium on local Next/Django/PostgreSQL/Redis: eight synthetic owner journeys ran successfully (trial, abandon review, invalid password, pending, signed queue settlement with reloaded invoice, scheduled cancellation, resumption, downgrade review). Screens were checked at 1440, 1280, 768 and 390 px during the capture steps. The test used a real browser and local services, not Compose/MinIO or a production browser matrix.
- PostgreSQL 17.12 domain workload on the integrated event/coverage changes: 20,000 actual admissions and 20,000 signed synthetic events, all replays without extra transitions or quota consumption. Exact UTC reset, tenant isolation, pre-grace/expiry boundaries and six unchanged financial table fingerprints were checked. Ledger balance stayed USD 1,019.30. Pages: 400 × 50, maximum sampled JSON page 4,600 bytes. Sequential elapsed 390.994 s; warmed medians 4.383 ms admission / 2.460 ms replay and 6.900 ms event apply / 2.714 ms event replay. This measures synchronous domain operations in a disposable fixture, not HTTP throughput, Celery backlog throughput, production SLA or hosted CI on the final commit.
- Do not use these measurements as a substitute for the complete 20-journey browser matrix, real Compose integration, recovery drills or exact-SHA release proof.

### Acceptance candidate after 4c4b0d8

This section supersedes the preliminary test counts above; earlier results remain historical only. The former assistant migration failure ran its Stage 08 exact-schema oracle against Stage 09 migrations. The workflow now keeps the original oracle unchanged on the accepted Stage 08 tree, then separately compares all populated historical tables, rows, constraints, triggers and indexes against changes from the exact Stage 09 worktree. The billing migration additionally tests reverse/reapply before new evidence and refusal before any populated rollback.

The dedicated suites add PostgreSQL process-kill recovery and stale-lease fencing, invoice/tenant reconciliation, concurrent quota/whole-import checks and a fixed 25-journey Chromium inventory. Hosted billing-migration enqueues and processes the full 20,000 synthetic deliveries and replays them, comparing the financial ledger before/after. The workload and browser manifests bind SHA/tree/run/attempt; no local calculation or earlier Actions run certifies an untested revision. See the draft PR for actual hosted conclusions and original artifacts.

Local integrated acceptance evidence: 57 targeted tests passed on PostgreSQL 17 (including worker process-kill, lease expiry, duplicate protection, invoice guards and import rollback); the dedicated Stage 09 fixture passed empty reverse/reapply and populated refusal. All 25 billing browser journeys ran with actual Chromium, PostgreSQL, Redis-backed Celery, Next and Mailpit; 28 distinct PNGs decoded successfully at 390 / 768 / 1280 / 1440 px. This was a local runner without Compose/MinIO, not the exact Actions artifact. The complete queued workload also passed locally in 366.572 s against the earlier service/queue candidate: 20,000 queue deliveries (one application each), 20,000 admissions, no duplicate effects on replay, 400 bounded pages and unchanged ledger. Hosted workload must reproduce the exact oracle against the current tree.
