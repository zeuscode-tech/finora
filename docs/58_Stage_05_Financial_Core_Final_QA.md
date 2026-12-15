# Stage 05: whole-core acceptance matrix

The baseline reports are historical evidence. They do not certify a newer tree. The final gates below refer only to the accepted 05.7 tree. The distinction between a passing native ledger, source evidence, report-level completeness and commercial approval applies throughout.

| Stage | Code boundary | Baseline evidence | Final 05.7 gate |
|---|---|---|---|
| 05.1 Monetary foundation | `backend/apps/accounts`, `backend/apps/fx/models.py` | [Foundation tests](32_Stage_05_1_Test_Report.md) | Passed: opening/observation separation, native currency precision, and scoped access (backend and financial-browser). |
| 05.2 Postings and classification | `backend/apps/finance/{models,services}.py` | [Postings tests](36_Stage_05_2_Test_Report.md) | Passed: exact signed postings, historical cutoffs, pending exclusion, dated compensation and immutable pins (backend and transaction-browser). |
| 05.3 Financial relationships | `backend/apps/finance/relationship_models.py` | [Relationships tests](40_Stage_05_3_Test_Report.md) | Passed: scoped transfer/refund/loan evidence and component caps; links do not post cash (backend and relationship-browser). |
| 05.4 Historical FX/valuation | `backend/apps/fx/valuation_models.py` | [Valuation tests](44_Stage_05_4_Test_Report.md) | Passed: pinned historical valuation and independent native/FX readiness; no base-valued cash stocks (backend and fx-browser). |
| 05.5 Import and deduplication | `backend/apps/ingestion/import_models.py` | [Import tests](48_Stage_05_5_Test_Report.md) | Passed: source ownership, duplicate/invalid outcomes and protected rollback; authenticated encrypted MinIO round-trip and unsigned HTTP 403 (backend and import-browser). |
| 05.6 Obligations and settlements | `backend/apps/finance/obligation_models.py` | [Obligations tests](52_Stage_05_6_Test_Report.md) | Passed: native allocation limits, no cash from settlement links, and explicit release before eligible rollback (backend and obligation-browser). |
| 05.7 Reconciliation/read engine | Dedicated reconciliation services and browser route | [Verified starting point](55_Stage_05_7_Implementation_Report.md) | Passed: independent oracle, genuine source gaps, immutable pins, historical replay, PostgreSQL migration and exact CI; the 20k run is a synthetic measurement, not an SLA (backend and reconciliation-browser). |

## Verified 05.7 acceptance

The [final PR head `0e185a92628c5d6c3a91baea643afbe90b471794`](https://github.com/zeuscode-tech/finora/actions/runs/49230533828) and the [separate merged main `e50ec282c76513e3081a5f4eb22b9e3b18c036f5`](https://github.com/zeuscode-tech/finora/actions/runs/49231375347) both passed all 11 jobs on tree `f9fe37db5c5b52afdb9b7857de1edbb6b8412dc8`. The main run reported 296 backend tests, 26 frontend unit tests and 86 distinct Chromium journeys across the suites. The [main screenshot manifest and 40 captures](https://github.com/zeuscode-tech/finora/actions/runs/49231375347/artifacts/16726185149) tie the evidence to that checkout. The 20,000-posting reconciliation measured about 5.06 s to save and 25,001 recorded evidence positions over 501 pages on its CI setup. The Figma canvas was not visually comparable in the browser used; the screenshots show the tested implementation, not pixel parity.

A native reconciliation is not assurance of complete books. Finance methodology review, production privacy and key management, verified restore, provider licensing, real-user accessibility tests and payment permissions remain independent commercial gates.

## Baseline and migration findings

The exact 05.6 baseline ran all 229 backend tests on disposable PostgreSQL/Redis. By suite: fixture foundation/contract/concurrency 24; accounts 27; transactions 28; relationships 33; FX/races 38; statement/parser 35; commitments/dependencies/HTTP/SQL/oracle 44. The previous GitHub runs additionally cover standalone frontend, signed financial flows, browser, Compose and actual MinIO. Do not confuse this inherited success with the exact 05.7 head.

The populated upgrade exercise compares the old financial history and immutable records through 22 table categories. It checks historical account opening/observations, original and compensation, source/skips, class/FX revisions, transfer/refund/loan, obligation settlement/release, encrypted import metadata and audit. Empty rollback/reapply is a distinct branch; populated downgrade must refuse and preserve current trigger bodies, constraints and migration records. The inherited 05.6 exercise must use the exact 05.6 migration target/historical ORM after introducing observation versions. Using the present model against an earlier database attempted to select an absent version column. The harness now binds the correct migration state; no inherited acceptance assertions were removed.
