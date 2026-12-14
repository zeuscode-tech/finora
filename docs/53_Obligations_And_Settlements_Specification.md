# 05.6 financial rules: commitments and settlement allocation

A receivable is what a counterparty owes the organization; a payable is what the organization owes. The register records commitments, **not** income, expense, a payable-generating invoice or proof of collection. The sole source of native cash is the signed movement ledger. Opening and observed balances remain separate. See [ADR 0010](adr/0010-obligations-settlements.md) and [test evidence](52_Stage_05_6_Test_Report.md).

## Values visible to the operator

| Value | Meaning |
|---|---|
| Face | Original, positive amount in the commitment's currency. Immutable even after cancellation. |
| Settled | Sum of approved, unreleased allocations in obligation currency at the selected cutoff. |
| Outstanding | Face minus settled for active records. Zero only when fully settled; **null / not applicable** after cancellation. Cancelled face stays in detail and is excluded from active due totals. |
| Payment capacity | Absolute magnitude of the selected immutable component minus its active allocations in **payment currency**, across *all* obligations. This is not outstanding and is not cash balance. |
| Overdue | Noncancelled, outstanding above zero, and due date strictly earlier than the selected local business day. Due today and a missing due date are not overdue. No cron posts money when time passes. |

Open, partially settled and settled follow the exact calculation; cancelled is an explicit event. Separate groups for receivable/payable and native currency. No mixed-currency “grand total”. Decimal strings on the wire; NUMERIC(24,8) at rest; the frozen currency exponent constrains accepted values (USD 2, JPY 0, KWD 3). Never use float estimates, turn missing money into zero, or accept excess precision just because PostgreSQL could round it.

## What can be attached?

| Exact current component and source | Receivable | Payable |
|---|---|---|
| Positive operating revenue on an original posted manual/statement movement | Yes | No |
| Negative operating expense or asset purchase on an original posted manual/statement movement | No | Yes |
| Transfer/processor payout leg, loan principal, equity, nonoperating cash, unclassified, refund, compensation, pending or voided original | No | No |
| Gross component already used to establish an active refund | No | No |

A negative operating expense may be ordinary interest, but is never a second allocation of a loan-principal component. Source description, counterparty similarity and sign alone do not prove eligibility. No new assignment from an archived account; historical evidence stays readable, and an explicit release can correct an earlier assignment without reopening the account. A “skipped” import row is a reference to an existing posting, not its source owner. Source coordinates remain available after encrypted original/raw expiry; no original statement download is introduced.

For each attach, require **0 < new native allocation ≤ component capacity** and **0 < new obligation allocation ≤ commitment outstanding**, plus no duplicate active commitment/component link. Partial use, several distinct payments to one commitment and one payment divided between commitments are permitted. An amount change or retarget consists of reasoned release and a new reviewed assignment. Releasing returns capacity without refunding cash, creating a movement, changing its classification or issuing a new FX valuation.

**Currency policy.** Identity allocations require exactly equal native and obligation magnitudes and **no** foreign execution fields. Otherwise explicitly supply both magnitudes, the actual rate in **obligation currency / one native unit**, its business date, purpose/reason and a source reference. Store a positive NUMERIC(30,14) rate; validate the exact half-even rounded product at the obligation's minor-unit precision and reject zero, excess precision, overflow and either exceeded bound. A typed reference is an operator assertion, not bank verification. A frozen missing reporting FX valuation does not block valid native allocation. A genuinely absent legacy snapshot must first go through the authorized historical backfill and fresh review. Correcting reporting FX does not reprice an existing allocation. Never use the public historical FX loader to manufacture execution evidence.

## Dates, corrections and lineage

- Creation freezes its timezone and local date. Explicit issued_on cannot be in the future. A payment preceding an explicit issue date cannot be assigned. Without an issue date the register starts on the recorded local creation date, not a fictional invoice date; an already recorded payment can be linked to an existing-debt entry while its original business date stays intact. Due date may be absent; if both dates were supplied, due cannot precede issue.
- An explicit `as_of` is an inclusive economic business **date**. A separate `known_at` is an inclusive timestamp: include only facts that had arrived by that time. Without an explicit as-of date, use the knowledge instant, converted to each commitment's frozen timezone for local due-day comparisons. Future cutoffs are rejected. Do not publish information before an object was known; a later-entered, explicitly earlier issue can appear in a corrected economic reconstruction only with knowledge after its recording.
- A payment contributes at its pinned effective time/business date. A due edit or cancellation becomes effective on its recorded local day. Release withdraws the assignment for the original payment day when viewed with later knowledge. Query with knowledge immediately before release to reproduce the previous view. Keep both cutoffs when comparing reports; a current unpinned query is not an old snapshot.
- Preserve commitment ID and revision, transaction/account/source IDs, component classification revision/number, valuation ID/revision (including a missing valuation), source/target currencies and exponents, amounts, date/time/zone, execution evidence, actor and event. For an imported source retain its normalized record, batch/preview revision and coordinate. Formatted/expired private raw cells are not historical keys.
- User mistakes do not rewrite the past. Due edits, releases and cancellation require a reason. No cancellation while an active allocation exists. A previously released link remains readable with who/when/why. Audit stores safe identifiers and digests, not statement rows or original file contents.

## Reading a shared payment or a blocked import

A single payment can have more linked commitments than fit on one screen. The transaction detail returns **50** active backlinks at a time; `obligation_links_cursor` continues on the same authorized transaction. Import detail pages the blockers on postings actually owned by the selected batch through `rollback_blockers_cursor`. Each response includes the full count, whether more exist, and a signed continuation when necessary. A cursor is scoped to the organization, resource and public revision. If the evidence changes, re-read the first page instead of mixing revisions. Only the displayed rows are bounded: allocation and free capacity use **all** active links; rollback eligibility checks **all owned** postings. A preview of 50 is not authority to ignore the 51st blocker.

The [published browser case](https://github.com/zeuscode-tech/finora/actions/runs/49219404284/job/151417310560) exercised 51 distinct blockers/links across two pages, a real worker-time refusal with no compensation, and eligible recovery after explicit release. This verifies traceability and posting protection, not bank reconciliation.

## Writes, permissions and recovery

Verified active Owner/Editor may write; verified active members including Viewer may read only their organization. Use the authenticated same-origin session/CSRF flow. Corrected scopes, redacted errors and private/no-store responses also apply to direct URLs and replay. No report export or new roles.

The org is locked first; the service locks the obligation, payment and the exact reviewed valuation/component under that serialization. A database mutation token and deferred consistency checks cover writes beyond the ordinary service path. The command checks the resource ETag and current reviewed classification/valuation revisions. A stale result is not permission to submit with changed evidence: reload the obligation/payment, inspect the new values, then confirm deliberately. A short-lived receipt and a durable event bind both the original idempotency-key hash and the financial event UUID to the organization, actor, operation and target. Due changes and cancellation share the PATCH operation scope. After the receipt expires an identical decision returns the original event/settlement identity with an authorized current read; different facts under either identity conflict. Retrying a released assignment never silently recreates it.

An active link protects an entire payment from reclassification or void. The conservative refund guard covers the linked component; unrelated valid financial relationships still follow their own rules. Owner statement rollback requires reauthentication, preflights **all owned postings** and repeats checks in the transaction actually writing compensations. A rejected/stale attempt must leave all original cash and settlement rows unchanged. Release alone does not rollback a statement; a new approved rollback is still required. A queued response is not completed work. See [implementation](51_Stage_05_6_Implementation_Report.md) and [reconciliation handoff](54_Stage_05_7_Handoff.md).
