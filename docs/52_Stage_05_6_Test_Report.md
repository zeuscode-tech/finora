# Stage 05.6 verification record

**Authority and limits.** [Stage 05.5 exact baseline](https://github.com/zeuscode-tech/finora/commit/865141ebf89db1ea69b9ebe3a3428f58aeb516b3), [separate push CI: 9/9](https://github.com/zeuscode-tech/finora/actions/runs/48999061125): 181 backend, 16 frontend unit, 62 browser journeys (8 foundation + 8 accounts + 9 transactions + 13 relationships + 11 FX + 13 imports); OpenAPI 1.0.6 / 61 paths. These are [baseline records](48_Stage_05_5_Test_Report.md), not test results on 05.6. The release handoff must give the final 05.6 PR head, merge SHA, and its distinct push run. Without both checked revisions there is **no main acceptance**. The [workflow history](https://github.com/zeuscode-tech/finora/actions/workflows/foundation.yml) is an index, not evidence that a particular SHA passed.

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

## Remaining release evidence

Run the backend regression and contract tests against PostgreSQL/Redis, frontend lint/type/unit/production build, all seven browser families (including 05.6), and security checks on the **exact candidate**. The new obligation browser job builds fresh Compose, verifies private statement storage, uses only synthetic local FX, then runs the authenticated journey. Read its `finora-obligation-evidence` artifact: allowlisted PNG screenshots and the bounded SHA/step-outcome manifest. Failure diagnostics contain a case name and exception class only; raw authenticated traces, cookies, file contents, rendered HTML and environment dumps are deliberately excluded from this public repository. Old tests and protections are not skipped by this job.

```sh
(cd backend && python manage.py test tests)
python tests/contracts/validate_contract.py
(cd frontend && npm ci && npm run lint && npm run typecheck && npm test && npm run build)
# On a new Compose stack, after migration and seeding the local test-only FX fixture:
python tests/e2e/obligation_flows.py
```

For the browser stack use the exact image versions, pinned Actions and commands in [foundation.yml](../.github/workflows/foundation.yml), including the independent imports/worker job. A passing backend request or successful screenshot does not certify all browser journeys, Figma fidelity, accessibility compliance, professional methodology or a production installation.
