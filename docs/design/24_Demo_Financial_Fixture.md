# 24 — Canonical demonstration financial fixture

**Stage 03.1, 10 December 2026.** This is sample data for design, derived from [09_Financial_Engine_Specification.md](https://chatgpt.com/library?file_id=libfile_349b906e146c8191a5d76bf7915bac01&account_id=personal). Dates, names, import row IDs and period are design assumptions; the Stage 02 amounts and policies are authoritative. The sample is not a live company record and has not received professional financial approval.

## A. Primary USD ledger — Northstar Studio

Organization base USD; reporting period **1–10 January 2026** in organization timezone. Bank account USD starts 1 Jan at 1,000.00. Cash drawer USD starts at 0.00. Each row is a posted account movement; the loan repayment is one signed bank transaction with two classification allocations. No other EUR, processor, obligation or cross-currency rows are included in the following dashboard/report totals.

| Ref | Date | Account | Movement USD | Classification | Operating effect USD | Source |
|---|---|---|---:|---|---:|---|
| A1 | 2 Jan | Bank | +200.00 | Customer receipt / revenue | +200.00 revenue | January bank statement row 1 |
| A2 | 3 Jan | Bank | −80.00 | Supplier payment / expense | +80.00 expense | Row 2 |
| A3 | 4 Jan | Bank | +300.00 | Loan drawdown / principal | 0.00 | Row 3 |
| A4 | 5 Jan | Bank | −100.00 | Internal transfer out | 0.00 | Row 4 |
| A5 | 5 Jan | Cash drawer | +100.00 | Matched internal transfer in | 0.00 | Separate cash account manual entry, linked to A4 |
| A6 | 6 Jan | Bank | −55.00 | Principal 50.00; interest 5.00 | +5.00 expense | Row 5, one movement, two allocations |
| A7 | 7 Jan | Bank | −20.00 | Customer refund linked to A1 | −20.00 revenue | Row 6 |
| A8 | 8 Jan | Bank | +10.00 | Supplier refund linked to A2 | −10.00 expense | Row 7 |

The bank statement import contains **nine source rows**: seven new bank movements A1–A4/A6–A8, one duplicate of A1 skipped, and one invalid amount blocked. A5 belongs to a separate account and is entered manually in this demo. Preview shows `7 import / 1 skip / 1 blocked`; confirming the batch posts only the seven valid bank movements. A subsequent manual cash entry A5 and matched transfer make the two-account result complete. The blocked row is not a financial posting. The prototype compresses processing time; actual job state comes from the API.

### Independently calculated expected values

- Bank movement = 200 − 80 + 300 − 100 − 55 − 20 + 10 = **+255.00**; closing = 1,000 + 255 = **USD 1,255.00**.
- Cash drawer movement = +100; closing = **USD 100.00**. Starting group cash = **USD 1,000.00**; closing = 1,255 + 100 = **USD 1,355.00**.
- Gross inflows across accounts = 200 + 300 + 100 + 10 = **USD 610.00**. Gross outflows = 80 + 100 + 55 + 20 = **USD 255.00**. Net = 610 − 255 = **USD 355.00**.
- Operating revenue = 200 − 20 = **USD 180.00**. Operating expense = 80 + 5 − 10 = **USD 75.00**. Cash-basis operating surplus = 180 − 75 = **USD 105.00**. Margin = 105 / 180 × 100 = 58.333…%, displayed **58.33%**.
- A4/A5 transfer nets to zero at organization level; A3 drawdown and A6 principal allocation have zero operating effect. Interest is explicitly assigned operating expense under the sample policy.
- Reconciliation as of 10 Jan: opening bank 1,000 + movement 255 = calculated/observed 1,255, variance 0. An alternate **unreconciled state** observes 1,254, variance −1; it is a deliberately separate exception, not the complete scenario.

Cash-flow report should show gross 610 / 255 / net +355 and close 1,355. If displaying cash-flow nature, customer/supplier/interest operating net = +105, financing +250 (300 drawdown −50 principal), and transfers 0; sum +355. Do not label this decomposition accrual profit.

## B. Separate receivable/payable register example

Sample receivable **USD 120.00**. Linked settlements +40 and +50 leave **USD 30.00** outstanding; a later +30 fully settles it. The face amount is informational and is not added to cash or revenue. The settlement cash transactions belong to this **separate scenario**, not A's bank and operating totals. A sample payable of USD 80, if displayed, is likewise a separate unpaid register line and has no current cash expense. Avoid combining these with A's dashboard unless all postings and totals are recomputed.

## C. Separate processor example

Processor USD opens 0. Customer gross +100 revenue, processor fee −3 expense, payout −97 in processor account and +97 in bank. Processor closes 0; bank rises 97; revenue 100, expense 3, surplus 97. Net payout alone does not prove gross revenue or fee: show unresolved/incomplete and request evidence. These rows are excluded from A.

## D. Separate EUR and FX examples

EUR bank opens 0 and receives **EUR 100.00** customer payment on 9 Jan. The Stage 02 example uses an approved historical reference EUR→USD **1.10000000000000**, producing **USD 110.00** base equivalent and EUR 100 native cash. The Figma recovery branch instead demonstrates a **manual historical override** of the same rate, with a bank advice and required reason. It has distinct provenance; the two rate sources are alternatives, not simultaneous rates for one posting. If the historical rate is missing, base equivalent is blank and affected report incomplete; do not use today's rate. These rows are excluded from A.

Cross-currency transfer example: USD account −110, EUR account +100 at confirmed execution rate 1 EUR = 1.10 USD. Optional separately evidenced USD fee −2 makes source total −112 and operating expense +2 under the sample policy. This is distinct from both A's same-currency transfer and the EUR customer receipt example.

## Screen boundaries and labels

Use a visible **Sample data · Northstar Studio** cue. Complete USD dashboard, accounts, transaction list, cash flow, operating result and reconciliation use A only. Obligation screens use B; processor warning uses C; FX and cross-currency screens use D. The incomplete report presents two **separate** choices: A with A6 allocation pending (known revenue 180, known expense 70, final surplus withheld), and D with EUR historical FX missing. These are never summed as a complete company report. Import screens use A bank rows only. Source transaction evidence and report revision are linked conceptually; Figma prototypes contain demonstration identifiers, not real database IDs.
