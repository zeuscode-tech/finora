# 15 — Testing strategy
Design scenarios only; **none executed**. Fixture source values and expected results defined in 09. Run pytest unit/service/DB, DRF API permission tests, browser E2E, parser fuzzing, and restore drill. Independent Oracle: hand-calculated Decimal spreadsheet reviewed by finance professional, not copied from engine implementation.

| # | Level | Scenario | Expected result |
|---:|---|---|---|
| 1 | unit | USD base fixture 09 | revenue 180, expense 75, surplus 105, margin display 58.33% |
| 2 | unit | same fixture balances | USD bank 1255, cash 100, group 1355 |
| 3 | unit | same fixture cash movements | inflows 610, outflows 255, net 355 |
| 4 | unit | internal USD transfer 100 | both legs recorded; group net 0, revenue/expense 0 |
| 5 | unit | cross-currency USD -110/EUR +100 actual 1.10 | transfer has 0 operating result; native balances exact |
| 6 | unit | cross-currency transfer with separate USD -2 fee | operating expense 2 by selected policy; transfer legs don't inflate revenue |
| 7 | unit | loan drawdown +300 | cash +300, revenue 0, principal +300 |
| 8 | unit | repayment -50 principal and -5 interest | cash -55, principal falls 50, expense 5 |
| 9 | unit | partial customer refund -20 against +200 | revenue 180 in combined period; original unchanged |
| 10 | unit | supplier refund +10 against -80 | expense 70 before interest |
| 11 | unit | processor +100, fee -3, payout -97/+97 | revenue 100, expense 3, surplus 97, processor balance 0 |
| 12 | unit | only processor net +97 with unknown gross | unclassified, no invented 100 revenue, report incomplete |
| 13 | unit | receivable 120, settlements 40+50 | outstanding 30; no double counted revenue |
| 14 | DB | settlement attempted +31 after #13 | 422, prior outstanding 30 unchanged |
| 15 | unit | EUR +100 historic EURUSD 1.10 | USD valuation 110.00, EUR balance +100 |
| 16 | unit | missing EURUSD historical rate | no current rate fallback; base report incomplete FX_MISSING |
| 17 | unit | actual rate vs reference disagreement | transaction execution uses actual; reference only presentation, provenance shown |
| 18 | unit | three decimal currency exponent | cash accepts 0.001, rejects 0.0001 unless approved source precision policy |
| 19 | unit | ROUND_HALF_EVEN positive and negative half-cent | 1.005 -> 1.00, -1.005 -> -1.00 per posting |
| 20 | API | duplicate statement same account/file/rows | same batch or skip counted; no duplicate cash event |
| 21 | concurrency | two confirm requests for same batch | one commit; other idempotent replay/conflict, one set of rows |
| 22 | concurrency | overlapping different files same external ID | permanent unique source; one event; collision review when amounts differ |
| 23 | parser | ambiguous 01/02/2026 without chosen locale | row blocked, preview error; no posting |
| 24 | parser | CSV delimiter, BOM, negative parentheses | normalized deterministic signed amounts |
| 25 | parser | XLSX formula/external link/macro | rejected and quarantined; no execution/network fetch |
| 26 | parser | compressed archive bomb/over-limit workbook | rejected at byte/zip ratio/row cap; bounded resource use |
| 27 | API | import 8 valid, 2 invalid rows | 8 committed, 2 reported; no silent loss; partial status |
| 28 | API | rollback imported batch | compensating void events, audit links; no deletion of raw source within retention |
| 29 | DB | opening 1000 + net 355, observed 1355 | reconciled, variance 0 |
| 30 | DB | same observed 1354 | unreconciled, variance -1, report warning |
| 31 | security | org A user fetches org B transaction/export ID | 404/403, no contents or signed URL |
| 32 | security | employee revoked while export queued | worker rechecks; export denied, file not retrievable |
| 33 | API | viewer mutates classifications/import/FX | 403; no data revision change |
| 34 | API | stale If-Match on classification | 412; previous revision remains current |
| 35 | API | same idempotency key changed payload | 409; no second posting |
| 36 | API | account currency mismatch | 422; no transaction |
| 37 | API | transfer same account or same leg twice | 422/409; no pair created |
| 38 | API | refunds exceed original receipt | 422; no over-refund |
| 39 | reporting | UI report vs export same revision | identical values/status/lineage and period boundaries |
| 40 | reporting | input changes during queued export | pinned revision export or explicit stale failure; never hybrid |
| 41 | security | CSV cell starts `=`, `+`, `-`, `@` as text description | escaped on export, cannot execute as formula |
| 42 | security | guessed import job ID from other tenant | no batch status or error details disclosed |
| 43 | security | no active owner after revoke attempt | rejected atomically |
| 44 | ops | encrypted backup restored in isolated environment | balances, source lineage, audit and migrations preserved; RPO/RTO measured |
| 45 | E2E | sign up to import to reconciliation to export | complete user journey with warnings visible before classification/reconcile |
| 46 | E2E | missing FX and unclassified transactions | prominent incomplete badge, no false complete margin |
| 47 | API | DST organization timezone boundary | `[from,to)` includes each transaction exactly once |
| 48 | integration contract | synthetic webhook replay/signature failure | accepted once when valid, rejected when invalid, no transaction duplication |

