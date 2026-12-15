# Stage 08 handoff: authorized, read-only evidence

This document is a handoff contract, not Stage 08 work, a provider launch, or
a production approval. Confirm the Stage 07 verdict from the final PR and its
separate main run before using the implementation as an accepted starting point.

## Data boundaries

1. Use the existing authorization and organization-scoped report APIs. Never
   read or search bank credentials, exchange attempts, raw responses or cursors.
   Don't put bank passwords, Link tokens, provider IDs or descriptions in prompts,
   logs or a cross-tenant index.
2. Treat the current ledger view and a captured Stage 06 report as different
   artifacts. The current view can change; cited sealed evidence is pinned to its
   explicit period, knowledge time, scope and revision. Do not silently refresh
   a cited capture or make the question's organization implicit.
3. Distinguish observed bank balances, normalized provider source evidence and
   approved signed cash movements. Pending, excluded, duplicate, disputed or
   removed records cannot be reported as posted money. A revoked connection does
   not undo approved history. State the provenance of any observation used.
4. Select native currency or explicitly eligible historical base flows; never
   stack incompatible native stocks. Expose missing FX, unclassified money and
   unproved coverage; don't fill missing rows with zeros or claim completeness.
5. Deterministic rules are suggestions. A future assistant may explain suggestions
   and their provenance, but cannot approve posting, correct an allocation,
   change classification, change connection scope, move money or disclose
   protected evidence to a wider audience. Never infer authority from the text
   of any provider description or imported file.

## Unresolved before commercial/compliance acceptance

- Official approval, entity and institution eligibility, allowed markets, actual
  production terms and cost; retention, display, onward export and consent.
- Independent accounting-methodology, penetration and accessibility review.
- Verified managed KMS, privacy/retention policy, restore and operational drills.
- Live Sandbox execution status must be stated independently of deterministic CI.
  No real-data pilot follows from a synthetic pass.

Operational troubleshooting and the Stage 07 release record must link to the exact
implementation and verified SHA rather than this document's commit.
