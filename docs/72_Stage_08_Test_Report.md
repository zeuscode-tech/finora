# 72. Stage 08 verification and release evidence

A release verdict needs **two independent hosted runs**: the exact reviewed feature head, then the distinct push of the merged main with the same tree. This in-tree report documents how to verify them and gives separately identified local results. It is not evidence that either hosted run has passed. Final SHAs, counts, links, original artifact digests and the verdict belong in the externally anchored PR release record.

## What is already established

| Evidence | Scope |
|---|---|
| Stage 07 [exact reviewed PR](https://github.com/zeuscode-tech/finora/actions/runs/49465511518) and [actual main push](https://github.com/zeuscode-tech/finora/actions/runs/49467916135) on [c515b335](https://github.com/zeuscode-tech/finora/commit/c515b33565b6fe6643eee91e8cb3f396d7c4c443) | Baseline only: 15/15, 468 backend, 59 frontend units, 124 named browser journeys. Genuine Compose/MinIO. This does not prove a Stage 08 pass. |
| Offline test inputs | Independent [financial expectations A–G](../tests/fixtures/stage-08-assistant-finance-oracle.json) frozen at SHA-256 `2e8ce363cd819e33099e8a284095589f8b49906c5d1e553c893953c959856aa9`. [165 distinct prompt cases](../tests/fixtures/stage-08-assistant-eval.json), 110 supported and 55 ambiguous/unsupported/unsafe, frozen at `b2a0071ac37becc2ae217d0e8a9c1b17fdbe918f60ffc48693d0d9b67d51000f`. Those are input counts, not passed-test counts. |
| Model network | **LIVE LLM NOT RUN**. No real model or bank credentials, inference, SaaS billing, Stage 09 or production deployment is part of this stage. Local/synthetic modes cannot establish external accuracy, latency, pricing, privacy terms or capacity. |

## Financial and safety acceptance

Use real PostgreSQL plus the HTTP session and CSRF endpoints, not an approximation in a fixture renderer. Inputs have deliberately independent outcomes:

| Case | Exact expected result to verify against API, assistant facts and permitted sources |
|---|---|
| A: complete, then observation/coverage variants | USD bank 1,255, drawer 100, native closing 1,355; gross in/out 610/255; external 510/155; revenue 180, expense 75, surplus 105, margin 58.33%; principal 250. Observing 1,254 instead yields variance −1, not expense; matching unreviewed arithmetic is not a complete opinion. |
| B: unresolved repayment | Known revenue 180, expense 70, surplus 110; final margin unavailable. A false claim of increasing profit is not affirmed. |
| C: historical FX | Native EUR 120; original prior capture known base USD 110 with one unknown; current correction 134, later override 136. Never convert closing stock; true rounded zero is not missing. Preserve JPY/KWD exponents. |
| D: processor/transfer | Gross revenue 100, expense 3, surplus 97, processor zero, bank +97. Payout alone unresolved. Verified frozen transfer translation −2 is not expense; one leg is not proven internal. |
| E: commitments | Face 120; receipts 40 + 50 leave 30 outstanding and cash 1,090, then +30 closes commitment and cash is 1,120. Release changes allocation, not cash. A single payable payment allocated 60/40 cannot double available cash. |
| F: reviewed sources | 20,000 provider identities replay without a new booking. Exactly 100 deliberately approved movements sum to USD +100. Pending/duplicate/disputed/removed/excluded do not turn into assistant-posted cash. Existing decision/rule history survives consent changes. |
| G: dates/history | Exact adjacent boundaries, 23/25-hour local days, partial-day cutoff, pre-opening/introduced stock, captured/current and missing denominator; no fabricated comparison or arbitrary historical knowledge. |

The [rubric](74_AI_Provider_Privacy_And_Evaluation_Specification.md) separates route accuracy, clarification and supported guided coverage from financial correctness, claim validity, real authorization and side effects. Numeric accuracy cannot be inferred from 165 parser cases, passing a version check or a screenshot. Failure of a mandatory assertion, altered baseline check or unresolved wrong-tenant behavior blocks release.

## Reproduce; record results by environment

Use the named commands/isolated services in [foundation.yml](../.github/workflows/foundation.yml). Use disposable synthetic data only. Do not point migrations, benchmarks or worker interruption at an existing customer database.

| Gate | Command / evidence |
|---|---|
| Frozen question set | `python tests/contracts/evaluate_stage_08_assistant.py`. Validate both fixture hashes, count distinct prompts, record mandatory guided results, score supported paraphrases and report safe abstention separately. |
| Backend and contract | With locked backend dev dependencies, isolated PG/Redis/CI settings: from `backend/`, `python manage.py check`, `python manage.py makemigrations --check --dry-run`, `python manage.py test tests`; from repo root `python tests/contracts/validate_contract.py`. Include generated-free frontend lint/typecheck/unit/build and inherited security scans. |
| Lifecycle and integration | Real session permissions, isolation/regrant, source/receipt/worker admission, expiry/purge, exactly bound ready result, race outcomes and no side effects. Synthetic-provider tests inspect the actual bounded HTTP request via fake transport; do **not** report a successful model inference. |
| Populated migration | `assistant-migration`: `bash tests/migrations/run_stage_08_upgrade.sh`. Use the exact accepted Stage 07 worktree, compare populated historical rows/constraints, empty reverse/reapply and non-destructive refusal for a populated downgrade. |
| Separate inherited benchmarks | Keep `stage_06_reporting.py` and `stage_07_banking.py` intact: existing exports (CSV/PDF), full evidence, 20k ledger and 20k discrete source identities are independent baseline gates, not one combined customer total. |
| Assistant load | `tests/performance/stage_08_assistant.py` refuses the wrong DB/host/settings; it creates **a fresh fixed-name DB** without reset. Under the workflow's explicitly disposable loopback PG+Redis flags run `python -u tests/performance/stage_08_assistant.py`. In the separate banking benchmark, after the unmodified Stage 07 program, run it with `--banking-readback` against that same synthetic bank DB. It does not duplicate the ledger or a fake provider-event population. |
| Browser/MinIO | `assistant-browser` executes `assistant_flows.py local`, separate `fallback` and `disabled` phases, real Next/Django/PostgreSQL/Redis/Celery/Beat/Mailpit and both private storage smoke modules. Require encrypted authenticated readback and unsigned 403. No local fake/emulator substitution. |
| Release proof | `python tests/release/test_stage_08_actions.py` tests the verifier on **synthetic metadata and PNGs**. `python tests/release/check_stage_08_actions.py EVIDENCE_DIR --pr-sha FEATURE_SHA --main-sha MERGE_SHA` verifies the **original GitHub archives**, independent of those self-tests; see below. |

## Workload: measurement definition

The new probe uses the same [Stage 06 population](../tests/performance/stage_06_population.py): exactly 20,000 approved postings in the main test company and a separately owned 64-posting neighbor. Known native closes: USD 114,000 and EUR 11,000; base-flow net USD 121,800; known cash-basis surplus USD 94,800, final margin null. A separate bank-readback run requires the same 20,000-event synthetic Stage 07 DB after 100 explicit approvals and two exclusions. Verify exact metrics and original/source counts **per tenant**, not across the two populations.

The benchmark measures a new authenticated HTTP question, actual fenced job body, evidence-building service, local formatter, persisted response and actor-authorized citation. It counts SQL statements and exact serialized context/response bytes, records process peak RSS and application-side lock intervals from acquired lock acknowledgment to commit (or response after rollback). That's an upper bound, not DB lock-wait telemetry. First post-seed process read is not a cold OS cache; three further readings are the warm series. Ten independent clients across two companies begin behind the same barrier. Eight are admitted (four per org), two throttled; admitted work is drained by two real task executions in-process. Worker network transport/failure recovery belongs to real Compose/Chromium. Historical table row-identity and PostgreSQL row-version fingerprints must match pre/post, excluding only private assistant tables and explicitly allowed assistant audit events. Tenant ledgers, consents, classifications, reports and allocations remain unchanged.

### Local measurements, not hosted acceptance

15 December 2026, disposable PostgreSQL 17.12 + local Redis. The figures below are from the synthetic candidate rehearsal, not an SLA, a user laptop measurement, a live API bill, or hosted exact-head acceptance. Each final PR/main run must independently provide its own output.

- Bank readback: 20,000 new event identities plus 3 independent seed identities; all 100 approved original postings and 2 exclusions remained unchanged, no approved originals in the neighboring company. Cold worker 57.14 ms, three warm samples median 51.20 ms / max 56.55 ms, 48 SQL/worker. Warm evidence median 24.77 ms / max 24.97 ms; 13,652 encoded local-catalog bytes and 6,937 HTTP answer bytes on the cold run. Peak process RSS 97.84 MiB. All 56 historical table fingerprints unchanged. No external request/reservation; actual external-model latency and billed cost not measured.
- Same Stage 06 report dataset: USD 114,000 and EUR 11,000 native closes, USD 121,800 known base net, USD 94,800 known surplus, margin null. First worker after seed 4.673 s (evidence 4.629 s / 305 SQL; wording 0.13 ms / 0 SQL). Three warm workers: median 4.781 s / max 4.907 s, 337 SQL each. Warm evidence median 4.744 s; local phrasing median 0.13 ms. Queue median 17.67 ms / max 17.93 ms, upper lock interval at enqueue up to 12.93 ms. Client submit through first validated citation median 4.829 s / max 4.955 s. Thirty facts, up to 42,257 encoded catalog bytes / 19,313 response bytes. Citation retrieval performed no ledger scan. Sequential peak RSS 127.77 MiB.
- Ten simultaneous submitted questions in two tenants: 4 + 4 admitted, 2 rejected by quota. Eight jobs and the subsequent deny/read checks finished in 18.241 s using two in-process workers; mixed-size tenant worker median 3.897 s / observed max **9.781 s**, peak RSS 136.08 MiB. Concurrent submission median 150.75 ms / max 205.29 ms, maximum org-lock upper bound 46.17 ms at admission / 71.05 ms at worker. **32** cross-tenant or same-tenant peer checks denied. All 56 historical table fingerprints unchanged. No HTTPS dispatch, external context bytes or reserved provider cost. The several-second aggregation and contention are decision-useful limitations; no promise of instant chat.
- Preliminary independent deterministic evaluator: 110/110 supported routed correctly; 55/55 safe abstentions (29 clarification, 26 unsupported); 11/11 guided prompts. The fixture is versioned and known to the implementation team; these numbers are not held-out free-text generalization or external-model accuracy. Seven offline verifier self-tests, 28 isolated language/provider checks and 18 isolated PostgreSQL lifecycle checks passed in their workstreams. The latter include an actual disposable Redis/Celery worker process terminated after lease acquisition, a natural expiry and recovery by a replacement, with the stale attempt fenced. No live model was involved. Full combined totals must be read from exact CI; do not double-count lane runs.

### Local literal-oracle results

On the independent integration rehearsal (PostgreSQL 17.12 and Redis), **24/24** Stage 08 golden HTTP checks passed in a single 67.673 s run. Expected finance figures come from the user-approved task and inherited independently specified fixtures; no independent human accounting panel is claimed. They exercised the admitted question, actual worker body, public answer and authorized source endpoint across the supported and negative cases; the inherited financial-row fingerprints remained stable. They do not measure asynchronous broker delivery, genuine Compose/MinIO or the hosted release.

| Fixture | Confirmed on this local run |
|---|---|
| A/B | Native cash 1,355, operating surplus 105 and complete margin 58.33%. An independently observed −1 variance did not become an expense; unresolved repayment produced known surplus 110 and null final margin. |
| C/D | Frozen foreign flow 110 → 134 → 136 across reviewed corrections; original capture stayed 110 with one missing. Processor net 97 and cross-currency translation −2 remained distinct from expense (translation expense 0). |
| E/G | Recorded cash 1,090/outstanding 30 → 1,120/outstanding 0; release did not change cash. UTC bounds spanned exactly 23 or 25 hours across DST transitions. The additional comparison used 100 → 200 with a 100% rise; a negative predecessor yielded no percentage. |
| F | Independently measured on the separate populated banking benchmark above: exactly 100 approved originals/+100, 0 on exact replay or in the neighboring company. |

### Local populated upgrade

An independent disposable Stage 07 → Stage 08 migration verified **63 historical tables, 727 guards and 215 unchanged historical rows**, including separately sealed reporting evidence/exports and approved banking history. Empty reverse migration and reapply succeeded; downgrade over populated assistant data was refused before destructive changes. This is local schema/data evidence, not an actual customer backup/restore or the final hosted migration gate.

### Local inherited reporting regression

The unmodified Stage 06 benchmark ran against a local Stage 08 integration candidate on PostgreSQL 17.12. It verified 20,000 distinct postings/21,000 value components and a separate 64-posting tenant. A sealed snapshot contained 20,033 evidence rows: **all 401 keyset pages** matched, at 13 SQL statements per page with zero financial-row rereads. First cash-flow report 7.874 s, three warm reports median 7.248 s/max 8.277 s; explicit snapshot save 13.387 s. The inspected CSV (30,542,681 bytes; 2.179 s) matched individual historical postings; the separately parsed PDF (54,241 bytes; 56 ms) contained the faithful native/base amounts and incomplete status. These are report-rendering and source-fidelity results, not an object-storage or network transfer test.

A separate real-PG source-expiry rehearsal confirmed the original 24-hour source lifetime, a readable USD 7 fact before its actual deadline, and **410 for both answer and citation** afterward, without clock/database edits. It strengthens an existing expiry journey, not the test count. The evidence lane also passed 13 finance-boundary and 40 inherited banking/rule checks locally; these overlap the future full suite and are not an additional release total.

## Visual and archive proof

The versioned matrix expects 20 distinct named workflows, **not** a multiple of viewport counts. Finance and source checks include complete/incomplete data, FX, variance, comparable periods, obligations and rules; account/role and lifecycle checks include refusal, cancellation/recovery, expiry, denied/revoked access, quotas, deletion, organization switch and keyboard/citation navigation. The intended artifact has 13 states × 4 widths (**52 unique PNGs**): empty, complete, foreign, variance, comparison, obligations, rules, clarification, queued, fallback, expired, denied and history at 1440/1280/768/390 CSS px. These are required counts; inspect actual bytes and application assertions before calling them passed.

For each run preserve the **original** `finora-assistant-evidence` archive in a private evidence directory. Obtain the PR object in `pull.json`; for each of `pr/` and `main/` save the matching official `run.json`, complete `jobs.json`, `artifacts.json`, independently obtained Git `head.json` and `checkout.json`, plus the untouched `archive.zip`. Compare the artifact ID, size and published GitHub SHA-256, run ID/attempt, event, checkout and Git tree. Verify the image allowlist, each independently decoded PNG's dimensions, bytes, tight metadata and unique hash; inspect representative frames, labels, status, focus and currency wrapping in the real product. No raw prompts, worker logs, traces or HTML in this archive. A re-zipped collection is not the original.

The [Stage 03 inventory](design/20_Screen_Inventory.md) excludes assistant-specific frames. The named dashboard/report/classification nodes guide a design-system extension, not an original AI mockup. A fresh public request for `4:168` did not expose the canvas. No pixel comparison, full screen-reader audit, production-scale proof or WCAG certification. See [the handoff](76_Stage_09_Handoff.md) for remaining commercial gates.