**Release blockers:** 1–22, 27–44, 46–47 and verified end-to-end 45; import parser malicious-input suite 23–26; 48 required before 1.1. CI gate includes schema lint, migrations on clean and upgraded DB, lint/type checks, unit/API tests, tenant security suite, deterministic fixture assertions. Finite independent fixture verification and qualified finance professional sign-off are required before paid pilot. Recovery requires actual restore drill, not just backup configured. Performance targets from 07 measured with 20k-row fixture; no claimed results yet.

### Stage 05.7 execution evidence

The numbered cases above are the original design inventory. [Stage 05.7 test record](../56_Stage_05_7_Test_Report.md) and [whole-core QA](../58_Stage_05_Financial_Core_Final_QA.md) distinguish implemented, actually executed and future checks. Maintain all ten prior Actions jobs, add a separately isolated reconciliation-browser job, and verify both the final PR revision and a distinct main push. Only actual private MinIO authenticated encrypted read/write and anonymous HTTP denial satisfy storage acceptance; a local alternative is rehearsal evidence only.

## Stage 06: prove the same report across layers

Use independent literal amounts from [the synthetic fixture](../61_Stage_06_Test_Report.md) for screen, paged sources, CSV and PDF, including known subtotals and explicit nulls. Do not generate “expected” values with the projection being tested. Test the exact 05.7 populated upgrade, safe empty reverse/reapply, refusal before destructive populated rollback and no model drift. Reuse all baseline gates, retain real private MinIO and repeat the 20k benchmark in a **separate guarded disposable PostgreSQL database**. A passing migration from empty does not prove a populated upgrade; local filesystem or mock storage does not prove MinIO.

The [offline release verifier](../../tests/release/check_stage_06_actions.py) binds the final PR run and separate main push to independently obtained Git objects, source metadata, archive digest and individual image bytes at four widths. This supplements, not replaces, reading actual job steps/logs and reviewing the rendered images. A workflow badge, a prior stage's run, counts copied from an expected matrix or a mocked success are not release evidence.

## Stage 07 gate

The banking-browser and banking-migration jobs add distinct release gates to
the inherited 13 jobs. Use synthetic data and an independent literal oracle.
Run with actual PostgreSQL, Redis, worker and Beat; real Compose/MinIO is a
hosted evidence gate. Limit each new job, retain inherited assertions, and
bind the original four-width archive to the reviewed tree and actual SHA.
See [Stage 07 tests and provenance](../66_Stage_07_Test_Report.md).

### Stage 08 grounded assistant

Keep the 15 inherited job families and add `assistant-browser` and `assistant-migration`. Test the exact 20k banking workload separately from the 20k approved reporting ledger. Seed independent literal answers before exercising the implementation. Distinguish free-text routing, guided cases, numeric/authorization invariants, transport validation and live model quality. The [test record](../72_Stage_08_Test_Report.md) explains workload counters, worker loss, source expiry, tenant/actor deny, authentic private MinIO and the two original GitHub archives required for acceptance. No mock is a live-provider result.
