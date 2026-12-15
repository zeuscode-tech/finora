# Stage 06 reporting read contract

The dashboard and three reports use `apps.finance.reporting.project`. This is a
management cash-basis view, not accrual profit, bank verification or advice.
The source of money is still Stage 05.7's classified, frozen-valuation financial
engine; the commitment source is the Stage 05.6 bitemporal register. The new
reducer sees their actual classified parts and allocation residuals, not
recalculated FX or best guesses from signs. It performs no financial writes.

## Time, account scope and completeness

* Supply both local ISO calendar dates `from` and `to_exclusive`, or neither.
  Their timezone is the workspace's current IANA timezone. The response includes
  both local dates AND exact inclusive UTC start / exclusive UTC end. Up to 366
  local days. A nonexistent or ambiguous required local boundary is rejected
  rather than silently moved. Default is elapsed month-to-date. At exactly
  the first instant of a new month, show the last completed month instead.
  Today's actual cutoff is the server's observation instant, not tomorrow's
  midnight, and `partial_day` discloses it.
* Default buckets: day up to 31 local days; ISO-Monday week up to 92; otherwise
  calendar month. Weeks/months clip to the requested window. An applicable
  zero-posting bucket shows recorded zero plus its parent evidence status.
  It does not claim an independent daily statement review. All-valuations-missing
  yields null, never zero. Mixed valuations yield a labeled **known subtotal**
  and missing count. Before all accounts open there is no applicable group.
* All selected accounts must belong to this workspace. The implicit scope
  includes archived accounts: their past money still matters. With >50 accounts
  an unfiltered query returns `ACCOUNT_SELECTION_REQUIRED`, no monetary totals,
  and a bounded picker; it does not report the first 50 as the complete workspace.
  An explicit (1–50 distinct) selection is honored even outside that picker.
* Native opening is stock at the starting boundary, inclusive of the frozen
  opening amount and prior posted/voided-with-separate-reversal cash. Period
  postings start at that boundary; opening partway through contributes separate
  `stock_entered`. Closing = opening + stock entered + period net. No native
  stocks across currencies are added; no base opening/closing is inferred from
  historical flow FX. Per-account checks must cover the exact applicable interval.
* Optional previous comparison covers equally many **local calendar dates**.
  For a partial last day its elapsed wall-clock cutoff is matched on the
  comparison date; DST and differing day lengths can change elapsed UTC hours.
  If no unique cutoff is possible, previous dates/amounts are unavailable with
  `COMPARISON_BOUNDARY_UNAVAILABLE`. Current and previous native groups remain
  separate. `comparison.delta` measures only compatible **base-currency frozen
  flows** (net/revenue/expense/surplus), not stock and not a native-currency
  comparison. Both periods must be complete for a change; a nonpositive previous
  denominator suppresses percentage, not the legitimate signed absolute change.
* Commitment stocks are always **workspace-wide** and native, even on an
  account-filtered dashboard. For dashboard the explicit as-of date is the
  last selected local date; the standalone register also accepts an explicit
  economic `as_of`. Decisions incorporate only facts recorded by `known_at`.
  Settlement business dates and event effective dates retain their captured
  semantics. A release restates the captured allocation; it does not create
  cash. The standalone obligation report rejects account scope, flow FX and
  previous-flow comparison. A valid register is not evidence that unrecorded
  obligations do not exist.
* Groups are separate by receivable/payable and currency. Active face excludes
  canceled face (separately reported). Cancellation has null outstanding, not
  paid zero. Each open balance belongs to exactly one dated or unscheduled aging
  band; today is not overdue. Upcoming covers positive balances due **today
  through 30 days ahead inclusive**. `items` is a maximum-ten navigation
  sample in immutable ID order. `upcoming` is a separate maximum-ten earliest
  due-date/ID preview, not the source of totals. Captured evidence supports the
  full population.

## Authorization and durable evidence

A standalone read uses a read-only PostgreSQL REPEATABLE READ view and checks
active verified membership again before returning after the scan. Existing
READ COMMITTED write contexts use the established shared organization anchor.
A trusted, **already authorized** capture service can use `project_in_scope`
inside REPEATABLE READ/SERIALIZABLE; passing an org ID or an old date is not
authorization. Public GET does not accept a caller-selected `known_at`. Holding
an old label or check revision is not a historical reconstruction. Capture binds
the reviewed selection, observation instant, organization revision, summary and
full ordered source manifest; immutable snapshot/evidence/exports are served by
the reporting application.

