# Finora — MVP backlog and financial semantics
Decision proposal 10 December 2026. This is management reporting, not statutory books or tax advice.

## Method
Start with **cash basis for realized operating performance**, plus a separate commitments register for unpaid receivables/payables. Label the result **cash-basis operating surplus**, not accrual net profit. Cash basis cannot infer earned revenue from a deposit or unpaid invoice; classification is reviewed by a human. Opening balances, fees, owner capital, asset purchases, loan principal and FX effects must be explicit. Later accrual reporting needs invoices, recognition rules and reconciliation; do not silently call cash surplus profit.

| Event | Cash movement | Revenue / expense | Other treatment |
|---|---|---|---|
| Customer payment | Cash in | Operating revenue when classified | Refund reverses linked revenue; partial refunds supported |
| Supplier/staff payment | Cash out | Operating expense when classified | Refund reverses linked expense |
| Own-account transfer | Cash in/out across accounts | Neither | Pair legs, FX and fees separately; unmatched legs flagged |
| Loan drawdown | Cash in | Neither | Principal liability increases; interest is expense when paid |
| Loan repayment | Cash out | Principal neither | Split principal and interest |
| Outstanding bill/invoice | No cash until settlement | Neither under chosen cash basis | Separate obligation with due date, counterparty, status and partial settlement |
| FX conversion | Two currency movements | Neither | Actual execution rate and fee; reference translation gain is separately labeled, never operating sales |

## Priorities and releases
| Priority | MVP 1.0 (controlled pilot) | Version 1.1 | Version 2.0 |
|---|---|---|---|
| Must Have | Registration/login, company + base currency/timezone, roles owner/editor/viewer, account registry and opening balances, CSV/XLSX preview/mapping/import/reimport dedup, transaction classification/review, manual entries, transfers/refunds/loans, unpaid obligations and partial settlement, cash flow and cash-basis operating report, account reconciliation/status, FX provenance and manual override, period filters/export, audit trail, encryption, backups, tenant isolation | One **verified** read-only bank or processor connection with consent/reconnect/revocation, sync health, dedup and error recovery; mapping rules; invitation lifecycle | Multi-entity consolidation and accrual methodology only after demand and finance review |
| Should Have | Import templates for 2–3 common formats, bulk review, anomaly flags based on deterministic rules, onboarding checklist | More formats and second verified connection, scheduled reporting, budgets vs actual, 13-week simple cash projection | Approval workflows, deeper scenario planning |
| Could Have | Saved category templates | AI suggested classification with evidence and human acceptance, optional accountant viewer | Natural-language insights after auditability and evaluation |
| Won't Have | Tax filing, official financial statements, inventory, CRM, payments, automatic worldwide banks, AI-generated accounting assertions | Same exclusions | No commitment without new research |

**Release interpretation:** automatic financial data collection is confirmed product scope, but **not falsely claimed for MVP 1.0**. A production-commercial MVP must not be marketed as automated until at least one permitted live connector passes the 1.1 gate. The CSV-first 1.0 is a paid-pilot candidate only if customers accept its explicit limitations.

## Complete journey
1. Register, verify email, create company, select base currency, timezone and reporting start date; invite editor/viewer with least privilege.
2. Add cash/bank/processor accounts with source currency and verified opening balance/date; choose available connection by country/account type. In 1.0, show import; in 1.1, authorize one eligible read-only connector via provider consent. Unsupported banks get import path, never fake connected state.
3. Upload statement, choose account and period, map date/amount/currency/description/ID columns, preview errors and duplicates, confirm import. Store immutable source and normalized transaction with import batch; allow rollback/correction audit.
4. Review uncategorized entries, link transfer pairs, separate Stripe/PayPal gross receipts, fees and payouts where source permits; tag loans, owner contributions, refunds and obligations. Flag missing information rather than infer profit.
5. Reconcile opening balance + movements to closing balance per account/currency; inspect missing periods and sync freshness. Show dashboard only with period, source coverage and unreconciled warning.
6. Generate cash flow (in/out, net, balances by currency), cash-basis operating surplus (revenue − operating expenses), category trend, obligations due/overdue; export with source and FX method. Share read-only access, fix classification with audit history.

## Acceptance gates
For a representative fixture containing transfer, fee, loan, partial refund, partial obligation and two currencies: no double-counted revenue; imported duplicates skipped with review; accounting identity opening + net movement = closing per account; display original amount, base equivalent, rate/date/provider; export agrees with displayed report; unauthorized tenant/user cannot read data; backup restore exercised. Finance professional reviews semantics before paid pilot.

### Stage 08 qualification of the optional assistant item

The [read-only evidence assistant](../73_AI_Assistant_And_Evidence_Specification.md) is optional; the CSV-first 1.0 commitment above is unchanged. Explaining an already reviewed suggestion is not creating a new AI classification or applying it. Local or synthetic acceptance is not real-model quality or eligibility for a paid product. Defer novel category suggestions, external processing of customer data and customer entitlements to separately authorized decisions.
