# 16 — Deployment architecture
No provider or jurisdiction selected. Production data residency and payment eligibility are open decisions. Docker Compose is for local development and reproducible staging smoke; production may use equivalent managed services after security review.

## Environments
| Environment | Services | Data and access |
|---|---|---|
| Local | Compose: Next frontend, Django API, Celery worker/beat, PostgreSQL 17, Redis 8, local S3-compatible test storage, email sink | synthetic fixture only; `.env.example` has no secrets |
| Staging | production-shaped containers, managed DB/object store/queue or isolated equivalents | synthetic or irreversibly anonymized data, separate keys/accounts; production users cannot authenticate |
| Production | edge TLS/reverse proxy, frontend, API, worker/beat, managed Postgres/Redis, private object storage, email, monitoring and KMS | private networking, least privilege, availability zones where budget permits |

Frontend and API images built from locked dependencies, unprivileged user, read-only root where feasible, image digest pinned. Worker cannot accept public HTTP; parser is resource-limited isolated process. Celery beat only one active scheduler; jobs idempotent. Redis has authentication/TLS/private network, bounded persistence and no financial source state. DB roles separate migration and application; migration credentials unavailable to runtime. Object storage supports encryption, lifecycle, bucket policy and signed links. CDN must not cache authenticated pages or export responses.

## CI/CD and change control
GitHub Actions proposed after repository creation: PR lint/typecheck, OpenAPI validation, dependency/security scan, migration consistency, clean DB and upgrade migration tests, unit/API/security suites, frontend build and E2E; protected branch review. Pin actions to full commit SHA and least-privilege GITHUB_TOKEN per [GitHub security guidance](https://docs.github.com/en/actions/reference/security/secure-use). Build immutable artifacts and SBOM; deploy staging, run synthetic import/report/restore checks, promote exact digest after acceptance. Backward-compatible expand/migrate/contract DB schema releases; backup and test restore before risky migrations. Rollback application image only when schema backward compatible, otherwise forward fix or restored backup under incident procedure. Feature flag connector availability by country/entitlement; default off.

## Operations
Structured logs with request ID and org pseudonym, no raw financial data; metrics: HTTP latency/errors, import rows/errors/age, reconciliation variance counts, report incomplete reasons, queue lag, DB capacity, failed backups, FX gaps, export failures. Alerts to responsible operator; incident runbook includes containment and key rotation. Daily full backups plus PITR/WAL; proposed RPO ≤1h, RTO ≤4h subject to tested provider capacity and budget. Keep encrypted offsite copy with access separation; monthly restoration in isolated environment and before paid pilot. Verify DB and object-store consistency and audit checkpoint after restore. Secure secret manager/KMS, rotation, environment-specific keys; never use production keys in local/staging. Retention/deletion schedule pending legal review; Stage 02 provisional values in 08 are not compliance claims.

## Capacity and costs
Scale first by measuring slow reports and job queue, indexing `(organization_id,account_id,effective_at,id)` and asynchronous export. Avoid premature sharding/microservices; tenant isolation always at row/query level. Stage 01 $325–1,300/month illustrative infrastructure/support allowance is **not a production quote**; collect regional managed DB, KMS, storage, monitoring and data-provider quotes before launch.


### Implemented Stage 05.5 amendment
The development object store runs on the internal network without a published port; its credential volume is distinct from the application encryption key. Local reference storage is not approval for production deployment. See [ADR 0009](../adr/0009-statement-imports.md) and [operation/retention limits](../49_Statement_Import_And_Deduplication_Specification.md).

## Stage 06 operations and non-deployment

Reporting belongs inside the existing API, PostgreSQL, Redis/Celery and private object-store topology. Run rendering locally in the worker; neither upload private data to an external PDF vendor nor honor remote image URLs. Roll out database migration separately under normal change control. Monitor queue age, fenced retry exhaustion, expiry/purge backlog, safe generation failures and byte counts without logging report content, names, cookies, per-transaction figures or object keys. Logical expiry must not depend on maintenance cadence. Lock only around consistent capture/claim/publish checks, not slow rendering, network I/O or streaming to a client.

[Secure report lifecycle](../63_Report_Snapshot_And_Secure_Export_Specification.md) and [evidence requirements](../61_Stage_06_Test_Report.md) describe synthetic Compose verification. CI infrastructure is not a production environment. No deployment, live provider integration, production KMS/backup/restore proof or RPO/RTO commitment is part of Stage 06.

## No banking rollout in Stage 07

Keep the production settings mode disabled; isolated synthetic Compose uses
an explicitly separate disposable project and runtime-generated credential
keyring. Use the same private services and writable non-root Beat schedule
established by Stage 06. Availability of an optional Plaid Sandbox runtime
is not evidence of live production. Key management, backups and restore
procedures require separate commercial verification. See [the test runbook](../70_Stage_07_Banking_Operations_Runbook.md).
