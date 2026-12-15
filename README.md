# Finora

Commercial B2B management reporting SaaS. **Financial core: signed movements, immutable historical FX, receivables/payables and native account-period reconciliation.** CSV/XLSX imports, signed movements and immutable historical FX are distinct from commitments. Live bank connections, consolidated cross-currency stock and real checkout are not implemented. Isolated synthetic checkout does not charge or activate real payments. The repository is public by owner instruction and has no public open-source license.

## Stack and prerequisites

Next.js 16 App Router, React 19, TypeScript, Tailwind 4; Django 5.2 LTS, DRF, PostgreSQL 17, Redis, Celery; Docker Compose. Requires Docker Engine/Compose and Node 22/Python 3.12 for noncontainer development. Direct backend dependencies are pinned in backend/requirements.txt, and frontend/package-lock.json pins the full npm dependency tree. CI and the Dockerfile use `npm ci`.

## Development

1. `cp .env.example .env` and replace the example Django secret and database password. Never commit `.env`.
2. `docker compose up --build -d`. The frontend is at http://localhost:3000; Mailpit at http://localhost:8025. PostgreSQL, Redis and storage are private Compose services.
3. `docker compose exec api python manage.py migrate`.
4. Seed or verify all 13 reference currencies: `docker compose exec api python manage.py seed_currencies`. This preserves existing records and rejects conflicting exponents.
5. `docker compose exec api python manage.py test tests`; frontend `npm run typecheck && npm run build` inside frontend service. Use `docker compose down` to stop. `docker compose down -v` deletes development data and must only be used on disposable local data.

The Next server proxies `/api/v1/*` to the Django service on the private Compose network. Browser cookies remain same-origin; API calls obtain a CSRF token before unsafe methods. Production uses HTTPS and Secure cookies. Never expose DB, Redis or object store externally. The local private MinIO development store is not a production KMS, retention or backup service.

## Current implementation

Registration, verification email, login/logout, password recovery, session revocation, company creation and listing, scoped membership/invitations, role changes/revocation, ownership transfer, audit history. Frontend includes landing/auth/onboarding, overview, team, settings, audit and financial accounts. Open a workspace → Accounts → Add account; select a native currency, enter opening stock, review, and create. Open the persisted details to rename, archive or record manual observations (verified Owner/Editor); Viewer has read-only access. No consolidated or reconciled balance is fabricated.

[Implementation](docs/31_Stage_05_1_Implementation_Report.md) · [Test evidence and screenshots](docs/32_Stage_05_1_Test_Report.md) · [Exact money and currency catalog](docs/33_Monetary_Foundation_Specification.md) · [Stage 05.2 handoff](docs/34_Stage_05_2_Handoff.md).

### Stage 05.2 · signed transactions

Open a workspace → **Accounts** → create a native account → **Transactions** → **Add transaction**. Choose inflow/outflow, enter an exact native amount and effective time, review and post. The detail screen has provenance, classifications, correction history, and a link to the account ledger. A manual void posts a dated compensation; it never erases the original. Use **Categories** to maintain compatible labels. Viewer sessions are read-only.

[Implementation](docs/35_Stage_05_2_Implementation_Report.md) · [Tests and real screenshots](docs/36_Stage_05_2_Test_Report.md) · [Transaction and classification rules](docs/37_Transaction_And_Classification_Specification.md) · [Stage 05.3 handoff](docs/38_Stage_05_3_Handoff.md).

## Repository

`backend/` Django modules and tests; `frontend/` Next application; `infrastructure/docker/` images; `docs/product`, `docs/architecture`, `docs/design` prior decisions; `docs/adr` implementation choices; `tests/` contracts and E2E; `.github/workflows` CI. See [Stage 04 report](docs/26_Foundation_Implementation_Report.md) when complete.

### Stage 05.3 · financial relationships
Open **Transfers**, **Refunds** or **Loans** in a verified workspace. Link previously recorded movements, review or correct relationship evidence, and inspect exact principal separately from cash. No linking action creates a posting. [Implementation](docs/39_Stage_05_3_Implementation_Report.md) · [Test results and screenshots](docs/40_Stage_05_3_Test_Report.md) · [Domain and concurrency rules](docs/41_Financial_Relationships_Specification.md) · [Stage 05.4 handoff](docs/42_Stage_05_4_Handoff.md).

## Current limits and verification

No live financial institution connection, mixed-fee transfer matching, cross-currency refund or loan servicing, or consolidated cross-currency stock valuation. A scoped reporting view is not evidence that the underlying source is complete. Manual evidence does not establish account coverage. See the [implemented API matrix](docs/28_API_Implementation_Matrix.md) before integrating a planned endpoint.

GitHub Actions exercises Compose, PostgreSQL, Redis, Mailpit and Chromium alongside frontend, contract and security checks. See the [accepted Stage 05.7 test evidence](docs/56_Stage_05_7_Test_Report.md) and [foundation QA history](docs/30_Stage_04_Final_QA_Report.md). Run `python tests/contracts/validate_contract.py` after installing `backend/requirements-dev.txt`.

## Historical FX (Stage 05.4)
Open a workspace → **Exchange rates** to browse public dated observations, or switch to the private missing queue. Open a transaction to inspect its frozen native/base amounts, evidence and history. Owners/Editors can review and confirm a reasoned transaction-local correction; Viewers can inspect, not write. Questions like “what was the old amount after a correction?” are answered by immutable revision, never by a newly fetched market rate.

