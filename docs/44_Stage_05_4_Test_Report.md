# Stage 05.4 — What was actually verified

Baseline: [Stage 05.3](https://github.com/zeuscode-tech/finora/actions/runs/48985870324). [Delivery PR and final checks](https://github.com/zeuscode-tech/finora/pull/6/checks) · [independent main push runs](https://github.com/zeuscode-tech/finora/actions/workflows/foundation.yml?query=branch%3Amain) · [implementation CI checkpoint](https://github.com/zeuscode-tech/finora/actions/runs/48990850932). PR readiness is gated on the final submitted revision, not the earlier checkpoint.

| Suite | Actual result on final application code |
| --- | --- |
| Django, PostgreSQL + Redis | 150 passed, 0 failed/skipped (112 existing + 38 new) |
| Frontend unit | 13 passed, 0 failed/skipped |
| Frontend checks | ESLint, TypeScript, production Next.js build passed |
| OpenAPI | 3.1 document, API v1.0.5, 60 paths; request/response schemas exercised against real API |
| Chromium, five independent authenticated stacks | Foundation 8/8; accounts 8/8; transactions 9/9; relationships 13/13; FX 11/11 = **49/49**, no mocked successful financial responses |
| Data upgrade | Existing 05.1 native stocks, 05.2 facts and 05.3 relationships preserved on upgrade, empty-FX reverse and reapply; bounded backfill and rejection of destructive populated-FX downgrade verified |
| Integration/security | CI preserves seven jobs and adds an eighth FX browser job. Docker Compose/API/Mailpit smoke, secret scan, dependency audits run on GitHub Actions; Docker was not available in the local runner. |

Local application checks used real PostgreSQL 16.2, Redis, Mailpit, Django, production-built Next.js and Chromium; Compose CI uses the pinned project services. Local tests did not weaken CSRF, login/rate limiting, roles, or tenancy. ECB network access is **not** required for these suites: browser fixtures use the opt-in, persisted, labeled reference ingestion path.

## Independent numerical fixtures, not examples derived from production

[Independent values](../tests/fixtures/stage-05-4-fx-oracle.json) · [FX and provider tests](../backend/tests/test_fx.py) · [race, DB, auth and wire tests](../backend/tests/test_fx_races.py).

| Case | Checked expected result |
| --- | --- |
| A/B/C | EUR 100 at 1.10 → USD 110.00. Missing day stays null; explicit resolution restores 110.00. New 1.12 correction → 112.00; pinned 110.00 still reproduces. |
| D/E | Two individually rounded USD 0.06 postings total 0.12, signed mirror −0.12. Negative split −0.11 apportions −0.06 and −0.05. |
| F | JPY ±150.5 → ±150, ±151.5 → ±152. KWD ±0.3055 → ±0.306. A real rounded zero is distinct from no evidence. |
| G | Matched legs −110/+110 give 0.00 translation effect; −2 fee is independent. Other-side reference legs −120/+118 give −2.00 translation effect, not operating loss. |
| H/I | Original base 110, refund −24, known flow 86; native refundable remainder 80. Original and later compensation net to zero in native currency, but different historic days can give 110 then cumulative −10 in base. |
| J/K | 2024-04-01 19:00 UTC is April 2 in Bishkek; later timezone edits do not move the date. Earlier independent native oracle preserved: bank USD 1,255, cash 100, owned 1,355, principal 250; separate test-only revenue 180, expense 75, surplus 105. No report endpoint is implied. |

Negative tests cover unavailable/future/wrong-day rates, raw decimal lexical rejection, maximum values and overflow, pending exclusion, unknown completeness, immutable facts, forged cross-scope lineage and incorrect provider/transaction facts using direct SQL. Concurrent writers cover duplicate and competing overrides, backfill/ingestion, reclassification, link changes and membership revocation. Stale writes leave no extra snapshot; exact replay after temporary receipt expiry reuses original evidence; audit failure rolls back. Viewer, foreign organization, revoked membership, CSRF, secret-free provider inputs and correct cache scoping are exercised.

## Browser evidence

[Actual workflows](../tests/e2e/fx_flows.py) passed: (1) filter the register and check source/direction; (2) identity without provider; (3) foreign amount and unchanged native balance; (4) missing queue/no false zero; (5) Editor resolves and refreshes; (6) Owner correction plus previous revision; (7) invalid/stale entries cannot persist; (8) execution vs reporting and separate fee; (9) Viewer denial; (10) isolation across workspaces and direct URLs; (11) mobile correction and negative half-even value.

Real screenshots, with synthetic financial records only: [reference register · 1440](evidence/stage-05-4/fx-reference-1440.png), [history · 1280](evidence/stage-05-4/fx-history-1280.png), [cross-currency transfer · 1280](evidence/stage-05-4/fx-cross-currency-1280.png), [missing queue · 768](evidence/stage-05-4/fx-missing-queue-768.png), [read-only Viewer · 768](evidence/stage-05-4/fx-viewer-768.png), [override confirmation · 390](evidence/stage-05-4/fx-override-confirmation-390.png), [mobile correction · 390](evidence/stage-05-4/fx-mobile-correction-390.png). The `finora-fx-screenshots` Actions artifact contains all seven states at each width (28 images, retained 14 days); the seven linked here remain in Git. Horizontal overflow, form labels, focus behavior, keyboard close/return and responsive content were checked; this is not a full accessibility audit.

## Reproduce

Run `docker compose up -d --build`, migrate and seed currencies as in [README](../README.md). Execute `docker compose exec -T api python manage.py test tests`, `docker compose exec -T api python manage.py makemigrations --check --dry-run`; run `npm ci && npm run lint && npm run typecheck && npm test && npm run build` in `frontend/`. The [workflow](../.github/workflows/foundation.yml) contains exact validation, migration, Playwright and security commands. Start each browser family with its own ephemeral test database/Redis/Mailpit to keep real abuse controls. For FX only, explicitly enable the synthetic fixture switch on that isolated stack and run `seed_demo_fx 2024-04-01 EUR USD 1.10 --revision fx-browser-fixture` before `python3 tests/e2e/fx_flows.py`. Never seed a shared operational database.
