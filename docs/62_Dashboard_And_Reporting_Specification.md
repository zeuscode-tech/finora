# 62. Dashboard and reporting

This is the shared Stage 06 reporting contract. [Acceptance status](61_Stage_06_Test_Report.md) is recorded independently. The financial engine explains the numbers; the UI formats them. No UI path may calculate an authoritative total by summing a page of records.

## One reviewed scope

- Workspace overview: `/o/[orgId]/overview`. Detailed reports: `/o/[orgId]/reports/cash-flow`, `operating-result` and `obligations` under the same report prefix. Read from the corresponding organization-scoped dashboard/report endpoints in [OpenAPI](architecture/10_API_Specification.yaml).
- Economic date labels `from` (inclusive) and `to_exclusive` map to exact UTC instants in the workspace IANA zone. DST means that a local day is not always 24 hours. An elapsed current day must identify its actual cutoff and partial-day state; a previous completed interval needs both its dates and its own coverage. No 23:59:59 sentinel.
- The scope binds tenant, account IDs, display and bucket choices, interval, knowledge anchor, financial data revision, policy `cash-basis-frozen-flows-v1`, mode `native_and_base_flows`, algorithms and report type. At most 50 distinct applicable cash-account selections per ordinary engine read; no silently dropping excess accounts. Archive does not erase prior activity. A selected account that has not opened is inapplicable, not a zero-valued balance.
- Commitments have an inclusive business `as_of` date and a separate `known_at` instant. Organization-wide unpaid commitments are not attached to some bank account merely because the account was selected on the dashboard.
- Current figures are one coherent database view. A UTC timestamp, a global revision, a screenshot or a client token by itself cannot reconstruct arbitrary prior labels, relationships or FX. An exact, authorized captured copy is distinct from a fresh read. See [snapshot and export](63_Report_Snapshot_And_Secure_Export_Specification.md).

## Metric dictionary

| Display | Source and calculation | What must not happen |
|---|---|---|
| Opening stock, stock entered | [Account opening](33_Monetary_Foundation_Specification.md) plus eligible earlier native movements; separately show stock introduced by accounts opening during the interval. | Do not turn opening stock into sales or receipts. Do not first display an account as zero and then count its opening as ordinary movement. |
| Recorded inflows, outflows, net | [Signed posting](37_Transaction_And_Classification_Specification.md). Gross in = sum of positive eligible period postings; gross out = positive magnitude of negative postings. Net = in minus out. Pending excluded; original and dated compensation enter their own periods. | Do not count settlement/loan/transfer links as additional postings or delete both sides of a historical correction. |
| Native closing | In each currency: opening + stock entered + gross in − gross out. Account/group totals are native. | No converted stock headline using historical flow FX. Do not sum EUR and USD or present an illustrative portfolio value. |
| Known base flow | Frozen valuation of each posting at the selected financial revision, with posting-level rounding, followed by exact component allocation. | All rates missing ⇒ no known valued amount; a posting genuinely rounded to zero has a monetary zero. A missed rate does not erase native movement or become today's rate. |
| External known / internal / unresolved | Verified eligible relationship plus signed components. Same-currency internal transfer cancels only when both legs fall in the selected scope and period. Eligible external known net + internal net + unresolved net = recorded net in that currency. | One in-scope leg is not a complete internal movement. For cross-currency legs, show the frozen base translation separately; it is not an operating loss. |
| Nature | Existing policy assigns signed components to operating, financing, investing, nonoperating, transfer or unresolved. The nature bridge reconciles to the signed net of **valued** flows. | Borrowing and principal repayment are financing, not operating income/expense. A bank payout alone cannot prove gross sales or fees. |
| Cash-basis operating result | Accepted revenue components net verified customer refunds; expense components net verified supplier refunds. Surplus = operating revenue minus operating expense. Interest follows its actual allocation; categories and revisions come from evidence. | No accrual or tax claim. Unknown classifications remain unresolved; an incomplete known surplus cannot be advertised as improvement. Margin is null on incomplete scope or revenue ≤ 0. |
| Receivables / payables | [Commitment register](53_Obligations_And_Settlements_Specification.md), not cash. Group face, active settled and outstanding by direction and native currency at the given cutoffs. Cancelled face is distinct from settled face. | Never infer revenue at issue or infer cash on attach/release. A settlement's agreed execution conversion does not establish portfolio FX. |
| Aging | Outstanding eligible items enter one band: future due, due today, 1–30, 31–60, 61–90, 91+ days late, or unscheduled. Use local calendar dates. Exclude cancelled/settled items from outstanding aging. | Do not call a missing due date zero days late. Never mix receivable with payable automatically to produce a net cash value. |
| Comparison / delta | Use comparable period, money type, currency, scope and policy. Show actual periods and each one's own completeness; valid percent change also needs a meaningful nonzero denominator. | No invented trend on missing or incomplete evidence, incompatible units or zero denominator. Never calculate a financial percentage from chart pixels. |

