# 09 — Financial engine specification
Design only. Cash-basis operating results are **not accrual net profit**. Financial methodology must be reviewed by qualified finance professional before a paid pilot. All calculations use Python Decimal / PostgreSQL NUMERIC, never binary float.

## Posting rules and formulas
Every posted Transaction has signed amount in its account currency, status `posted`, `effective_at` UTC, and classification version. Account currency equals transaction currency; a source in another currency must have documented conversion to account currency and original source amount retained. Pending entries do not affect balances. Account closing balance at `t` = latest opening balance at `t0` + sum posted signed movements `(t0,t]`; opening balance is a stock and never a revenue event. Do not add transaction lines twice when both bank and processor accounts show a payout.

Categories have mutually exclusive kinds: `operating_revenue`, `operating_expense`, `nonoperating_cash`, `transfer`, `loan_principal`, `owner_equity`, `asset_purchase`, `refund_revenue`, `refund_expense`, `unclassified`; interest and processor fees are operating expenses only when explicitly assigned by policy. Per reporting period, operating revenue = sum customer receipts classified operating_revenue − linked customer refunds (refund_revenue). Operating expense = absolute paid operating expenses − linked supplier refunds (refund_expense). Surplus = revenue − expense. Margin = surplus / revenue × 100 only for a complete scope and revenue >0; otherwise null/undefined. Never infer a category from amount sign.

Cash inflow/outflow = positive/absolute negative posted movements by account, including transfers and loans, displayed with cash-flow nature; net = inflow − outflow. Across owned accounts in same currency, paired transfers cancel; incomplete pair is labeled pending match. Cross-currency totals require immutable base-currency valuation per leg at respective effective date; do not assume base totals cancel: difference is FX translation/rounding, separate from operating result. The Stage 05.3 execution field is **outgoing units per incoming unit** (absolute outgoing amount / incoming amount); fees are separate. Stage 05.4 reporting quotes use **target per source**; never reuse a number backwards without explicit exact derivation. For transfer fee, distinct negative transaction classified operating expense under approved policy; if fee netted from received amount, split from gross only with source evidence or mark uncertain. Show original-account movement separately.

Refunds link to original revenue/expense; their cash movement belongs to refund period, not retroactive edit of original cash-basis period. Loan drawdown and principal repayment are financing cash, never revenue/expense; repayment may link separate interest transaction classified expense. Owner contribution/withdrawal are financing/equity cash, neither operating result. Asset purchase is investing cash, not operating expense under chosen management policy; depreciation not in 1.0. Processor customer charge and fee must be distinct when source data allows: gross customer receipt +100, fee -3, payout -97 in processor account and +97 bank; only +100 revenue and -3 expense. If only net payout observed, classify `unclassified` until evidence of gross and fee; do not invent gross revenue.

Obligation amount, due date and currency are informational and never recognized as cash/result until linked posted settlement(s). `outstanding = original amount − sum valid settlement allocation`, require 0 ≤ allocated ≤ original; settlement currency matching obligation currency or explicit actual execution rate and amount in obligation currency. Receivable settlement points to classified revenue receipt, payable to classified expense/payment or appropriate loan/asset classification. Obligations can remain open/partially settled/settled/cancelled; cancellation is not cash.

## FX policy
Organization base currency selected at creation and immutable after any posting (new reporting entity required to change). Store ISO 4217 code and exponent snapshot (including zero/three-decimal currencies). Monetary `NUMERIC(24,8)` enforces currency minor-unit input for actual cash unless source currency supports additional precision; retain raw source text. FX `NUMERIC(30,14)` strictly positive, directed `from→to`; base report rounds **each individual valued posting once** to base minor unit using ROUND_HALF_EVEN, then sums those posting values. Rate source order: confirmed actual rate for currency exchange event; otherwise approved historical reference provider/date; otherwise user-entered override with reason; missing => no base equivalent and report incomplete. Never substitute current rate. Persist rate ID/value/date/source/version and valued base amount per posting; corrections create a new revision and do not mutate issued export. FX translation effect = sum base-valued transfer legs, shown outside operating surplus, possibly including timing/rate spread; it is not realized accounting FX profit. If material, require finance review. No weekend backfill silently: rate source may publish previous business day; expose effective publication date and method, obtain approval.

## Report completeness
Status `complete` requires no unclassified posted entries in report scope, all required historical FX valuations, no missing account periods, reconciled balance snapshots for accounts in scope, no unresolved payout/transfer pair that could double count. `incomplete` includes reason codes `UNCLASSIFIED`, `FX_MISSING`, `SOURCE_GAP`, `TRANSFER_UNMATCHED`, `PAYOUT_UNRESOLVED`; `unreconciled` additionally when closing balance variance !=0. Reports show known subtotal only with incomplete badge, affected accounts and source links; no misleading complete margin. Query by organization, period, account scope, classification revision; export contains same query and revision fingerprint.

