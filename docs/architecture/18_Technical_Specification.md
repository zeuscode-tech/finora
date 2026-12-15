# 18 — Finora MVP 1.0 technical specification / decision record
Stage 02 design, 10 December 2026. No implementation, live financial integration, paid activation or GitHub repository. All six Stage 01 documents were read from the project collection before this specification; none inaccessible. Stage 01 scope tension: file 04 places "invitation lifecycle" in 1.1 while also requiring multiple users/roles in 1.0; this Stage 02 request explicitly requires invitations and revocation for MVP. Resolution: promote basic invite/accept/expiry/revoke to 1.0, without changing financial scope. Automatic collection remains in 1.1, while MVP 1.0 uses CSV/XLSX/manual input and must be presented as such.

## Scope and architecture
Commercial management reporting for multiple companies and employees, one organization per reporting entity, base currency plus original currencies. Django/DRF modular monolith, PostgreSQL authoritative store, Celery/Redis for bounded jobs, Next.js/TypeScript frontend, private object storage, OpenAPI 3.1 contract, Docker Compose local and GitHub Actions future CI. See [07](07_System_Architecture.md), [08](08_Database_Schema.md), [10](10_API_Specification.yaml), [14](14_Frontend_Architecture.md), [16](16_Deployment_Architecture.md), [17](17_Repository_Structure.md). Versions are proposed compatible major/minor targets, exact patches locked and tested at implementation.

MVP 1.0 includes verified identity, companies and role-scoped invitations, accounts and opening balances, secure statement import/mapping/preview/idempotent commit, manual transactions, classification allocations, transfers/refunds/loan principal and interest, obligations/partial settlements, frozen historical FX, reconciliation, traceable cash and cash-basis operating reports, private exports, audit, subscription entitlement abstraction. Excluded: tax/statutory accounting, inventory/CRM, payment initiation, accrual net profit, AI accounting assertions, unverified live bank access. 1.1 may add first verified read-only provider and sync health; 2.0 planning/consolidation only after validated demand. See Stage 01 04/06 and [13](13_Integration_Architecture.md).

## Core invariants
`opening + posted signed movements = calculated closing` per native-currency account; classifications sum to signed movement; operating surplus = paid classified operating revenue net of customer refunds minus paid classified operating expense net of supplier refunds; margin null for an incomplete scope or when revenue ≤0; transfers, loan principal, processor payouts and owner equity do not create operating revenue; obligation face value does not post cash. Report incomplete on unknown classification, missing historical FX, coverage gap, unmatched transfer/payout; reconciliation variance is explicit. Every report line links to immutable source, versioned classification and FX snapshot. See [09](09_Financial_Engine_Specification.md). Qualified finance professional must approve methodology before paid pilot.

## Boundaries and sequence
1. Approve business semantics, permission matrix and independently calculated fixtures; resolve service market and basic data protection assumptions.
2. Design and build tenant/identity, audited service conventions, schema constraints and source lineage; migration and tenant tests before financial flows.
3. Implement upload/parse/preview/idempotent ingestion; classification and corrections; account reconciliation and FX snapshotting.
4. Implement reports/exports/UI, entitlement read checks, operational runbooks, security controls and E2E flows.
5. Pilot release gate: all release-blocking tests [15](15_Testing_Strategy.md), tested backup restore, qualified finance sign-off, security review, customer discovery and legal/payment eligibility. No claim of working product until actual implementation and test evidence.
6. Version 1.1: written provider coverage and costs, consent and scopes, sandbox contract tests, audited production onboarding, separate launch gate.

## Risk register
| Risk | Consequence | Gate |
|---|---|---|
| Cash basis confused with accrual profit | wrong business decisions | explicit report label and finance review |
| Net processor data masks gross and fee | false revenue | unresolved category, no synthetic gross |
| Feed/FX missing period | false total | report completeness and coverage banner |
| Cross-tenant access or export | sensitive financial leak | scoped FKs/queries, workers, negative tests, secure URLs |
| Concurrent imports | double-counting | permanent source uniqueness, locks and idempotency |
| Unproven market/payment/provider availability | blocked sales | jurisdiction and provider contracts before production |
| Cost assumptions untested | negative margins | quotes and customer interviews |

## Open questions
Legal entity and initial jurisdiction; exact business-bank availability and price; subscriptions processor; residency/retention policy; whether early customers accept cash basis and manual import; whether viewer export must be separately revocable; what constitutes actual rate for processor FX and weekend reference policy; CSV/XLSX format samples; expected platform load and contractual RPO/RTO. Document decisions in ADRs and revise all affected files together.

## Stage 03 handoff
Design the full route inventory in 14 with realistic anonymized sample data, especially import preview, duplicate/error recovery, transaction provenance, transfer matching, obligation settlement, report incomplete/unreconciled states, owner/editor/viewer differences and mobile table alternatives. Validate usability with target owners/finance staff; do not depict unsupported live bank connection or statutory profit. Stage 03 can proceed using this architecture while commercial eligibility and finance review remain gates for launch.

## Stage 06 decision update

[ADR 0012](../adr/0012-reporting-stocks-and-capture.md) refines the original design: exact, native stock is never consolidated through a flow FX rate; the obligations stock has its own economic as-of and knowledge cutoff; temporary captures preserve reviewed evidence rather than claiming arbitrary historical reconstruction. CSV/PDF are requester-only and privately delivered after fresh authorization, not shared signed URLs. A true zero/fully settled row is different from unknown, out-of-scope or cancelled.

Stage 06 targets overview, three reports and protected exports; the [implementation report](../60_Stage_06_Implementation_Report.md) and [test record](../61_Stage_06_Test_Report.md) state actual verification. A green engineering release would neither enable Stage 07 implicitly nor prove accounting methodology, commercial eligibility or production operations.

### Stage 08 clarification to the release boundary

The later-stage [evidence-grounded read-only assistant](../73_AI_Assistant_And_Evidence_Specification.md) may explain existing typed financial facts but never supplies AI accounting assertions, novel postings or automatic classification. It does not establish live external-model readiness or amend the original 1.0 product promise. The [commercial handoff](../76_Stage_09_Handoff.md) is not implementation of subscriptions or approval to deploy.
