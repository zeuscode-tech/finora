# 21 — User flows and prototype verification (Stage 03.1)

[Editable Figma file](https://www.figma.com/design/yge8b047D29ZT1aTnlbrBc). Verified 10 December 2026 against screen-level graph and required checkpoints. A destination existing in a file was not treated as sufficient: each checkpoint below was reachable in order. The prototype illustrates UI transitions, not API execution, persistence or financial approval.

| Flow | Verified checkpoint sequence | Result |
|---|---|---|
| A, first owner | Registration → verify email → company/base currency lock → first account → source choice → select account → upload → validate → mapping/locale → preview → duplicate review → confirm/progress/result → post-import review → separate cash transfer leg → split allocation/reason → reconcile → onboarding complete → dashboard | Reachable end to end; seven bank rows and separate cash leg before complete totals |
| B, financial review | Dashboard → transaction detail → client category correction → mandatory reason → reconciliation → operating result | Each leg reachable; source revision and report drilldown described |
| C, import recovery | Upload → invalid mapping → mapping correction → preview → invalid amount/duplicate review → confirm → result | Each leg reachable; nine source rows, seven posted, one skipped, one blocked; overlap, missing currency, ambiguous date and partial failure have recovery screens |
| D, team | Owner team → invite → change role → revoke access → updated team | Each leg reachable; separate pending invitation revocation; owner-only actions |
| E, incomplete USD | Incomplete A6 split → allocate principal 50/interest 5 → reason → reconciliation → complete operating result | Reachable; partial known expense 70, surplus withheld until correction |
| E, missing EUR FX | EUR incomplete → historical manual rate override with reason/evidence → EUR reconciliation → EUR complete | Reachable; separate fixture; missing rate never uses current rate |
| F, obligation | Create 120 → settle 40 → settle 50 → outstanding 30 → settle final 30 | Each leg reachable; register remains separate from A dashboard cash totals |

Direct dashboard-to-report and team-to-revoke shortcuts remain valid navigation, while the above sequences verify the full user tasks. Cancel/back and recovery actions are connected on critical branches; destructive owner actions show confirmation, mandatory reason, and reauthentication where specified. The screen graph contains **169 desktop and 16 responsive interactions, zero missing destination nodes** at this verification. Manual clicking in the Figma viewer and real user testing have not been performed.

## Permission checkpoints

Owner sees team, audit, import rollback and company settings. Editor sees financial creation/import/classification/reconciliation/FX override/export but no usable owner administration. Viewer sees finance and reports with export, no financial mutation. Direct denied states illustrate inaccessible owner administration or viewer edits; production server must independently enforce all permissions.

## Prototype boundaries

Several interactions are representative hotspots on editable native frames. They cannot demonstrate server validation, concurrency, immutable source evidence, token revocation, exact report revision, focus behavior or download expiry. Real usability validation is pending; test an owner, editor and viewer with first import, exception recovery, reconciliation and export tasks during implementation.
