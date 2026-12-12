# Stage 05.5: statement imports

**Scope.** From [Stage 05.4](https://github.com/zeuscode-tech/finora/commit/f88664b363c9b9e435279ae77cbada416c47d7cf), one account and one statement at a time. The existing signed ledger is the only posting system. File upload, mapping, preview and confirmation are distinct actions. No financial movement occurs until an authorized user approves an exact version. [Delivery PR and check status](https://github.com/zeuscode-tech/finora/pull/7), [test evidence](48_Stage_05_5_Test_Report.md), [rules](49_Statement_Import_And_Deduplication_Specification.md), [Stage 05.6 handoff](50_Stage_05_6_Handoff.md).

## Implementation map

| Layer | Implementation and responsibility |
|---|---|
| Persistence | [models](../backend/apps/ingestion/import_models.py); [schema migration](../backend/apps/ingestion/migrations/0003_statement_import.py), [PostgreSQL invariants](../backend/apps/ingestion/migrations/0004_statement_guards.py). ImportBatch owns account/file identity. ImportMapping versions, ImportPreview/ImportRecord freeze review; ImportRaw separates expiring ciphertext; ImportOutcome distinguishes owning from referencing a movement; ImportJob is the durable outbox. |
| Commands | [services](../backend/apps/ingestion/services.py), [task implementation](../backend/apps/ingestion/tasks.py), [views](../backend/apps/ingestion/views.py). Session/CSRF, pagination, structured errors, organization locking and shared audit. A stale decision may need a fresh preview; a transport timeout is not evidence of success. |
| Parsing | [bounded file parser](../backend/apps/ingestion/parser.py), [isolated execution](../backend/apps/ingestion/isolated.py), [normalization](../backend/apps/ingestion/normalization.py), [review and identity](../backend/apps/ingestion/review.py). Edition-specific layouts are explicit, not guessed. |
| Financial effects | The existing [posting service](../backend/apps/finance/services.py) writes native movement, source, initial unclassified allocation and Stage 05.4 valuation. Transaction detail links back to the originating row. The batch source for reversals is distinct from a manual void. |
| Storage | [envelopes and private bucket](../backend/apps/ingestion/storage.py), [expiry](../backend/apps/ingestion/retention.py), [local infrastructure](../compose.yaml). No original-file or generic raw-row download API. |
| UI | [history/upload](../frontend/src/components/import-list.tsx), [mapping/review/result/rollback](../frontend/src/components/import-detail.tsx); existing account and transaction screens link to the working flow. Mobile and error examples are in [evidence](evidence/stage-05-5). |

## Contract and decisions

[OpenAPI 1.0.6](architecture/10_API_Specification.yaml), 61 distinct paths. Under the existing `/api/v1/organizations/{orgId}` prefix:

- `GET|POST /imports` for cursor-paged history and private multipart upload.
- `GET /imports/{id}`, `GET|POST /imports/{id}/preview`, `POST /imports/{id}/confirm`, `POST /imports/{id}/rollback`.
- Existing planned `GET|POST /import-mappings`; narrow new `POST /imports/{id}/retry` for explicitly authorized recovery of a retry-exhausted infrastructure failure. Same endpoint does not retry unsafe rollback or reinterpret a posted batch.
- Lists, preview and detail expose tenant-protected normalized evidence and outcomes. Monetary JSON fields are strings. Write requests carry idempotency keys; batch mutations use current ETag. A 202 means accepted/queued, not posted.

The previous design/API included illustrative bank connections, preview data without durable evidence, and manual-only provenance. These are not proof of a financial source. The new ADR makes the minimal reviewed differences explicit: [0009](adr/0009-statement-imports.md). No new transaction accounting formula, user role or auto-reconciliation status. The actual Figma reviewed included import history (5:279), upload (5:419), mapping (5:550), preview/duplicates (5:691, 5:782), confirm/progress/result/rollback (5:857, 5:926, 5:993, 6:68), and responsive handoff (14:12, 14:26, 14:45, 17:99, 17:115). Existing shared shell/navigation and form components remain in use.

## Operating the development stack

```sh
cp .env.example .env
docker compose up -d --build
docker compose exec -T api python manage.py migrate
docker compose exec -T api python manage.py seed_currencies
docker compose exec -T api python -m apps.ingestion.storage_smoke
docker compose exec -T api python manage.py statement_maintenance --limit 100
```

Use an active verified account from the ordinary web entry point, select an organization, open Imports, and upload the synthetic [bank fixture](../tests/fixtures/stage-05-5-bank.csv). Select Date=1, Description=2, Amount=3, External ID=4, provide a stable test scheme, choose account currency, review, explicitly exclude the invalid row and confirm. CSV row positions in the UI start at one. A reviewer should see seven postings and one skip; not all rows are successful. No need for a bank account, public upload, paid API, or real statement.

Run Celery worker and beat from Compose. Broker messages contain scoped IDs only; claim, phase, lease and sanitized error are in PostgreSQL. Beat redelivers queued/expired work every minute; expiry runs every 15 minutes. Use `statement_maintenance --recover` for explicit redelivery. List aging jobs by phase/lease and batches by error/expiry, not input contents. Dry-run is default; `--apply` purges eligible encrypted originals and raw values. For orphan scan add `--orphans`; pass returned `next_cursor` via `--cursor` between bounded pages. Follow storage retention and key handling in [49](49_Statement_Import_And_Deduplication_Specification.md). Use separate identity/policy, key-management, TLS, monitoring and restore controls before any production rollout.

