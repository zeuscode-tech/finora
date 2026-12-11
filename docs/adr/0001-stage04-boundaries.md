# ADR 0001 — Stage 04 foundation boundaries

Status: accepted for implementation, 10 December 2026.

Use Django sessions and same-origin `/api/v1` reverse proxy from Next.js. Stage 04 enables identity, tenant membership, invitation and audit only. Financial models and accounting results remain unavailable. Base currency is immutable in this stage because posting-lock enforcement is deferred to Stage 05. Basic invitations are in 1.0 per Stage 02 resolution of Stage 01 backlog tension. The repository must remain private despite an inconsistent early "Visibility: Public" line in Task 04; the subsequent explicit private-only creation and verification requirements control.

The test-only SQLite settings allow syntax and service smoke checks when Docker/PostgreSQL are unavailable. They are not a replacement for PostgreSQL security and concurrency tests.
