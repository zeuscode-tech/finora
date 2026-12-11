# 27 — Stage 04 test report

**11 December 2026.** Actual commands run in this environment; no fabricated pass counts.

| Check | Result | Evidence / limit |
|---|---|---|
| Django `makemigrations` | PASS | Initial identity, fx, organizations, audit, billing migrations generated. |
| Django `migrate --noinput` | PASS on test SQLite only | All migrations applied to local test settings. PostgreSQL not available. |
| Django `manage.py test tests` | PASS 7/7 on test SQLite only | Real ORM/API Client with enforced CSRF, token email outbox, invitation and cross-tenant cases. Test settings use PBKDF2 and local in-memory cache/email, so production Argon2id/Redis behavior unverified. |
| Django system check | PASS | `System check identified no issues (0 silenced)` under test settings. |
| Frontend `tsc --noEmit` | PASS | TypeScript strict check after fixes. |
| Frontend ESLint | PASS | `eslint .` from frontend directory. |
| Frontend production build | PASS with webpack | `next build --webpack` compiled 15 routes using existing local package store symlinks. Normal `next build` Turbopack failed to resolve external symlink; clean install unverified. |
| Frontend node tests | PASS 1/1 | Static test checks no browser storage and CSRF header presence, not business E2E. |
| Docker Compose startup | BLOCKED | Docker daemon socket unavailable. |
| PostgreSQL-backed foundation tests | PASS in GitHub Actions | Backend job on commit `8278c947…` used PostgreSQL 17.2 and Redis 7.4.2; seven tests passed. Dedicated concurrency and fuller BOLA matrix remain pending. |
| HTTP runtime and screenshots | BLOCKED | Local socket bind failed `Operation not permitted`. No real running browser screenshot. |
| Mailpit delivery | UNVERIFIED | Test email backend captured mail in memory only. |
| Eight E2E workflows | UNVERIFIED | No running local services or Playwright acceptance environment. |
| OpenAPI specialized validation | PASS in GitHub Actions | `openapi-spec-validator` output: `OpenAPI valid: 52 paths`. Implemented response/request conformance remains incomplete (matrix 28). |
| GitHub Actions | PASS for configured checks | Run 48723847585: backend and frontend jobs success. Frontend clean install, lint, typecheck, 1 test and production Turbopack build passed. |

Release blocking: expanded PostgreSQL tenant/concurrency and security tests, implemented contract conformance, lockfiles, Compose runtime, browser E2E and responsive screenshots. Do not infer production quality from SQLite and compilation.