To load a public observation, run `docker compose exec -T api python manage.py load_historical_fx 2024-04-02 EUR USD`. Without evidence the native flow is **kept** and its base value is unknown, not zero. This does not certify account coverage or produce a consolidated cash balance. [Implementation](docs/43_Stage_05_4_Implementation_Report.md) · [Tests and screenshots](docs/44_Stage_05_4_Test_Report.md) · [Valuation policy, source and operator commands](docs/45_Historical_FX_And_Valuation_Specification.md) · [Stage 05.5 handoff](docs/46_Stage_05_5_Handoff.md).

## Stage 05.5: securely import statements
Use the organization's **Imports** page for CSV/XLSX uploads. Inspect and map a single file, review exact signed rows/duplicate decisions, then authorize posting. One batch never reconciles the account. See the [operator quick start](docs/47_Stage_05_5_Implementation_Report.md), [verified fixtures and screenshots](docs/48_Stage_05_5_Test_Report.md), [financial and retention policy](docs/49_Statement_Import_And_Deduplication_Specification.md) and [obligations handoff](docs/50_Stage_05_6_Handoff.md).


## Stage 05.6: record a commitment, not a cash movement

Open **Obligations** in a verified organization. Record a receivable or payable; confirm native face, currency and optional due date. Open a commitment, review an existing compatible classified payment and its remaining capacity, then explicitly attach the amount. A release changes the allocation, not the signed ledger. Viewers can inspect but cannot write. See [implementation](docs/51_Stage_05_6_Implementation_Report.md), [what was actually tested](docs/52_Stage_05_6_Test_Report.md), [money and historical cutoffs](docs/53_Obligations_And_Settlements_Specification.md) and [05.7 handoff](docs/54_Stage_05_7_Handoff.md). No live transfers, collection or production deployment.

## Stage 05.7: reconcile a native account period

See the [implementation report](docs/55_Stage_05_7_Implementation_Report.md), [test record](docs/56_Stage_05_7_Test_Report.md), [boundary and evidence policy](docs/57_Reconciliation_And_Coverage_Specification.md), [whole-core QA](docs/58_Stage_05_Financial_Core_Final_QA.md) and [Stage 06 handoff](docs/59_Stage_06_Handoff.md). Matching one independently recorded close does not prove the source is complete. This work does not add live bank connections, a dashboard/reporting API, stock FX conversion or commercial approval.

## Stage 06: dashboard, reporting and private exports

Open a verified organization’s **Overview**, **Cash flow**, **Operating result** or **Obligations report**. Read period, currency mode and status before comparing figures. Native balances, historically valued flows and commitment stocks answer different questions. Missing inputs are not zero. Drill into source evidence; capture the scope you reviewed before requesting a private CSV or PDF. A queued request has not generated a file.

[Implementation and scope](docs/60_Stage_06_Implementation_Report.md) · [Actual verification and reproduction](docs/61_Stage_06_Test_Report.md) · [Metrics and Figma comparison limits](docs/62_Dashboard_And_Reporting_Specification.md) · [Snapshot/export lifecycle](docs/63_Report_Snapshot_And_Secure_Export_Specification.md) · [Future Stage 07 handoff, not an implementation](docs/64_Stage_07_Handoff.md). Stage 06 acceptance depends on the exact PR and separate main run, not this overview. No new public deployment or bank synchronization.

### Isolated Stage 07 banking development

External banking is disabled by default and rejected in production settings.
The development foundation is read-only and does not require real bank data
or a commercial provider account. Use only synthetic fixtures in the dedicated
[operations runbook](docs/70_Stage_07_Banking_Operations_Runbook.md). CSV/XLSX
and manual entry remain available independently. A Sandbox adapter and its
contract tests do not establish eligibility, terms or live connectivity.

## Stage 08: ask about recorded evidence

In a verified workspace, open **Assistant**, choose the period/accounts and try the guided cash or operating-result question. Check currency, known subtotal and source before drawing a conclusion. **Local evidence mode needs no model key.** Conversations are private to the actor, including when another member is Owner; sources can expire. The assistant cannot post, pay, export, approve suggestions or enable a provider. The product remains usable with the assistant or external mode disabled.

[Implementation and API](docs/71_Stage_08_Implementation_Report.md) · [Verification](docs/72_Stage_08_Test_Report.md) · [Metric definitions](docs/73_AI_Assistant_And_Evidence_Specification.md) · [Provider and privacy](docs/74_AI_Provider_Privacy_And_Evaluation_Specification.md) · [Isolated walkthrough](docs/75_Stage_08_Assistant_Operations_Runbook.md) · [Stage 09 handoff only](docs/76_Stage_09_Handoff.md). No production deployment or live-model claim.
## Stage 09: accepted synthetic billing

Billing enforcement and provider traffic are disabled by default. Migrations
seed illustrative Starter/Team/Scale monthly USD test prices while preserving
pre-existing plans and subscriptions. The authenticated billing screen is at
`/o/<organization-id>/billing`. On a disposable synthetic installation only,
set `FINORA_BILLING_MODE=local_test`, `FINORA_BILLING_ISOLATED_TEST=1` and a
separate `FINORA_BILLING_LOCAL_WEBHOOK_SECRET` of at least 32 characters; run
`python manage.py billing_test --help` inside the API container for the
operator-only no-card trial and local signed event fixture. Do not use this
mode for customer organizations. No actual checkout or payment network is
enabled. See [Stage 09 acceptance](docs/77_Stage_09_Implementation_Report.md)
and [operations](docs/82_Stage_09_Billing_Operations_Runbook.md).

## Stage 10: release engineering

See the [implementation and acceptance matrix](docs/84_Stage_10_Implementation_Report.md). Stage 10 is not production authorization; no outside providers, real payments or deployment are enabled.
