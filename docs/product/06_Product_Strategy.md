# Finora — Stage 01 product strategy
Decision record, 10 December 2026. Desk research only; no user research, real account connections, purchases or coding performed.

## Decisions
- International ambition, **one eligible launch market at a time**. Test English-language US service SMBs first *if* corporate/payment/provider eligibility is established; otherwise run CSV-based customer discovery with an accessible jurisdiction. Plaid/Tink coverage is neither global nor guaranteed for business accounts. [Plaid](https://plaid.com/docs/api/institutions/), [Tink](https://tink.com/faq/).
- Core customer hypothesis: 5–50 person service firm with multi-account, multi-currency finance manager and owner; value is reliable cash visibility, separately labeled operating surplus and obligations. Validate in interviews before claiming differentiation. Closest rival [Finmap](https://finmap.online/pricing) already offers many similar features.
- Initial method: cash basis for realized revenue/expense, separate obligations, original-currency account balances; no statutory accounts. Transfers, loan principal, refunds and processor payouts must never inflate revenue. Reference FX is for presentation with provenance and actual-rate override.
- MVP 1.0: secure collaborative company setup, statement import, review/reconciliation, multi-currency cash and operating reports, obligations, traceability. Version 1.1: first eligible read-only live integration and sync health. Version 2.0: deeper planning and accrual only on demonstrated demand. See [backlog](04_MVP_Feature_Backlog.md).
- Pricing hypothesis $29/$59/$119 with 14-day trial; quote integration economics before entitlement. See [model](05_Business_Model.md).

## Evidence and limits
Competitor pricing and feature pages, provider documentation and selected G2 customer reviews were checked on 10 December 2026. Pricing is region-specific and mutable; reviews are anecdotal. No claim of product-market fit, legal compliance, real-world data-connection feasibility for a Kyrgyzstan entity, or commercial unit economics is established. Detailed source links and qualification appear in [competitors](01_Competitor_Research.md), [positioning](02_Market_Positioning.md), and [integrations](03_Integration_Research.md).

## Unresolved decisions / evidence gates
1. Which jurisdiction can legally operate, contract with US customers, and accept recurring subscription payments? Obtain qualified local/cross-border advice and processor eligibility check.
2. Which 2–3 bank/processor sources do target pilot customers actually use, and which business accounts does provider support in production? Confirm exact institution + product + country and contract quote; never connect real accounts for desk research.
3. Do owners accept cash-basis operating surplus and separate commitments, or require accrual reports? Observe existing reports; obtain professional finance review.
4. Can 12+ qualified interviews and 2 paid pilot commitments validate weekly pain, onboarding time and price? Measure activation, reconciliation completion, report trust and 4-week retention.
5. What are exact data residency, retention/deletion, consent, security and incident obligations in selected market? Obtain legal/security review before production.

## Stage 02 — System Architecture recommendation
Design tenant-isolated transaction ingestion with immutable raw-source records, idempotent normalization, versioned classifications, paired transfers, separate obligations, reproducible FX snapshots and auditable reporting. Specify role permissions, encryption/key management, connector token handling, consent expiry, reconciliation and backup/restore. Model CSV as the first source and connectors behind a common import contract, but **do not implement a provider adapter until access and pilot bank coverage are confirmed**. Write finance invariants and threat model before implementation; review acceptance gates in backlog. Stage 01 ends here; no repository or application was created.

### Stage 08: assisted interpretation is not a subscription promise

Owners, Editors and Viewers can ask about their own authorized financial evidence. The useful product test is whether someone can trace a cash/operating result to the correct period, currency and sources, and recognize when the books cannot answer. Do not sell chat volume, external-model capacity or accounting assurance on the basis of a deterministic test. The [provider policy](../74_AI_Provider_Privacy_And_Evaluation_Specification.md) and [commercial launch decisions](../76_Stage_09_Handoff.md) keep provider eligibility, privacy, support, accessibility and billing distinct from engineering acceptance.
