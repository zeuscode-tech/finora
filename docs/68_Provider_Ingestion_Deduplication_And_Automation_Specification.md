# Provider source lineage, duplicates and deterministic automation

Provider items, job attempts, transaction identities, normalized source
versions, explicit decisions and ledger postings are different objects.
Network fetch and webhook receipt stop at source evidence. No fetching,
normalization, retry, rule matching, balance observation or provider category
may create ledger money.

A provider connection maps by explicit review to a compatible existing native
financial account. Names, masked digits and monetary similarity do not establish
identity. Opening stock is controlled by the existing financial account
workflow and never inferred from bank balances. Unsupported and unresolved
data stay visible without creating movements. Source identity and local
durable decision records survive transient HTTP receipt expiration and
disconnect. Existing file and import ownership rules remain separate.

Posted originals use the shared posting, classification and frozen FX boundary.
Multiple channels may propose possible duplicate candidates; a reviewer links
to an expressly selected eligible prior movement or keeps a distinct source.
A duplicate reference has no right to reverse money. Pending events never
post. Corrections are separate reviewed facts, never modifications of the
original movement. A correction blocked by a settlement/relationship requires
a separately authorized resolution. Replacements are independent approvals.
Native, time, amount, FX and relationship behavior stays in existing domain
services; a missing eligible rate does not create a fictitious base value.

No fetched interval is taken as attested coverage. Keep unavailable, unmapped,
unreviewed and correction reasons visible. Coverage labels distinguish account
and period evidence; a zero difference or successful synchronization alone
is not proof. Historical captures retain the sealed bytes and immutable source
facts. Current reporting changes only when there are changed scoped facts or
review outcomes and never treats bank transaction totals as another ledger.

## Rules and scheduling

Only an explicitly selected, already-posted, wholly unclassified original
manual, statement or provider movement can be previewed for classification.
Up to 64 active workspace rules use one bounded exact or contains literal
(description or an explicit counterparty), sign, currency and optional scope.
Unicode NFKC, casefold, NFKC again and whitespace collapse are used for
matching. The normalization version and immutable rule revision are recorded.
Lowest numeric priority wins; if equal-priority rules disagree, the result is
ambiguous. Matching rules that imply the same outcome remain in the evidence.

Acceptance repeats the classification, transaction, category and rule
preconditions under the writer lock before calling the existing classification
command; rejection has no financial effect. Archived categories/rules, active
protected relationships and stale edits fail explicitly. No rule rewrites
historical classifications, interprets protected financial relationships, or
automatically accepts provider assets, rates or categories.

Polling is default-off. A reauthenticated Owner can opt into an interval of
6, 12 or 24 hours with a bounded zero-to-15-minute spreading window and no
catch-up burst. The scheduler only queues an eligible fetch, records the
owner's grant and system origin, and does not call remote refresh. Consent,
generation, mapping scope and authorization revisions fence the scheduler
and worker. A membership change conservatively pauses the policy until reviewed.
