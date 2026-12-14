# ADR 0011: native period reconciliation is a versioned read, not a posting

**Status:** Implementation decision for Stage 05.7. Acceptance evidence is recorded separately.

## Decision

The new period model is half-open in economic time, with a separate knowledge instant. Same-day business periods use consecutive midnights in the frozen reporting timezone. The last representable instant before the exclusive end can encode an observation taken at that boundary in the existing inclusive microsecond timestamp model, but the source claim must explicitly agree with that boundary. The older account ledger does not change.

Observation, coverage and operator review are independent. Matching arithmetic is insufficient for reconciliation. Historical checks must contain immutable, deterministically ordered evidence. Current stale status is derived without mutating a saved decision. Scope and current evidence must be rechecked before a review or coverage correction; replay may return its original historical result, never make it current again.

The source of cash remains opening stock and the existing eligible signed transactions, including original and dated compensation; none of the new records writes adjustments. Reporting FX and operation classifications do not enter native balance arithmetic. Stage 06 receives a private read boundary only; there is no public reporting or export endpoint.

## Alternatives rejected

- Reusing the inclusive account balance endpoint for overlapping periods: changes ownership of boundary movements and conflates the observation cutoff.
- Balancing to observed cash: fabricates a financial movement and obscures discrepancies.
- Inferring coverage from matching or a statement's observed date span: invisible or offsetting missing entries would be marked complete.
- Retaining only a global revision number: not sufficient to reconstruct prior knowledge after backdating, correction or missing raw source bytes.

## Contract evolution

The planned collection `/api/v1/organizations/{orgId}/reconciliations` keeps GET and POST. Five additional narrowly scoped paths add read-only preview, coverage (GET and POST), saved detail, bounded evidence and explicit review. Reconciliation routes use ordinary Django sessions (`sessionid`, not the previously misspelled OpenAPI cookie name), CSRF, exact Decimal strings, no-store and organization-first authorization. Date-only input is permitted for business dates; output separates exact UTC instants from the captured local dates and timezone. It is not legal to turn an absent observation into a fabricated required number. The prior reconciliation object was planned, not a deployed client contract.

The mature account ledger's outflows are not changed. The new period check labels gross positive outflow magnitude explicitly. A preview fingerprint expresses facts being reviewed; check and coverage writes bind this with the operation and idempotency receipt. Receipt success is historical and does not renew authorization.