Evidence has a type and `period=current|previous`. Posting evidence includes the
native account/currency, clipped bucket, immutable transaction/source/FX revision,
and the approved component allocation/category ID, reviewed category **name and
revision** (null for explicitly uncategorized). Names are labels observed at
capture, not invented historical transaction-time names.

| Evidence / selector | Which records explain it |
| --- | --- |
| Opening / entered / closing | `opening_stock` -> opening or stock_entered plus closing; `prior_posting` -> opening and closing; period postings -> closing. No FX revaluation of stocks. |
| Cash gross / net | Posting `gross_inflows`, `gross_outflows`, `net`. `external_known`, signed-component `external_inflows`/`external_outflows`, `internal_net`, `nature.<nature>`, and `translation_effect` bind to actual component/relationship eligibility. `valuation` includes rows where FX is missing. |
| Cash-basis operating | `revenue` (including verified customer refund reductions), `expense` (including verified supplier refund reductions), `surplus`, `margin_percent` bind eligible components. An unavailable ratio is not promoted as a figure. |
| Coverage / settlement context | `coverage`, `reconciliation`: sealed check/provenance; `settlements`: links for scoped cash postings, never another cash contribution. |
| Commitment totals | `obligation_count`, `face_amount` or `cancelled_face_amount`, `settled_amount` (active allocations), `outstanding_amount` (non-canceled), `overdue_amount`, `upcoming_amount`, `aging.<band>`: one quantitative register row per contributing commitment. |
| Commitment provenance | `obligation_history`, `obligation_settlements`: separate immutable revisions/allocation IDs, never counted again as cash or as another contribution to the commitment totals. |

A compound category/kind/nature and component metric filter must match the **same
component**. A posting with several allocations can appear for distinct metrics;
do not sum whole posting amounts to reconstruct a component metric. Currency on
a posting evidence selector is its **native** currency: omit this selector when
requesting a base-flow group's evidence across currencies. Commitment events and
allocations carry the commitment group's currency, not the paying account's
currency; the payment's native currency is separately pinned on its allocation.

## Bounds and integration verification

Live projection emits no unbounded evidence array. It streams at most 100,000
rows / 96 MiB of canonical JSON evidence (256 KiB per row, also enforced for capture); at most 4 MiB
for the summary, 4,096 bucket–currency groups and 2,048 operating category rows.
Exceeding limits produces an explicit request to narrow scope, not a truncated
total. The financial engine handles postings and linked records in batches;
the reducer visits applicable components once per period, maintains bounded
aggregates and at most ten recent postings, and does not rerun for every bucket
or evidence page.

Service-level PostgreSQL tests: `tests.test_stage06_projection` and the retained
`tests.test_financial_engine`. Full HTTP, snapshot persistence/export, scale,
MinIO, responsive and CI evidence belong to the separate integration report.

### Bounded read experiment (local synthetic PostgreSQL 16.16)

On the same restored Stage 06 benchmark fixture (20,000 postings / 21,000
classified parts / 2,000 missing valuations), alternating two isolated Python
3.12.16 processes compared the old query shape with the narrower Stage 06
projection. The report was cash-flow, April 2024, daily buckets plus the
equally long previous period, same approved actor/scope/observation instant.
The logical 256-posting evidence blocks stay unchanged. Current scans fetch
512 posting IDs at a time for links, valuations and classifications and select
only the columns needed for the report. Statement-source precision is extracted
as one JSON key; payment descriptions and entire import summaries are not loaded.
The historical pinned path stays unchanged.

| Direct service with reviewed scope | Before | After |
| --- | ---: | ---: |
| SQL statements | 456 | 300 |
| First measured run with an additional hash of every emitted record | 8.467 s | 7.096 s |
| Two warm reads without the extra observer: p50 (max) | 8.060 s (8.434 s) | 6.285 s (6.345 s) |
| Peak process RSS in these runs | 71.8 MiB | 69.0 MiB |

All runs had the identical projection fingerprint. The 20,033 ordered source
records produced the **same full-manifest SHA-256** before and after. A regression
crosses the physical/logical batch boundary with an actual settlement. These
are local service timings, not a guaranteed cold-cache result, an HTTP estimate,
or a production SLA. Large exact scopes still require scanning and classifying
all relevant facts; use frozen evidence pagination for subsequent drilldowns.
