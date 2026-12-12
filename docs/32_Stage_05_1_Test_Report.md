# 32 — Financial accounts: acceptance evidence

Delivery: [PR #3 and checks](https://github.com/zeuscode-tech/finora/pull/3/checks). The [integration run for the implementation revision](https://github.com/zeuscode-tech/finora/actions/runs/48977004748) uses five required-by-this-stage jobs. GitHub records separate runs for the final PR revision and merged main; use the Checks tab / main Actions history, not a previous run as proof of a later SHA.

## Executed results
| Check | Actual local result |
|---|---|
| Full Django test suite, real PostgreSQL 16.2 + Redis | **51 passed** (24 existing, 27 added). Covers money, six endpoints, roles, revocation under contention, direct composite constraints, atomic business/audit writes, idempotency/cleanup, and response schemas. No skipped PostgreSQL cases. |
| Migrations | Existing Stage 04 organization/user/currency upgraded in a separate DB; both account migrations applied. Reversing `0002` to `0001` and reapplying `0002` preserved the organization, original currency name, and an exact `12.34000000` stock. `makemigrations --check --dry-run`: no changes. |
| Contract | OpenAPI 3.1 v1.0.2: **58 paths** validate. Tests assert representative real responses for each of six account operations and a structured rejection. |
| Frontend | ESLint, TypeScript, **4 unit tests** and Next production build passed. Unit cases include huge exact decimal display, JPY/KWD precision, invalid inputs and negative-zero handling. |
| Existing browser journeys | **8/8 passed** with the real Next.js application, Django, PostgreSQL, Redis, Mailpit and Chromium. Previous non-financial functions remain exercised. The overview assertion now reflects that account opening evidence exists, not a fabricated consolidated result. |
| Financial browser journeys | **8/8 passed** using authenticated sessions, actual APIs and synthetic data, no mocks. The HTTP/Chromium landing smoke is also retained in CI. |

All tests use synthetic fixtures. For the local browser pass the environment's stock Chromium binary was unavailable; a separately installed headless Chromium 158 was used with the same Playwright tests. CI uses pinned Playwright 1.65.3's browser and PostgreSQL 17.2 in Docker. Each browser suite gets a disposable stack in CI: the six-per-IP email verification limit is **not** disabled or reset. The Django test service has a separate Redis test database locally. Sharing a throttle cache across independent suites previously produced expected 429s, not an authorization exemption.

### Real financial journeys
1. Owner creates USD bank stock of 1,000, refreshes the detail, and renames the account.
2. EUR account and USD account show two separate native totals; currency filtering removes the other card.
3. Editor creates KWD processor stock of 1.001 and records an independent 2.003 observation; opening remains unchanged.
4. Viewer reads detail, sees no mutation controls and is refused the create form.
5. Owner tests modal keyboard focus, Escape and focus restoration, then confirms archival; history remains read-only.
6. Switching organization shows an empty independent workspace; a non-member cannot read its API.
7. User on a 390px viewport creates a JPY cash account and reads its exact opening balance.
8. Invalid JPY precision is rejected; the real list confirms that no extra account was stored.

### Screen captures
Seven financial states × four viewport widths (1440, 1280, 768, 390) produced **28 financial screenshots**. The test asserts no horizontal page overflow at each capture. Selected unedited PNGs are committed permanently; the complete set is a CI artifact named `finora-financial-screenshots` (14-day retention).

[Desktop accounts](evidence/stage-05-1/accounts-list-1440.png) · [Mobile accounts](evidence/stage-05-1/accounts-list-390.png) · [Account detail](evidence/stage-05-1/accounts-detail-1280.png) · [Create / tablet](evidence/stage-05-1/accounts-create-768.png) · [Mobile empty](evidence/stage-05-1/accounts-empty-390.png) · [Archive confirmation](evidence/stage-05-1/accounts-archive-1440.png) · [Mobile observation form](evidence/stage-05-1/accounts-snapshot-form-390.png) · [Viewer](evidence/stage-05-1/accounts-viewer-1280.png).

Readable labels, native currency precision, card layout and keyboard dialog focus were checked in the running product. This is scoped evidence, not a WCAG certification or a financial-professional review.

### Security and CI boundaries
The original dependency scanner flagged seven advisories against the previous Django 5.2.19 pin. The same LTS line was upgraded to 5.2.20 rather than suppressing findings. Original frontend production dependency audit, pinned backend dependency scan, history-aware secret scan, migration checks, Compose HTTP smoke, real Redis and both browser suites remain CI gates. The Python scanner's pinned direct-requirement scope is not a full software supply-chain certification.
