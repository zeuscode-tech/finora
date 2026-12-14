# Stage 05: whole-core acceptance matrix

The baseline reports are historical evidence. They do not certify a newer tree. A “pending” item below may only be replaced with a current result once its real regression test ran. The distinction between a passing native ledger, source evidence, report-level completeness and commercial approval applies throughout.

| Stage | Code boundary | Baseline evidence | Final 05.7 gate |
|---|---|---|---|
| 05.1 Monetary foundation | `backend/apps/accounts`, `backend/apps/fx/models.py` | [Foundation tests](32_Stage_05_1_Test_Report.md) | Pending: opening/observation separation, native exponents, scope and role checks |
| 05.2 Postings and classification | `backend/apps/finance/{models,services}.py` | [Postings tests](36_Stage_05_2_Test_Report.md) | Pending: historical cutoffs, exact amounts, pending exclusion, ordered compensation, immutable pins |
| 05.3 Financial relationships | `backend/apps/finance/relationship_models.py` | [Relationships tests](40_Stage_05_3_Test_Report.md) | Pending: saved transfer/refund/loan witness, component limits, no phantom cash |
| 05.4 Historical FX/valuation | `backend/apps/fx/valuation_models.py` | [Valuation tests](44_Stage_05_4_Test_Report.md) | Pending: exact frozen amounts, independent native/FX readiness, no base stock conversion |
| 05.5 Import and deduplication | `backend/apps/ingestion/import_models.py` | [Import tests](48_Stage_05_5_Test_Report.md) | Pending: ownership/skips, invalid outcomes and source expiry, real encrypted MinIO, rollback protection |
| 05.6 Obligations and settlements | `backend/apps/finance/obligation_models.py` | [Obligations tests](52_Stage_05_6_Test_Report.md) | Pending: cash invariance, caps and explicit release before eligible batch rollback |
| 05.7 Reconciliation/read engine | Dedicated reconciliation services and browser route | [Verified starting point](55_Stage_05_7_Implementation_Report.md) | Pending: independent oracle, genuine source gaps, authoritative immutable pins, historical reproduction, migration, exact CI |

A native reconciliation is not assurance of complete books. Finance methodology review, production privacy and key management, verified restore, provider licensing, real-user accessibility tests and payment permissions remain independent commercial gates.

## Baseline and migration findings

The exact 05.6 baseline ran all 229 backend tests on disposable PostgreSQL/Redis. By suite: fixture foundation/contract/concurrency 24; accounts 27; transactions 28; relationships 33; FX/races 38; statement/parser 35; commitments/dependencies/HTTP/SQL/oracle 44. The previous GitHub runs additionally cover standalone frontend, signed financial flows, browser, Compose and actual MinIO. Do not confuse this inherited success with the exact 05.7 head.

The populated upgrade exercise compares the old financial history and immutable records through 22 table categories. It checks historical account opening/observations, original and compensation, source/skips, class/FX revisions, transfer/refund/loan, obligation settlement/release, encrypted import metadata and audit. Empty rollback/reapply is a distinct branch; populated downgrade must refuse and preserve current trigger bodies, constraints and migration records. The inherited 05.6 exercise must use the exact 05.6 migration target/historical ORM after introducing observation versions. Using the present model against an earlier database attempted to select an absent version column. The harness now binds the correct migration state; no inherited acceptance assertions were removed.
