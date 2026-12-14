# Stage 06 handoff: the internal financial read boundary

This is a handoff design for the reconciliation candidate, not permission to begin Stage 06. Do not wire a public report against an unaccepted candidate. Consult the [05.7 test record](56_Stage_05_7_Test_Report.md) and [whole-core gate](58_Stage_05_Financial_Core_Final_QA.md).

## Private input and output

`apps.finance.financial_engine.read` accepts an authenticated, currently authorized user, organization, 1–50 distinct explicit accounts, UTC-aware start and exclusive end, policy/currency mode and optional saved check IDs, knowledge instant and evidence cursor. Supported mode is `native_and_base_flows`, with policy `cash-basis-frozen-flows-v1`. Evidence pages contain at most 50 entries. A current evidence cursor rejects drift; each call still evaluates the full scope and is not a production SLA. A current read uses a consistent database view. An arbitrary prior timestamp does not establish what data was then known. Historical reads use verified pins only; independently created account checks cannot be mixed when there is no shared knowledge instant, data revision and timezone. Return unavailable instead of substituting current labels or valuations.

| Result part | Meaning |
|---|---|
| `scope` | Tenant, sorted accounts, window, timezone, mode, policy, revision and distinguishable knowledge time |
| `accounts` | Individual native opening, inflows, outflows, net and closing; an explicitly non-applicable pre-opening account is not a zero balance |
| `native` | Individual currency groups, exact signed flows and stocks, plus `stock_entered` when an account opened within the requested period |
| `base_flow` | Flow valuation only: known historical subtotals, affected/missing postings and source revisions; no converted closing balance |
| `issues`, check flags, status | Distinguish native source/variance/review freshness from missing valuation, relationship/classification and reporting issues |
| Paged source trace/digest | Immutable posting/source and component/valuation keys, relationship links and settlement context; use stable scoped continuation, not a new query with different facts |

Do not sum currencies or represent undisclosed/unavailable money as zero. Do not treat a known subtotal as complete. No operating margin for incomplete scope, or with revenue not greater than zero. Reclassifying or releasing an allocation does not change the cash ledger or silently revalue a historical flow. A reviewed native check is not independent bank evidence and does not prove reporting completeness.

## Next-stage decisions, not implemented here

- Define the authorization, memory and latency constraints of the actual Stage 06 queries and reference which exact evidence outputs feed each metric.
- Design explicit stock valuation at one as-of date/version if consolidated stock is requested; flow FX is not stock FX.
- Review provider rights/attribution and choose qualified finance review for classification, refunds, interest, processor payouts, FX translation and operating margin labels.
- Complete UX acceptance of reporting and exports, privacy and retention review, real production backup/restore and KMS, independent access/a11y, and paid pilot eligibility separately.
