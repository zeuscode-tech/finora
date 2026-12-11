# Finora — market positioning
Verified desk research: 10 December 2026. No customer interviews or conversion tests completed. Product and price observations: [Finmap](https://finmap.online/pricing), [QuickBooks](https://quickbooks.intuit.com/products/), [Xero](https://www.xero.com/us/pricing-plans/), [Float](https://floatapp.com/pricing-for-small-businesses).

## Segments and launch
1. **Primary hypothesis:** English-speaking, service-led SMB with 5–50 employees, 2–8 financial accounts, 2+ currencies, owner plus finance manager, 200–2,000 transactions/month; already exports statements and needs a weekly management view. Counts are proposed eligibility criteria, not market statistics.
2. Secondary: agencies, IT services and consultancies receiving cross-border payments; then multi-location service businesses. Exclude inventory-intensive and regulated accounting workflows initially.
3. Recommended first **commercial** launch: US-registered service SMBs with verified compatible data sources, through a limited English-language pilot. This is a hypothesis motivated by Plaid US/Canada coverage, not approval for a Kyrgyzstan-based company to access US production or bill via Stripe. Start CSV-only discovery/pilot wherever legally operable; choose the actual jurisdiction after entity, processor eligibility, data protection and provider contracts are confirmed. [Plaid institutions](https://plaid.com/docs/api/institutions/), [production access](https://plaid.com/docs/launch-checklist/), [Stripe countries](https://stripe.com/global).

## Problem and jobs to be done (hypotheses)
| Trigger | Job | Outcome / test |
|---|---|---|
| Accounts scattered across banks and processors | When a new week starts, show available cash and net movement by account and currency | Owner reconciles balances and trusts freshness |
| Bank inflows confused with revenue | When reviewing a month, separate customer receipts, transfers, borrowing and refunds | No double counting in management P&L |
| Bills due but not paid | When planning payments, show receivables/payables separate from actual cash | Owner understands runway and pending obligations |
| Team updates data | When delegating imports/classification, restrict edits and trace changes | Finance manager can explain every figure |

**Proposed value proposition:** “A defensible weekly picture of cash, operating result and upcoming obligations across accounts and currencies, with traceable source transactions.” Not a verified preference claim.

**Potential switching reasons to test:** less setup than accounting-first suites; clear import diagnostics and sync status; cross-source transfer matching; transparent rate and classification provenance; collaborative review. These are design goals, not established competitive advantages. Interview at least 12 qualified owners/finance leads across 2–3 countries; observe statement import and current reporting; ask for paid pilot commitment rather than only feature preference. Decision gate: ≥6 report repeated weekly pain, ≥4 complete own-data import and reconciliation, ≥2 agree to a paid pilot at proposed price (sample thresholds are internal hypotheses, not statistical proof).
