# ADR 0012: report native stocks, value flows by posting and export a reviewed snapshot

**Decision for Stage 06.** Acceptance is separate: [Stage 06 test report](../61_Stage_06_Test_Report.md).

## Context

The existing financial engine can explain a signed posting and its frozen valuation, not a closing exchange rate for a balance. The old planned dashboard schema risked labeling an incomplete base-valued subtotal as a consolidated cash balance. The old planned obligations endpoint accepted an account filter even when nothing had been paid to that account. The old planned export status described a signed download URL that could outlive a revoked membership.

## Decision

1. Show applicable native opening, stock introduced during the interval, movement and closing by account and by like currency. A same-currency total is labeled with that currency; if the scope holds several currencies there is no scalar consolidated closing. Base-valued historical flows use the exact posting-level revisions and allocation policy of Stage 05.7. They are never a valuation of stock. Missing FX is not zero.
2. Cash dates are local labels for a half-open UTC interval; commitment outstanding is an independently labeled as-of stock across the organization. A cash-account filter does not assign unpaid receivables or payables to a cash account. A settlement link uses cash already posted; release does not refund.
3. Read the authoritative financial projection first. Capture the reviewed query, exact ordered source evidence, semantic versions and projection together under one database consistency boundary. A current review precondition is not an immutable snapshot or a substitute for permission. An incompatible or expired history request must not silently turn into a current report.
4. Authorize export at request, execution, status and same-origin download. Private artifacts are requester-scoped, encrypted and short-lived. An expiring current-access check is not a link that can be forwarded to give another person access. Previously downloaded data cannot be remotely recalled.

## Rejected shortcuts and consequences

- Converting each ending balance at its latest transaction rate would make two identical stocks look different based solely on payment history. An approved as-of stock FX policy, independent source and missing-rate rules are future decisions.
- Adding face amount and settlement proceeds to cash would count the same money twice. Group outstanding stocks by native currency and direction, not as mixed-currency assets or income.
- Re-running current calculations when a worker eventually renders an export can silently change the financial answer. Drift at capture requires deliberate review; later classification or exchange-rate corrections do not overwrite a captured result.
- A drawer showing the first evidence page does not prove a total or provenance. Counts, totals and digest cover the complete ordered population; continuation is scoped and bounded. A current dashboard is not an assurance of bank coverage, profit under accrual accounting or future performance.
