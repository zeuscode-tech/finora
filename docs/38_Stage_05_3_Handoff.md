# 38 · Stage 05.3 handoff

Start from the verified Stage 05.2 main SHA/CI in the PR and delivery report. Read docs 35–37, ADR 0006, OpenAPI 1.0.3, the independent A–E fixture and `backend/apps/finance/migrations/0003_integrity.py` before building relationships.

- Reuse the org mutation lock, membership recheck, version guards, actor-scoped receipts and atomic audit. Extend service validation and DB-level scoped foreign keys together for new relationships. Clients may name a kind but cannot currently submit an actual loan ID or create a confirmed match.
- Keep both sides of a transfer in separate original currencies/accounts; explicit link evidence, not matching label/amount, establishes a relationship. Refunds and principal need immutable linkage limits and audited correction rules. Add a pre-void guard for any verified dependent relationship; do not silently void linked legs.
- Do not rewrite historic classifications, original amounts, permanent source identities, or opening stocks. Refer to the posting UUID, classification revision, and organization data revision when deriving future report snapshots. Keep observed balances independent and reconciliation not assessed until the reconciliation stage.
- Continue the same five foundation CI jobs and the independent transaction browser job. Full regression runs require PostgreSQL/Redis/Mailpit/Chromium; do not reset a real database or use mock financial successes. Extend the small fixture rather than claiming complete Stage 02 canonical fixture support. Stay off production.
