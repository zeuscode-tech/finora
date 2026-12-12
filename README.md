# Finora

Commercial B2B management reporting SaaS. **Stage 05.2: immutable manual transactions, versioned classification and native-currency account ledgers.** Statement parsing, bank connections, reconciliation, consolidated reports and checkout are not implemented. The repository is public by owner instruction and has no public open-source license.

## Stack and prerequisites

Next.js 16 App Router, React 19, TypeScript, Tailwind 4; Django 5.2 LTS, DRF, PostgreSQL 17, Redis, Celery; Docker Compose. Requires Docker Engine/Compose and Node 22/Python 3.12 for noncontainer development. Direct backend dependencies are pinned in backend/requirements.txt, and frontend/package-lock.json pins the full npm dependency tree. CI and the Dockerfile use `npm ci`.

## Development

1. `cp .env.example .env` and replace the example Django secret and database password. Never commit `.env`.
2. `docker compose up --build -d`. The frontend is at http://localhost:3000; Mailpit at http://localhost:8025. PostgreSQL, Redis and storage are private Compose services.
3. `docker compose exec api python manage.py migrate`.
4. Seed or verify all 13 reference currencies: `docker compose exec api python manage.py seed_currencies`. This preserves existing records and rejects conflicting exponents.
5. `docker compose exec api python manage.py test tests`; frontend `npm run typecheck && npm run build` inside frontend service. Use `docker compose down` to stop. `docker compose down -v` deletes development data and must only be used on disposable local data.

The Next server proxies `/api/v1/*` to the Django service on the private Compose network. Browser cookies remain same-origin; API calls obtain a CSRF token before unsafe methods. Production uses HTTPS and Secure cookies. Never expose DB, Redis or object store externally. The local S3Mock image is for development only and has no production security guarantees.

## Current implementation

Registration, verification email, login/logout, password recovery, session revocation, company creation and listing, scoped membership/invitations, role changes/revocation, ownership transfer, audit history. Frontend includes landing/auth/onboarding, overview, team, settings, audit and financial accounts. Open a workspace → Accounts → Add account; select a native currency, enter opening stock, review, and create. Open the persisted details to rename, archive or record manual observations (verified Owner/Editor); Viewer has read-only access. No consolidated or reconciled balance is fabricated.

[Implementation](docs/31_Stage_05_1_Implementation_Report.md) · [Test evidence and screenshots](docs/32_Stage_05_1_Test_Report.md) · [Exact money and currency catalog](docs/33_Monetary_Foundation_Specification.md) · [Stage 05.2 handoff](docs/34_Stage_05_2_Handoff.md).

### Stage 05.2 · signed transactions

Open a workspace → **Accounts** → create a native account → **Transactions** → **Add transaction**. Choose inflow/outflow, enter an exact native amount and effective time, review and post. The detail screen has provenance, classifications, correction history, and a link to the account ledger. A manual void posts a dated compensation; it never erases the original. Use **Categories** to maintain compatible labels. Viewer sessions are read-only.

[Implementation](docs/35_Stage_05_2_Implementation_Report.md) · [Tests and real screenshots](docs/36_Stage_05_2_Test_Report.md) · [Transaction and classification rules](docs/37_Transaction_And_Classification_Specification.md) · [Stage 05.3 handoff](docs/38_Stage_05_3_Handoff.md).

## Repository

`backend/` Django modules and tests; `frontend/` Next application; `infrastructure/docker/` images; `docs/product`, `docs/architecture`, `docs/design` prior decisions; `docs/adr` implementation choices; `tests/` contracts and E2E; `.github/workflows` CI. See [Stage 04 report](docs/26_Foundation_Implementation_Report.md) when complete.

## Current limitations

GitHub Actions runs the full Docker Compose stack with PostgreSQL, Redis, Mailpit and real Chromium. Stage 04.1 CI run 48846833516 passed 24 PostgreSQL tests and all eight browser journeys, and uploaded 33 responsive screenshots. Local Docker was unavailable during QA; the PostgreSQL and Redis results come from CI, not a local SQLite substitute. Historical Stage 01–03 source documents are copied into `docs/`; they may contain provisional commercial assumptions but no live credentials.

### Stage 04.1 quality gate

Run `python tests/contracts/validate_contract.py` after installing `backend/requirements-dev.txt`. Backend tests run against PostgreSQL and Redis in `.github/workflows/foundation.yml`; Compose smoke uses real Mailpit and Chromium. The new `tests/e2e/foundation_flows.py` covers registration, company switching, Editor/Viewer invitations, revocation, password reset, mobile onboarding and forged tenant access. Its final passing CI result is required before Stage 05. See `docs/30_Stage_04_Final_QA_Report.md` for evidence and limitations. Local Docker was unavailable in the QA container; use `docker compose up -d --build` in a Docker-capable environment.
