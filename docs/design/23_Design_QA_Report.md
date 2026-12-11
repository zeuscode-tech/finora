# 23 — Design QA report (Stage 03.1)

**Date:** 10 December 2026. **File:** [Finora — Product Design v1.0](https://www.figma.com/design/yge8b047D29ZT1aTnlbrBc). Design inspection and programmatic graph/content checks only; no user study, production frontend or professional finance sign-off.

## Before and after

| Finding at Stage 03 baseline | Stage 03.1 result |
|---|---|
| 85 frames, 45 components, 73 desktop/9 mobile links | 118 desktop + 18 mobile + 14 breakpoint screen frames = 150; 47 components, 46 variables, 169 desktop/16 responsive links; no broken destination node |
| Dashboard and statement import values/periods inconsistent | Canonical A ledger; 39 date strings and 17 fixture strings corrected; seven posted bank rows, one duplicate, one blocked; transfer cash leg separately entered |
| Incomplete A and EUR FX examples conflated | Separate USD allocation and EUR missing-rate branches; no combined complete dashboard |
| Essential auth, financial, import, export, admin states missing | Named native editable frames added for required P0 states; route coverage in 20 |
| A–F included navigational gaps and invalid complete-on-import shortcut | Ordered checkpoints reachable; A now requires post-import cash leg and classification/reconciliation before complete dashboard |
| No intermediate breakpoint specimens, 12 mobile screens | 14 1280/768 frames plus 6 additional mobile import/review screens |
| Repeated primitives and status contrast | Sample badge/chart component instances added, darker success token, semantic chart alias corrected; broader instance conversion pending |

## Financial audit

Independently recomputed with Python Decimal against Stage 02 fixture: starting cash USD 1,000; bank close 1,255; cash drawer close 100; group close 1,355; gross in 610; gross out 255; net movement 355; operating revenue 180; operating expense 75; cash-basis surplus 105; margin 58.33%. Loan drawdown 300 and principal 50 are financing; transfer −100/+100 has zero group cash and operating effect. Supplier/customer refunds reverse linked expense/revenue. The demo uses one bank repayment −55 with split 50/5. A row is manually posted to the separate cash account after bank import. Details, charts, summary and reports use these values. Other EUR, processor and obligation examples are isolated as described in [24](24_Demo_Financial_Fixture.md). This is design arithmetic verification, not implementation test or finance approval.

## Roles and interaction audit

| Role | Verified representative surface | Financial actions | Administration |
|---|---|---|---|
| Owner | Team, import rollback, audit, settings | Full management; reason/confirmation | Invite/revoke/change role, audit, company settings, ownership transfer |
| Editor | Transactions editor | Add manual, import, classify, reconcile, FX override, export | No usable team/audit/rollback/organization management |
| Viewer | Operating result viewer | Read and **export**; no edit actions | Owner route denied |

A hidden control is never the permission boundary. Every API, worker, export and file request must enforce organization membership and scope. Revoked access must invalidate future reads and pending export availability.

## Accessibility, responsive and visual checks

Token contrast calculated: brand/white 5.47:1, ink/white 17.75:1, secondary/white 7.69:1, warning/soft 4.84:1, error/soft 5.89:1. Success token changed to #166534 for additional margin. Labels and status words supplement color. Design includes focus/error/loading variants and mobile touch targets; screen reader, keyboard order, zoom, actual contrast of every rendered combination and WCAG conformance await implemented frontend testing. Inspected dashboard, import duplicate review, tablet overview and mobile preview visually. Programmatic section-bounds/top-level overlap check showed no overlap before final additions; a final renderer-level sweep of all 150 frames was not performed. Four width behavior is specified, with representative 1440/1280/768/390 designs rather than every state at every width.

## Open findings and readiness

- Full conversion of repeated sidebar/header/buttons/tables/dialogs to Figma component instances remains P1 design debt. Core component definitions and two new instances exist.
- Lucide vector icon normalization and a full visual polish sweep remain; no blanket claim of pixel-perfect or complete accessibility.
- Manual viewer walkthrough, real-user usability testing, finance-professional methodology review before paid pilot and application-level tests remain pending.
- No live bank integrations, payment plans, functionality or compliance certification are implied.

**Stage 03.1 development-readiness gate: READY FOR STAGE 04 (project foundation only).** Critical P0 routes, fixture boundaries, role semantics and ordered prototype checkpoints have sufficient design guidance. This does **not** certify the original full Stage 03 Definition of Done, a paid pilot, or a working financial application. Stage 04 should preserve the documented financial and security acceptance gates.
