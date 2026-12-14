# Stage 05.6 verification record

**Authority and limits.** [Stage 05.5 exact baseline](https://github.com/zeuscode-tech/finora/commit/865141ebf89db1ea69b9ebe3a3428f58aeb516b3), [separate push CI: 9/9](https://github.com/zeuscode-tech/finora/actions/runs/48999061125): 181 backend, 16 frontend unit, 62 browser journeys (8 foundation + 8 accounts + 9 transactions + 13 relationships + 11 FX + 13 imports); OpenAPI 1.0.6 / 61 paths. These are [baseline records](48_Stage_05_5_Test_Report.md), not test results on 05.6. The release handoff must give the final 05.6 PR head, merge SHA, and its distinct push run. Without both checked revisions there is **no main acceptance**. The [workflow history](https://github.com/zeuscode-tech/finora/actions/workflows/foundation.yml) is an index, not evidence that a particular SHA passed.

## Published code-candidate checks

[PR #8](https://github.com/zeuscode-tech/finora/pull/8), feature head [`da63abc2579a46e2393c84b26627b129384abc09`](https://github.com/zeuscode-tech/finora/commit/da63abc2579a46e2393c84b26627b129384abc09). [Actions run 49219404284, attempt 1](https://github.com/zeuscode-tech/finora/actions/runs/49219404284) was a **pull_request** event. It tested checkout `c28eca89872a711f51a9848bb02efe7cd23abbf4`, GitHub's temporary merge of baseline `865141eb` and this head. Both the checkout and feature head resolve to the same tree: `d822727c84c29572d4181ad8e63f7505d9f0fa39`. This was not the eventual merge into main.

| Job | Exact job log and observed result |
|---|---|
| [backend](https://github.com/zeuscode-tech/finora/actions/runs/49219404284/job/151417309824) | Success. Django **229/229**, 0 failures or skips, 124.113 s. System check, no migration drift, all five disposable upgrade exercises and OpenAPI 3.1 / API 1.0.7 (61 paths) passed. |
| [frontend](https://github.com/zeuscode-tech/finora/actions/runs/49219404284/job/151417310295) | Success. Lint, typecheck, **20/20** unit tests (0 failed/skipped/cancelled), Next.js 16.4.5 production build. |
| [compose-smoke](https://github.com/zeuscode-tech/finora/actions/runs/49219404284/job/151417310123) | Success. HTTP/Mailpit and Chromium smoke; **8** foundation journeys. |
| [financial-browser](https://github.com/zeuscode-tech/finora/actions/runs/49219404284/job/151417310231) | Success. **8** account journeys. |
| [transaction-browser](https://github.com/zeuscode-tech/finora/actions/runs/49219404284/job/151417310153) | Success. **9** signed transaction/classification journeys. |
| [relationship-browser](https://github.com/zeuscode-tech/finora/actions/runs/49219404284/job/151417310226) | Success. **13** transfer/refund/loan journeys. |
| [fx-browser](https://github.com/zeuscode-tech/finora/actions/runs/49219404284/job/151417310021) | Success. **11** FX evidence and correction journeys. |
| [import-browser](https://github.com/zeuscode-tech/finora/actions/runs/49219404284/job/151417310078) | Success. **13** statement journeys, including interrupted worker recovery; real private object smoke passed. |
| [obligation-browser](https://github.com/zeuscode-tech/finora/actions/runs/49219404284/job/151417310560) | Success. **12** named journeys, including stale decisions, role revocation, and whole-batch rollback blocked at execution then recovered after explicit releases. Real private object smoke passed. |
| [security](https://github.com/zeuscode-tech/finora/actions/runs/49219404284/job/151417310186) | Success. Redacted Gitleaks history scan: no leaks found. Production npm audit: 0 vulnerabilities reported; pip-audit: no known vulnerabilities. These checks are not a general security guarantee. |

**10/10 jobs.** All **74 named browser journeys** completed (62 inherited + 12 new; smoke probes are not counted as extra journeys). The independent numerical/HTTP suites discussed below are already part of the backend total; do not add them to 229.

### Responsive and private storage evidence

The owner reviewed **32 rendered frames**, with no critical visual findings. The [candidate's CI artifact](https://github.com/zeuscode-tech/finora/actions/runs/49219404284/artifacts/16719683566) was also downloaded and inspected: 32 PNGs plus one run manifest; create, denied, detail, history, partial review, register, release and stale states each have 1440, 1280, 768 and 390 px PNGs. The manifest identifies the PR head, tested checkout and successful stack/migration/storage/browser/test/evidence steps. ZIP SHA-256: `6de0170d8759ba330a0924c617915a4445c926dd502c6cf9eb9d5a915af0c0be`, 3,850,986 bytes. Keyboard/focus and overflow checks are in the browser journeys, not inferred from image dimensions. Direct live Figma inspection remained unavailable; the owner confirmed six 1440×900 desktop nodes and no separate obligations-mobile frames. Neither the visual sign-off nor the browser asserts full WCAG conformance.

The earlier local browser used the real Django/Next/Celery stack with a private rclone S3-compatible service: authenticated access worked and its unsigned read returned **400**. That is **not** the MinIO acceptance result. In CI the isolated [Compose storage service](../compose.yaml) builds the [source-pinned MinIO image](../infrastructure/docker/statement-store.Dockerfile), tag `RELEASE.2025-10-15T17-29-55Z`, verified source commit `9e49d5e7a648f00e26f2246f4dc28e6b07f8c84a`. Both import and obligations job logs record a successful authenticated encrypted round-trip and denied unsigned read; the [smoke assertion](../backend/apps/ingestion/storage_smoke.py) requires precisely **HTTP 403**. No production bucket, live FX provider or payment service was exercised.

## Database migration: locally executed

Linux x86_64, separate disposable cluster; PostgreSQL **17.2**, Redis **7.4.7**, CPython **3.12.16**. Base `865141eb`. First pass: financial domain `ff1b7be`, dependency layer `1532fab`. Repeated on final-domain pin `05b0f9b4` (durable HTTP key and event binding), dependencies `0fc811e`, HTTP contract `fa8e1ab`. Both runs of all five chained migration scripts (05.2–05.6), Django system check and model drift check passed. A separate earlier fixture-generation run on PostgreSQL 16.16/Redis 7.4.7 also passed; it does not replace PostgreSQL 17.

The [05.6 migration check](../tests/migrations/stage_05_6_upgrade.py) runs the released 05.5 backend, from its exact Git tree, in a separate process. Two imports post two owned movements; a third row references the first movement without owning it. The fixture retains opening stock, observation, original signed movement/source, classification revisions, active transfer, refund, loan, superseding manual FX and normalized statement evidence. All columns of **16 pre-existing financial/import tables** are compared across upgrade, empty reverse and reapply, not just record counts. Creating a real 05.6 commitment makes reversal refuse, leaving its event, original data, installed migration set **and PostgreSQL trigger definitions** unchanged. This is not a recovery drill on customer data. Object transport and broker dispatch are local doubles for old fixture seeding only; this exercise does not claim a running MinIO/Celery/browser.

Use an explicitly empty disposable PostgreSQL database named `finora_test` on loopback (`POSTGRES_HOST=127.0.0.1`, `localhost` or `::1`), `DJANGO_SETTINGS_MODULE=config.settings.ci`, Redis and the dev requirements; complete Git checkout must include `865141ebf89db1ea69b9ebe3a3428f58aeb516b3`. Do **not** run migration fixtures against working data:

```sh
export FINORA_DISPOSABLE_MIGRATION_TEST=1
for n in 2 3 4 5 6; do
  python "tests/migrations/stage_05_${n}_upgrade.py" || exit 1
done
python backend/manage.py check
python backend/manage.py makemigrations --check --dry-run
```

## Independent numerical, lifecycle and permission evidence

The [literal A–H JSON](../tests/fixtures/stage-05-6-obligation-oracle.json), SHA-256 `e3e7ed50d3105a45a8614ef4f985c07304265f54cc85c8d6fc71f580e4c2ced7`, was fixed independently before running the software. On real PostgreSQL 17.2/Redis 7.4.7, [18 oracle cases](../backend/tests/test_obligation_oracle.py) passed with 0 failures or skips in 25.106 s (combined local tree at `1f6a18895f45ace4a465c15a5cef92636e611f87`; QA source `d813537`, domain `05b0f9b`, dependencies `0fc811e`, API `fa8e1ab`). A separate repeat of the earlier 13 oracle cases also passed. These overlap: **do not add the counts** or call either a final main run.

| Fixture | Literal expectation and value actually checked against PostgreSQL |
|---|---|
| A · receivable | Starting cash 1,000, face 120. Cash 1,090 and operating 90 before/after +40/+50 assignment; outstanding 80 then 30. After a distinct +30: settled 120, outstanding 0, cash 1,120. No new posting/source/valuation from any link. |
| B · shared payable | −100 allocated 60/40 to two payables: cash 400, outstanding 0/10, native capacity 0; extra 10 rejected. Release 40: cash 400, second due 50, capacity 40. Distinct −10: cash 390, second due 40. |
| C · split component | +100 split into +70 revenue and +30 equity. Only 70 can be assigned. Protected void/reclassification refused; explicit release permits otherwise valid revision; the earlier +70 evidence remains. |
| D · cancellation | Unallocated face 25 retained, paid 0, active outstanding null, excluded from due totals and no new cash/FX. After a partial 10, cancellation is refused, leaving due 15. |
| E · foreign currency | EUR120 settled by +100/+20 in native money. At first USD110 known and one missing; after authorized 1.20, second USD24 and known total 134. Old link still pins missing valuation. JPY/KWD use 0/3 places. EUR100 explicitly executed at USD/EUR 1.10 settles USD110; reporting quote was 1.13, not reused. |
| F · protected import | From 1,150: stale owner rollback 412, refreshed blocked 409, zero compensations. After explicit release and successful worker completion, only owned +200/−80 compensated, final 1,030; an independent skipped +30 was not reversed. Backend test uses local blob/broker transport; not a claim about the Compose/browser worker. |
| G · competing decisions | Two independent connections contend on one payment or one obligation: only one 80/100 assignment, 20 remains, exactly one active link/event/success audit. Both serialized orders checked for release vs attach, classification vs attach, refund vs attach, worker rollback vs attach, and revocation vs attach. Final DB state, not just return codes, was asserted. |
| H · two time axes and retention | Not visible before issue; outstanding 100/60/0 across dated cutoffs. After release the current due is 60, prior knowledge still shows 0. Due today is not overdue, next day is. Jan 2 source business day in Auckland survives a change to Los Angeles. Original source, coordinates, frozen valuation and released identity survive raw-evidence expiry. |

The [HTTP contract tests](../backend/tests/test_obligation_http.py) exercised actual request/response schemas for the six operations on that API generation. Compare against [OpenAPI 1.0.7](architecture/10_API_Specification.yaml): 61 paths, 82 operations. The retired planned DELETE was replaced, not implemented alongside the release action. Frontend, browser and final release counts are separate gates.

## Measured register and history (not a production SLA)

[Reproducible script](../tests/performance/stage_05_6_register.py): **another new, empty** `finora_test` and the same CI settings. Run `FINORA_DISPOSABLE_REGISTER_TEST=1 python tests/performance/stage_05_6_register.py`. No customer inputs, network quotes or external workers. Real DB, financial commands, shared source, and no SQL/query values in output. The read-model SHA-256 at measurement was `af8f719e4ce2b5a393e3ffa1555434efe770e6b1e33dc614830f12a17163cd1e`.

- 1,024 commitments; 188 historical assignments (128 active); 1,272 lifecycle events; exactly one +500 native posting. Returned USD receivable face 76,800, allocated 256, remaining 76,544; USD payable face/outstanding 25,600, allocated zero.
- All 1,024 unique sorted IDs from 11 pages with a pinned knowledge instant; all 122 revisions of one commitment from 5 history pages, without gaps, repetition or silent truncation.
- One warm-up then 8 reads on this shared local runner: register page of 50 median **219.68 ms**, maximum **259.25 ms**, **5 SQL statements** for each of page sizes 1/50/100. History page of 25 median **215.62 ms**, maximum **244.10 ms**, **7 SQL statements**. A second series, with core `05b0f9b`, dependency `0fc811e`, and formatted read model SHA-256 `342621d3bf249b1ad91276e9904c68e6148de8fe6be69ff9fa189cada3324244` on the shared runner while the migration/oracle suite also ran, yielded register median **1,153.58 ms**, maximum **1,241.52 ms**, and history median **706.91 ms**, maximum **912.19 ms**; the same 5/7 SQL counts, page coverage and exact values held. Do not hide the variability or infer a production SLA. These are elapsed application read calls, not internet latency, a concurrency/load limit or a percentile guarantee.

### How much did planner statistics matter?

A paired run on the same 1,024 commitments / 188 settlement rows separates data size from planner state. Immediately after synthetic bulk seeding, we ran 8 warmed application reads, then ran **ordinary ANALYZE of only the fixture's seven relevant tables in this disposable database** and repeated the same reads against unchanged financial rows:

| Application read | Immediately after bulk seed: median / max | After ANALYZE: median / max | SQL / read |
|---|---:|---:|---:|
| Register, 50 rows including native totals | 976.28 / 1,072.99 ms | 44.53 / 60.02 ms | 5 both times |
| Detail, 25 of 122 historical events | 606.95 / 825.81 ms | 39.86 / 45.21 ms | 7 both times |

Optional `--planner` emits only aggregate plan timing and shared-buffer counts, not SQL, bindings or identifiers. In that paired run the register totals SQL alone changed from **829.33 ms / 139,308 shared hits** to **22.80 ms / 19,512 hits**. The detail capacity query changed from **653.27 ms / 120,064** to **3.12 ms / 878**. Do not equate a single SQL plan with an end-to-end read. Autovacuum, transaction isolation, indexes, JIT and production settings were not altered; the application does **not** run ANALYZE. Before commercial profiling, confirm autovacuum/analyze has caught up after bulk loads and compare representative per-tenant data, concurrency and response size. There is no production SLA from these results.

## Release verification and reproduction

This four-report update follows the successful **code-candidate** run above. Its changed PR head must pass all ten checks again. After merging the approved [PR #8](https://github.com/zeuscode-tech/finora/pull/8), match its recorded merge SHA to a **separate push** run on [main](https://github.com/zeuscode-tech/finora/actions/workflows/foundation.yml?query=branch%3Amain+event%3Apush). Report the exact final PR head/run and main SHA/run in the release handoff. Do not substitute the previous candidate run, a synthetic merge ref or the baseline. These rules concern release evidence, not a deployment; 05.7 has not been implemented here.

The CI artifact allowlist includes only synthetic PNGs and bounded step diagnostics. No raw authenticated traces, cookies, uploaded statement files, rendered HTML or environment dumps should be shared. To reproduce locally:

```sh
(cd backend && python manage.py test tests)
python tests/contracts/validate_contract.py
(cd frontend && npm ci && npm run lint && npm run typecheck && npm test && npm run build)
# On a new Compose stack, after migration and seeding the local test-only FX fixture:
python tests/e2e/obligation_flows.py
```

For the browser stack use the exact image versions, pinned Actions and commands in [foundation.yml](../.github/workflows/foundation.yml), including the independent imports/worker job. A passing backend request or successful screenshot does not certify all browser journeys, Figma fidelity, accessibility compliance, professional methodology or a production installation.
