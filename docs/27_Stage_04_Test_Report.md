# 27 — Stage 04 test report

**11 December 2026.** Actual commands run in this environment; no fabricated pass counts.

| Check | Result | Evidence / limit |
|---|---|---|
| Django `makemigrations` | PASS | Initial identity, fx, organizations, audit, billing migrations generated. |
| Django `migrate --noinput` | PASS on test SQLite only | All migrations applied to local test settings. PostgreSQL not available. |
| Django `manage.py test tests` | PASS 10/10 on PostgreSQL in CI | Real ORM/API Client with enforced CSRF, token email outbox, invitations, cross-tenant cases, forged IDs and immediate revocation. Test settings use an in-memory email backend; independent real Redis throttling tests remain pending. |
| Django system check | PASS | `System check identified no issues (0 silenced)` under test settings. |
| Frontend `tsc --noEmit` | PASS | TypeScript strict check after fixes. |
| Frontend ESLint | PASS | `eslint .` from frontend directory. |
| Frontend production build | PASS with webpack | `next build --webpack` compiled 15 routes using existing local package store symlinks. Normal `next build` Turbopack failed to resolve external symlink; clean install unverified. |
| Frontend node tests | PASS 1/1 | Static test checks no browser storage and CSRF header presence, not business E2E. |
| Docker Compose startup | PASS in GitHub Actions | Run 48766592143 built and started all services; local Docker daemon remains unavailable. Two earlier image pulls and the first HTTP proxy configuration failed and were corrected (ADR 0003). |
| PostgreSQL-backed foundation tests | PASS in GitHub Actions | Backend job in run 48768041784 used PostgreSQL 17.2 and Redis 7.4.2; 10 tests passed. Dedicated concurrent acceptance/last-owner tests remain pending. |
| HTTP runtime and screenshots | PARTIAL PASS in GitHub Actions | Chromium checked overview at 1440/1280/768/390, mobile login and menu, and saved five screenshots in artifact `finora-browser-screenshots` (run 48768041784). Local socket bind failed. Manual Figma comparison pending. |
| Mailpit delivery | PASS in GitHub Actions | Compose smoke received the verification email from the actual mail service and consumed its token over HTTP. |
| Eight E2E workflows | PARTIAL | Real Chromium smoke covers landing navigation, login and an existing organization overview. It does not cover the full first-time onboarding, invitations, role changes, password reset or eight specified acceptance flows. |
| OpenAPI specialized validation | PASS in GitHub Actions | `openapi-spec-validator` output: `OpenAPI valid: 52 paths`. Implemented response/request conformance remains incomplete (matrix 28). |
| GitHub Actions | PASS for configured checks | Run 48768041784: backend, frontend and Compose/Chromium jobs all success; 10 PostgreSQL tests, locked `npm ci`, lint, typecheck, 1 frontend test, production build, real HTTP/Mailpit flow and one browser smoke. |

Release blocking: expanded PostgreSQL concurrency/security tests, implemented contract conformance, seven remaining browser E2E flows and manual responsive screenshot review. Do not infer production quality from passing smoke and unit tests.