The decimal string and native minor-unit precision are authoritative. Aggregate may exceed one posting’s allowed magnitude. Chart coordinates are display-only: if the result is unplottable safely, retain the exact labeled accessible table. A gap is not an interpolated zero. A complete bucket under a covered parent period is not an independently signed reconciliation of that bucket.

## Reason-to-action guide

Native reconciliation and reporting completeness answer different questions. A bank observation can match a figure while source coverage remains unknown. Conversely, native reconciliation can be sound while a frozen valuation or classification is unavailable. Keep count, affected account, period and check identifiers with each reason. Wording for a newly encountered code must preserve the literal code rather than pretending to know its cause.

| Engine signal | Meaning and practical next step |
|---|---|
| `SOURCE_GAP`, `OBSERVATION_MISSING`, `REVIEW_REQUIRED` | Coverage/range, independent observation or confirmation is missing. Open the affected saved reconciliation or the organization's Reconciliation register. Show exact gap interval where recorded. An operator attestation is not independent bank certification. |
| `VARIANCE` | Signed observed closing minus expected native closing. Investigate the account and its source rows. Never add a balancing entry or classify this as expense. |
| `STALE_EVIDENCE`, `REPORT_EVIDENCE_CHANGED` | A prior native check or report evidence changed. Keep the captured result and point to a fresh review. A historical variance is not automatically a current one. |
| `FX_MISSING`, `UNSUPPORTED_VALUATION`, `FX_EVIDENCE_CHANGED`, `TRANSFER_FX_UNAVAILABLE` | Inspect the affected posting, FX register and transfer links as relevant. Owner/Editor may resolve a supported case; Viewer can inspect. Retain missing count/known subtotal and native value. |
| `UNCLASSIFIED`, `UNSUPPORTED_CLASSIFICATION`, `COMPENSATION_UNRESOLVED` | Open transaction/source evidence and its classification revision. Pending or unsupported split is not guessed from sign or prose. A correction is separately dated. |
| `TRANSFER_UNMATCHED`, `REFUND_UNRESOLVED`, `LOAN_UNRESOLVED`, `PAYOUT_UNRESOLVED` | Inspect Transfers, Refunds, Loans or the processor posting and its source. The relationship explains cash that already exists; never manufacture a leg. |
| `NO_APPLICABLE_ACCOUNT` / genuinely empty workspace | Distinguish “not open in this interval” from “no accounts” and “open but no movement.” Show the relevant date/account action; don't manufacture a reassuring green zero. |

## Product design and visual fidelity

The source is [Finora Product Design](https://www.figma.com/design/yge8b047D29ZT1aTnlbrBc); the [Stage 03 screen inventory](design/20_Screen_Inventory.md), [design system](design/19_Design_System.md), [handoff](design/22_Developer_Handoff.md) and [fixture](design/24_Demo_Financial_Fixture.md) define the intended hierarchy. All frame IDs below were checked against the inventory. A fresh read-only attempt to open **4:168** reached the correct file title; the Figma viewer reported unsupported/disabled WebGL before the canvas rendered. The other listed frames are inventory references, not fresh visual comparisons. Earlier Starter PNG restrictions remain historical context. No original Figma file was modified or duplicated. **No pixel-parity or full WCAG claim.**

| Surface | Original node IDs | What matters on the real product |
|---|---|---|
| Overview | `4:93` empty, `4:168` complete, `4:278` incomplete, `4:371` unreconciled | Scoped period and status before numbers; real next action; separate stocks/flows, variance and corrective link. |
| Reports | `7:328` cash flow, `7:427` operating result, `7:526` incomplete, `7:614` obligations | Scope survives drilldown; charts have exact tables; aging is separate from cash. |
| Export | `7:698` states, `13:437` processing, `13:462` ready, `13:487` expired, `13:509` denied | Actual persisted states and real authorized download. No digest, key, token or expired URL confers access. |
| FX and permissions | `15:82` EUR incomplete, `15:241` EUR complete, `8:335` Viewer | EUR stock remains EUR. Viewer can export their own scoped report but cannot correct financial evidence. |
| Mobile | `8:49` dashboard, `8:143` report | Compact primary answer first; progressive evidence, visible units, focus restoration, no horizontal page scroll. |

Test rendered UI at **1440, 1280, 768 and 390 CSS px**. Financial labels must be readable without hover; date and currency units stay visible at narrow widths. Use existing shell, light surfaces, semantic teal/amber/error tokens, tabular numerals and visible focus. Recharts 3.8.0 is already pinned in the accepted frontend; reusing it is different from adding a new finance calculation. A scoped table may scroll inside its own region. Check keyboard navigation, focused dialogs, focus return, semantic labels, text-bearing statuses, retry and cleared state after organization switch. The actual screenshots/journeys and measured limitations must come from [the test record](61_Stage_06_Test_Report.md), not these design notes.
