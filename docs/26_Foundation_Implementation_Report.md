# 26 — Foundation implementation report

**11 December 2026, Bishkek. Status: partial implementation; Stage 04 is NOT READY.** Source: all 25 prior project documents copied into `docs/product`, `docs/architecture`, `docs/design`. The owner explicitly superseded Task 04 private-only publication: `zeuscode-tech/finora` was verified Public on 11 December 2026, `main` at `8278c947ee5fecb0ee73a879fc80b2263df0efa0` before the documentation update. Stage 01 invited basic roles in 1.1 while Stage 02 explicitly promoted them into 1.0; we follow Stage 02. Stage 02 reauthentication for ownership transfer conflicts with the simplified OpenAPI request and takes precedence for security. See ADR 0001 and matrix 28.

## What exists locally

- Separate `finora/` git repository; Django 5.2 modular identity/organization/audit/currency/billing models and migrations; session auth, CSRF, 30-minute single-use hashed verification/reset, 72-hour invitation, tenant membership checks, owner-only administration, last-owner protection, audit digest chain, and request IDs.
- Next.js 16 App Router landing/auth/onboarding/empty overview/team/settings/audit/profile UI, same-origin API proxy, CSRF client, CSS design tokens, responsive shell. No financial values or bank integrations.
- Docker Compose definitions for frontend/API/PostgreSQL/Redis/Celery worker/beat/MinIO/Mailpit. These are configuration artifacts; startup not verified.
- Direct dependency versions pinned, but **no valid frontend lockfile** due registry access limits. Local Next build used symlinks to an existing package store and webpack fallback, not a reproducible clean install.

## Actual verification

See [27](27_Stage_04_Test_Report.md). The running HTTP application and screenshots could not be verified because the shell sandbox rejected local socket bind (`Operation not permitted`), Docker daemon was unavailable, and package registries did not resolve from the shell. The initial GitHub Actions run passed seven foundation tests against PostgreSQL 17 and Redis and validated 52 OpenAPI paths; dedicated concurrency tests, Mailpit and real browser E2E remain unverified. Production Argon2id was exercised by CI password workflows, but independent configuration verification remains pending.

## Security limitations before further rollout

- Audit chain is in the same transaction for tenant changes, but no database append-only trigger or external checkpoint, and authentication security events are incomplete.
- Membership revocation checks membership on each org request; pending jobs/exports do not yet exist. Active sessions remain valid for unrelated organizations by design.
- Rate limiting uses cache and fails closed on failure; real Redis-backed tests pending.
- UI role navigation is gated by `/my-membership`; all actual server authorization must still be independently tested on PostgreSQL. Current organization entitlement is scaffolding only.
- Detailed API response/schema conformance is incomplete (matrix 28). `10_API_Specification.yaml` remains unchanged; corrections require review and a new ADR.

## Next implementation steps

Resolve network/Docker access, generate and commit clean lockfiles, run Compose migration and PostgreSQL tests, correct API contract divergences, complete Stage 04 forms and audit/security events, then run all eight browser E2E flows and inspect 1440/1280/768/390 screenshots before evaluating Stage 05 readiness.
