# Reconciliation and coverage

## Invariants

Reconciliation is a check about one native account and one elapsed period. Cash authority is the immutable opening stock plus eligible signed transactions. An observation, coverage declaration, relationship, exchange-rate valuation or obligation settlement cannot post cash. No balancing entry is ever generated from a difference.

Use a timestamp interval `[period_start, period_end)`. Opening includes stock and movements strictly before the start; at-start movements are in the period; at-end movements belong to the next period. Period inputs preserve the reporting timezone and its local dates; local-date day boundaries are midnight in that zone, not a fixed 24 hours or 23:59:59. Ambiguous/nonexistent local inputs must not acquire an invented order. The older account ledger remains inclusive and unchanged.

- **Inflows** are the sum of positive eligible period movements; **outflows** are the positive magnitude of negative period movements.
- **Expected closing** = period opening + inflows − outflows. **Variance** = independently observed closing − expected closing. Positive variance means the observation exceeds the ledger.
- A missing observation produces null observed and null variance, never zero. No binary floating point in money calculations. Aggregates may legitimately exceed the maximum amount of a single posting.
- Pending rows are excluded. A voided original remains a historically dated fact, with the separate posted compensation included only as it enters the economic interval. Opening stock is not period revenue.
- A knowledge instant describes which facts were available when checked. It is not an economic cutoff; an earlier-effective transaction recorded later may require a new check, never an edit to an old one.

## Arithmetic, coverage and review

| Closing evidence | Coverage | Human decision | Result |
|---|---|---|---|
| Missing | Any | Any | Incomplete; arithmetic unknown |
| Observed differs | Any | Investigate | Unreconciled; signed difference |
| Exact match | Unknown, gap or unresolved source | Any | Matched arithmetic, incomplete reconciliation |
| Exact match | Scope-complete and attested | Not yet confirmed | Matched and awaiting review; incomplete |
| Exact match | Scope-complete and attested | Authorized/reviewed, current | Reconciled for this recorded native account/period, not independently bank certified |

Evidence is scoped to an account and explicit time range. A filename, earliest/latest row, duplicate skip or balance match is not coverage. Invalid exclusions demand explicit support for treating them as non-movements, or the gap remains. A zero-activity period still needs documentary/manual evidence. Retention of normalized evidence is distinct from availability of original encrypted documents.

No Stage 05.7 artifact authorizes claims about statutory financial accounts, full reports or independent bank certification.

## Dependency policy

| Change | Current native check | Reporting/provenance |
|---|---|---|
| Backdated posting or confirmed import within the opening/period stream | Re-evaluate; never rewrite saved totals | Re-read classification, valuation and source in matching knowledge scope |
| Pending posting | Not cash until eligible; unresolved evidence can still affect coverage | Never count as verified flow |
| Void and separately dated compensation, including eligible import rollback | Check original and compensation against each economic cutoff; rolled-back batches cannot alone back active coverage | Keep original pins and the compensation, never erase the source or classify compensation from its sign |
| Coverage declaration, correction or withdrawal; a new batch or outcome relevant to its scope | Re-check source coverage with current evidence | Preserve previous normalized result and actor attribution |
| Retention of original and raw bytes | Does not by itself change signed cash; surface availability explicitly | Preserve normalized lineage, never claim original raw data can be reconstructed |
| Independent observation or correction | Re-check the selected boundary/source, which is not money movement | Prior immutable observation remains available |
| Account archive | No new write on archived account; history can still be read by authorized members | Previously frozen facts keep their dates and meaning |
| Transfer/refund/loan correction or obligation attach/release | No additional cash; independent native arithmetic | Relationship/commitment evidence changes; old pins remain traceable |
| Classification or valuation correction | No change to signed native amount | Re-evaluate report readiness and use appropriate frozen revisions |
| Organization timezone or membership change | Preserve stored timestamps, date labels and historical calculation; verify current authorization and preview scope anew | Changed authorization never grants replay; no historical re-dating |

A conservative freshness guard may require repeating a preview after unrelated changes. This is safer than passing a stale operator review; it must not turn unrelated accounts into reconciled accounts.

## Accepted source evidence and limits

An explicit manual assertion requires an account, window, source reference and reason; it can describe zero activity and never claims independent bank verification. A statement assertion is scoped to one completed batch and a frozen preview/outcome digest, and must enclose all of its owned movements. A skipped-only file cannot contribute coverage. Invalid excluded outcomes remain a gap until the operator explains their nonmovement disposition for that exact preview; an invalid-only source may document a disposition but cannot cover an interval on its own. An undated, unresolved exception without an explicit statement period can affect the full selected same-account period. Pending confirmed/processing imports are unresolved; drafts and failed uploads are warnings, not financial evidence.

Adjacent/overlapping eligible ranges are unioned; exclusions are subtracted. Saved scope, gap and source evidence is independently anchored to account and eligible declarations. PostgreSQL checks the actual ranges and anchor consistency; the authorized service decides source exception semantics, expiry, staleness and digest canonicalization. An original availability flag records deadlines/purge metadata, not a live blob fetch. Archive/expiry does not erase normalized source IDs. Another same-account source or retention change can conservatively stale the current check, even if the signed money is unchanged.

Correct/withdraw a declaration using the original interval, a fresh current fingerprint and a reason; if the dates need to change, withdraw then make a new scoped declaration. A backdated posting entering the original coverage view can require fresh review, including where it changes opening. Classification or FX correction alone does not change coverage or add cash.

## Immutable drilldown

The decision chain preserves one ordered sequence across posting, relationship and coverage evidence rather than re-reading mutable relationships. Posting references pin the original cash/source, exact amounts, component revision and frozen valuation. Separate relationship rows hold at most 25 ordered lifecycle events for a posting; a history with more events has more rows, not a truncated source list. Coverage records retain the scope, original declaration/preview/version and actual gap boundaries. The database seals evidence position/count and verifies core anchors; the authorized service verifies canonical digests and recreates historical calculations from saved facts rather than replacing them with a recomputation of today's ledger.

The default history view may flag that a check needs freshness verification after a source/workspace change. Open detail for the exact scoped status. Saved amounts and historical operator assessment are never overridden by the list warning. Evidence cursors are user/scope-bound and fail with a typed stale error on revision changes. Refreshing a page does not silently reinterpret an earlier review.

Preview and detail use a read-only consistent database snapshot (or the shared organization anchor when invoked inside an existing transaction). An authorized writer holds the organization anchor for compare-and-save and materializes one bounded relational population per request instead of independently rerunning it for fingerprint and copy. A temporary relation can hold many rows but does not copy customer documents into application memory. Exact money and row counts come from the full selected scope; the HTTP page limit is not a cap on financial totals.
