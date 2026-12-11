# Finora

Commercial B2B management reporting SaaS. **Stage 04 foundation in progress.** No financial engine, statement import, bank connection, reports or checkout is implemented. The repository is public by owner instruction and has no public open-source license.

## Stack and prerequisites

Next.js 16 App Router, React 19, TypeScript, Tailwind 4; Django 5.2 LTS, DRF, PostgreSQL 17, Redis, Celery; Docker Compose. Requires Docker Engine/Compose and Node 22/Python 3.12 for noncontainer development. Direct backend dependencies are pinned in backend/requirements.txt, and frontend/package-lock.json pins the full npm dependency tree. CI and the Dockerfile use `npm ci`.

## Development

1. `cp .env.example .env` and replace the example Django secret and database password. Never commit `.env`.
2. `docker compose up --build -d`. The frontend is at http://localhost:3000; Mailpit at http://localhost:8025. PostgreSQL, Redis and storage are private Compose services.
3. `docker compose exec api python manage.py migrate`.
4. Seed supported reference currencies before company creation: `docker compose exec api python manage.py shell -c "from apps.fx.models import Currency; [Currency.objects.get_or_create(code=c, defaults={'name':n,'minor_units':2}) for c,n in [('USD','US Dollar'),('EUR','Euro'),('GBP','Pound Sterling')]]"`.
5. `docker compose exec api python manage.py test tests`; frontend `npm run typecheck && npm run build` inside frontend service. Use `docker compose down` to stop. `docker compose down -v` deletes development data and must only be used on disposable local data.

The Next server proxies `/api/v1/*` to the Django service on the private Compose network. Browser cookies remain same-origin; API calls obtain a CSRF token before unsafe methods. Production uses HTTPS and Secure cookies. Never expose DB, Redis or object store externally. The local S3Mock image is for development only and has no production security guarantees.

## Current implementation

Registration, verification email, login/logout, password recovery, session revocation, company creation and listing, scoped membership/invitations, role changes/revocation, ownership transfer, audit history. Frontend includes landing/auth/onboarding/empty overview/team/settings/audit shells. Future financial routes are unavailable; no fabricated balances.

## Repository

`backend/` Django modules and tests; `frontend/` Next application; `infrastructure/docker/` images; `docs/product`, `docs/architecture`, `docs/design` prior decisions; `docs/adr` implementation choices; `tests/` contracts and E2E; `.github/workflows` CI. See [Stage 04 report](docs/26_Foundation_Implementation_Report.md) when complete.

## Current limitations

GitHub Actions runs the full Docker Compose stack and a real HTTP flow through frontend, API, database and Mailpit. Run 48768041784 also passed a Chromium smoke and captured five responsive screenshots (artifact `finora-browser-screenshots`). The local machine does not have a working Docker daemon. Seven further browser acceptance flows and manual screenshot review remain unverified. The local SQLite test settings deliberately do not establish PostgreSQL correctness or production Argon2id behavior; CI uses PostgreSQL. Historical Stage 01–03 source documents are copied into `docs/`; they may contain provisional commercial assumptions but no live credentials.

### Stage 04.1 quality gate

Run `python tests/contracts/validate_contract.py` after installing `backend/requirements-dev.txt`. Backend tests run against PostgreSQL and Redis in `.github/workflows/foundation.yml`; Compose smoke uses real Mailpit and Chromium. The new `tests/e2e/foundation_flows.py` covers registration, company switching, Editor/Viewer invitations, revocation, password reset, mobile onboarding and forged tenant access. Its final passing CI result is required before Stage 05. See `docs/30_Stage_04_Final_QA_Report.md` for evidence and limitations. Local Docker was unavailable in the QA container; use `docker compose up -d --build` in a Docker-capable environment.
