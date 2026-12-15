# ADR 0013: Read-only bank data is evidence, not a ledger

Status: implementation decision for Stage 07. This decision does not authorize a live
pilot or a production rollout. Tests and release evidence are tracked separately.

- Three modes: disabled (default), synthetic test (explicit isolated installation),
  and configured Plaid Sandbox (explicit isolated installation). The production
  settings module rejects both non-disabled modes. No payment, refresh, transfer
  initiation, production Plaid host, dynamic provider host, or fallback is allowed.
- Bind consent to the initiating verified Owner, organization, current Finora
  session, provider/environment, requested permission and a short expiration.
  Owner grants are scoped to one organization and authorization revision, with
  at most ten minutes since the current Finora password was checked. Clear on
  logout; ordinary session rules invalidate grants when credentials change.
  Sensitive business requests never carry a Finora password. Consent start and
  completion still check role and lifecycle again at their transaction boundaries.
- Editor and Viewer may see safe health and historical normalized evidence they
  are authorized to see. Owner alone authorizes scope, mappings, disconnect and
  schedules. Editor can request an explicitly delegated sync and review money
  within normal write authority. Viewer cannot mutate. Verify authorization on
  each read, mutation and queued job; an old success is not a bearer capability.
- Provider job lease, connection generation, mapping/authorization revisions and
  cursor lineage are separate concerns. Network must not hold organization
  locks. Only a fully staged, coherent round may atomically commit accepted
  inbox facts and its next cursor. A webhook is at most a fetch hint.
- Keep provider event identity separate from connection generation, retry
  receipts, and sync page identity. Unscoped matching by label, value or last four
  is never evidence of identity. A pending authorization never posts. A posted
  source stays immutable: later changes can only produce review evidence and
  use an authorized compensating movement when existing relationship guards allow.
  A duplicate reference never owns reversal rights.
- Provider balance neither initializes nor reconciles an account. Provider
  coverage cannot be inferred from an empty round, a current balance matching
  the ledger or an accepted inbox. Existing opening, signed movements, FX,
  classifications and report snapshot boundaries remain the source of truth.
- Rule suggestions never create postings. Store the winning evidence and exact
  rule revision, preserve ties explicitly, and apply only explicit human review
  through existing classification guards. Do not infer business purpose from
  a provider category or the sign of an amount.
- Sensitive material is encrypted with purpose/tenant-bound context and a
  separate test keyring; Celery routes opaque internal IDs, not provider data.
  Retain normalized audit lineage. Operating commercial key management,
  retention and recovery remain separate gates.

See the [accepted Stage 06 handoff](../64_Stage_07_Handoff.md) for the inherited
reporting boundary and the Stage 07 tests for actual verified scope.
