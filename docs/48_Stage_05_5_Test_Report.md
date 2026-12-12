# Stage 05.5: verification record

Source baseline: [Stage 05.4 on main](https://github.com/zeuscode-tech/finora/commit/f88664b363c9b9e435279ae77cbada416c47d7cf), 150 backend, 13 frontend unit, 49 browser journeys. [PR #7 + current checks](https://github.com/zeuscode-tech/finora/pull/7/checks) and [independent push runs on main](https://github.com/zeuscode-tech/finora/actions/workflows/foundation.yml?query=branch%3Amain+event%3Apush) are authoritative for the shipping revision. The release report links the final revision directly. A PR build, a running job or this document is not a green main check. The release report must use the SHA-specific final link.

## Actually exercised

| Check | Evidence |
|---|---|
| Django with PostgreSQL and real Redis | 181 passed; 0 failed, 0 skipped. 150 prior and 31 new: 21 service/database/contract cases plus 10 parser and isolation cases. Financial tests use real PostgreSQL transactions and multiple independent DB connections for lock/revocation races. They use in-memory test transport for storage/dispatch; the separate browser stack does not. |
| Upgrades | Stage 05.2, 05.3, 05.4 and [05.5 upgrade exercises](../tests/migrations/stage_05_5_upgrade.py) passed on a disposable database; Django model/migration check found no changes. Compared identities, stock, observations, source, transaction, allocation, links and frozen valuation revisions, including a real preexisting manual rate override. Verified rollback of empty import schema and reapply; a populated downgrade is refused, preserving data rather than claiming destructive reversibility. Never run the fixture on a customer DB. |
| Frontend | Lint and TypeScript check passed; 16 unit tests passed, 0 failed/skipped (13 old + 3 on explicit consent, queue and zero/unknown distinction); production build succeeded. |
| Browser entry point | **62 passed, 0 failed/skipped**: foundation 8; financial accounts 8; transactions 9; relationships 13; FX 11; statement imports 13. Real production-built Next frontend, Django sessions/CSRF, PostgreSQL, Redis, Mailpit and Celery; local integrated verification used a private S3-compatible HTTP emulator. The independent Compose job uses source-pinned MinIO and verifies authenticated encrypted read plus unsigned denial. No mock of successful upload, ledger, FX or rollback in the browser tests. |
| Security and contract | OpenAPI 3.1 / API 1.0.6 valid, 61 paths; HTTP/persistence tests validate real responses. npm production audit and pip-audit on resolved backend requirements reported no known vulnerabilities. CI additionally scans Git history with redacted Gitleaks. “No known” is not proof of no vulnerabilities. |
| Accessibility/responsive | 1440/1280/768/390 measured in actual Chromium with overflow assertions, mobile entry, keyboard/modal and role visibility. Selected [unaltered PNGs](evidence/stage-05-5) plus full `finora-statement-import-screenshots` artifact in the Actions run. No claim of full WCAG conformance. |

The first hosted Compose run found the upstream prebuilt storage tag was not anonymously distributed (registry 401, no browser assertion ran). The fix builds the verified, source-only official security release; it does not skip the real private-store job or substitute a public bucket. A later hosted browser run exposed a polling race: two individually valid queries could pair an old batch status with a completed job. The detail response now obtains both from one PostgreSQL MVCC snapshot; a regression test holds the former batch object across a committed rollback. The browser assertion was not weakened. Terminal results are tied to the commit that actually ran, not to an earlier badge.

## Independent numerical evidence

Expected values are literal [reviewed oracles](../tests/fixtures/stage-05-5-import-oracle.json), not computed by the import service to generate expectations. With a USD bank opening at 1,000, the seven accepted native movements total +255 (+510 / −255), yielding **1,255**; independent cash **100**, native USD total **1,355**. One repeated verified ID is skipped; one invalid value is blocked and explicitly excluded. Opening/observation are never counted as a movement. This does not establish complete bank coverage.

| Case | Observed result |
|---|---|
| A/B: native stock and repeat | 7 posted, 1 skipped, 1 invalid, ledger 1,255. Identical replay across receipt expiry returned the same permanent event(s). Verified IDs survive reordered overlap; conflicting facts blocked. |
| C/D: ambiguity | 100 plus two distinct +25 events produced **150**. Possible duplicate cannot be silently skipped or posted; a verified supported link is scoped to the target account. Reordered/same-ID conflicting events did not overwrite original facts. |
| E: FX | EUR native **120** remains exact. First +100 valued as **110** base; +20 initially **FX_MISSING** with null base amount. Deliberate later rate made it **24**, while retaining the earlier revision and original values. |
| F: compensation | 1,000 + two imported events (+200, −80) + independent +30 = **1,150**. Owner rollback reverses only the imported +120 net. Balance **1,030**, with original and opposite events still inspectable. Active transfer dependency/role denial does not partially compensate. |

## Reproduction

Use [development stack instructions](47_Stage_05_5_Implementation_Report.md); use generated accounts and only synthetic inputs. Repository CI runs every suite in a separate clean stack. The SQL exercise requires a disposable `finora_test` database and `FINORA_DISPOSABLE_MIGRATION_TEST=1`; every exercise aborts if its expected baseline is absent.

```sh
(cd backend && python manage.py test tests)
python backend/manage.py makemigrations --check --dry-run
python tests/contracts/validate_contract.py
(cd frontend && npm ci && npm run lint && npm run typecheck && npm test && npm run build)
python -m pip_audit -r backend/requirements.txt
(cd frontend && npm audit --package-lock-only --omit=dev --audit-level=high)
# In the disposable Compose test environment after migrations and explicit synthetic FX seed:
python tests/e2e/import_flows.py
```

The import browser runner executes canonical CSV, multi-sheet XLSX and locale, invalid file and remap, file/confirmation replay, ID overlap, distinct similar inputs, missing FX, stale denial, eligible/blocked rollback, read-only/foreign URL, mobile keyboard, and a real interrupted worker/resume. It waits for persistent status; it does not interpret a timeout as success. The integration configuration, fixtures, exact dependency commands, migration order and artifact retention are [in the workflow](../.github/workflows/foundation.yml).