## Exact fixtures (USD base)
A USD bank opens at 1,000. Posted: customer +200 revenue; supplier -80 expense; loan +300 principal; transfer -100 to owned USD cash account which receives +100; loan repayment -55 split -50 principal and -5 interest; customer refund -20; supplier refund +10. USD bank closing = 1,255; owned cash opens 0 and closes 100; aggregate cash = 1,355 (starting 1,000, net +355). Operating revenue 180, expense 75 (=80+5−10), surplus 105, margin 58.333333...% (display 58.33%). Cash movements across both accounts: gross inflows 610 (=200+300+100+10), gross outflows 255 (=80+100+55+20), net +355. Transfer contributes zero group net. Loan principal contributes zero surplus.

Processor example: opens 0, gross sale +100, fee -3, payout -97; bank +97. Processor closes 0; bank rises 97; revenue 100, expense 3, surplus 97. A receivable 120 settled by linked +40 then +50 payments leaves 30 outstanding; no extra 120 revenue. A EUR bank opens 0 and receives EUR 100 customer payment; dated historical reference EUR→USD 1.10000000000000 produces USD 110.00 revenue, EUR 100.00 cash. If rate missing, EUR cash is shown, USD revenue subtotal flagged incomplete. Cross-currency transfer USD account -110, EUR account +100 at actual execution 1.10: no operating result; if source shows separate USD -2 fee, expense 2, USD -112 cash and EUR +100; base transfer legs sum 0 at actual rate, fee -2.

## Provenance
Each report row references posted transaction IDs, classification version IDs, FX snapshots, source import record or manual-entry audit event, and reconciliation snapshot. Amounts are exact before display formatting; report equation and policy version recorded. No period report is certified by this design alone.

Stage 05.4 delivery: [frozen flow valuation policy](../45_Historical_FX_And_Valuation_Specification.md). The permitted historical reference policy is exact-day direct only; no carry-forward, reference inverse or triangulation. Manual corrections supersede without overwriting. Stock valuation/reconciliation and reports remain future work.


### Implemented Stage 05.5 amendment
Statement rows post at most one authoritative signed movement; skipped references, closing stock and snapshots never create cash. Rollback appends distinct opposite events, leaving historical native positions and FX evidence intact. See [ADR 0009](../adr/0009-statement-imports.md) and [operation/retention limits](../49_Statement_Import_And_Deduplication_Specification.md).

### Stage 05.6 qualification

For ordinary commitments, an eligible positive revenue receipt or negative expense/asset-purchase component can be allocated. Loan principal, confirmed refunds on that component and transfer/payout legs are excluded. Linkage never posts cash. Preserve two independent capacity caps and never derive a settlement execution rate from a reporting FX quote. [Details and limits](../53_Obligations_And_Settlements_Specification.md); [ADR 0010](../adr/0010-obligations-settlements.md).

### Stage 05.7 boundary

The existing account-as-of API remains inclusive. Native reconciliation uses a separate half-open `[start,end)` window and gross positive outflow magnitude, independent of reporting FX, with exact source and knowledge evidence and immutable review decisions. See the [period and coverage specification](../57_Reconciliation_And_Coverage_Specification.md) and [Stage 06 handoff](../59_Stage_06_Handoff.md). A native reconciliation is not a certification of complete base-currency performance or a stock conversion.

## Stage 06: explaining a number

For reporting, use the half-open local-date period rather than changing the legacy inclusive account-as-of endpoint. Present opening, stock introduced by accounts opened during the period, posted inflows/outflows and closing as distinct terms. A posting with missing historical valuation still changes native cash; its base effect is unknown, not zero. A valid value rounded to zero is not a missing observation. Displaying cash in one account's currency never converts another account's stock. The engine compares like scopes and suppresses percentage comparisons for incomplete or nonpositive denominators.

Gross includes both recorded legs. Only verified, in-scope relationships establish internal versus external amounts. A cash-basis operating result follows eligible component classification/revision and verified refund direction; it does not include loan principal, stock, internal transfers or debt face. Current and captured results have different knowledge instants. See the [metric-to-evidence guide](../62_Dashboard_And_Reporting_Specification.md) and [literal synthetic fixtures](../61_Stage_06_Test_Report.md).

## Provider source evidence (Stage 07)

Provider observation is outside the money engine. A reviewed final movement
uses existing posting and valuation rules, native exponents and immutable
classification history; pending, excluded and duplicate reference rows do
not post. Provider approval consumes a scoped version and an explicit decision.
A correction preserves original money and source evidence, then uses a new
dated compensation only subject to the same financial dependencies. Missing FX
remains missing, never a guessed base value. See [source review policy](../68_Provider_Ingestion_Deduplication_And_Automation_Specification.md).
