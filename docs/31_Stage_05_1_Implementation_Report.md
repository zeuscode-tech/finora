# 31 — Stage 05.1 implementation: financial accounts
Baseline: [Stage 04.1 main at 3e6355a](https://github.com/zeuscode-tech/finora/commit/3e6355ac68925409b5d8e5c45646e661410d87bc). Delivery: [PR #3](https://github.com/zeuscode-tech/finora/pull/3). The prior identity, session, organization, membership and audit services remain authoritative. No production deployment is part of this stage.

## What exists
| Layer | Implementation |
|---|---|
| Domain | [Accounts](../backend/apps/accounts/models.py), one opening balance for every service-created account, immutable manual observations. New account, opening balance, their two audits, data revision and retry record commit atomically. |
| Persistence | [0001](../backend/apps/accounts/migrations/0001_initial.py) adds tables/indexes. [0002](../backend/apps/accounts/migrations/0002_tenant_integrity.py) adds PostgreSQL multi-column FKs, stock/immutability and ISO exponent protections. Existing organization data is not rebuilt. |
| Money / reference | [Exact Decimal helpers](../backend/apps/accounts/money.py) and [reproducible seed](../backend/apps/fx/management/commands/seed_currencies.py). [Policy, ISO provenance and limits](33_Monetary_Foundation_Specification.md). |
| API | [Views](../backend/apps/accounts/views.py) / [services](../backend/apps/accounts/services.py): versioned Stage 04 path namespace, session and CSRF, list+create, detail+PATCH, history+record. Filters, keyset pagination, normalized retry keys and optimistic revisions. [Contract rationale](adr/0005-financial-account-contract.md). |
| Frontend | Accounts in workspace navigation and on overview after onboarding. Search and filter cards, grouped opening stocks, create/review, detail, rename, archive confirmation, local-time observation form and evidence history. Source-specific caveat for statement accounts. Responsive, keyboard-accessible native modal. Viewer can inspect but not modify. |

## What the numbers mean
Opening stock is an initial fact on the stated date, not revenue. Observed stock is independent evidence. A separate “Calculated ledger balance” is unavailable: missing posted movements are not zero. An observation does not imply reconciliation. Native opening totals reflect all filtered accounts before pagination rather than just a card page. Archives keep their evidence and remain queryable.

## Roles, isolation, and accountability
Verified Owner/Editor write, active Viewer reads. Inactive/foreign memberships do not discover a tenant's objects. Requests revalidate active membership under the same organization lock used by membership-management writes. A current account UUID is never a capability. Organization-scoped composite foreign keys add defense below services. The shared audit service appends `account.created`, `opening_balance.created`, `account.updated`, `account.archived`, `balance_snapshot.created` in the owning transaction; only safe digests/identifiers, never raw request bodies or authentication material. Domain revisions and history are separate from authorization.

## Interface references
Inspected the actual [Finora design](https://www.figma.com/design/yge8b047D29ZT1aTnlbrBc) including accounts list `4:461`, detail `4:539`, add `4:644`, archive `13:177`, first account `4:25`, mobile `8:71`, and `17:35` / `17:51` responsive handoffs. Existing brand, components, shell, and navigation are reused. Illustrative reconciled/connected states in design are intentionally not shown as real data. [Running evidence and actual tests](32_Stage_05_1_Test_Report.md).

## Deliberately absent
No transaction posting, adjustment form, FX, transfers, classification, reconciliation, statement parser, bank integration, financial reporting, billing, AI or deployment. A statement-origin account can be prepared but cannot import files. This is not profession-specific financial certification. [Next stage](34_Stage_05_2_Handoff.md).
