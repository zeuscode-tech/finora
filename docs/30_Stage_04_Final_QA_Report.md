# 30 — Stage 04.1 final QA report

**12 December 2026, Bishkek.** This document records actual checks; the gate verdict depends on the final revision's CI run.

## Repository and reconciliation

- GitHub: https://github.com/zeuscode-tech/finora, owner `zeuscode-tech`, Public, main baseline `58e2ba68f54c4f31d9cd460acc9dae65376327ac`.
- Draft PR: https://github.com/zeuscode-tech/finora/pull/1, branch `fix/stage-04-foundation-hardening` from remote main. No visibility change, force push, remote history rewrite or unrelated-history merge.
- Original checkout preserved in local `safety/stage-04-before-hardening`. All 135 baseline tracked file blobs matched remote main; no local-only file content was discarded. In the replacement environment, an additional safety branch and stash preserve connector-backed intermediate edits; the working checkout was fetched and aligned with the actual remote feature branch.
- Network Git fetch works, but command-line push has no credentials in the replacement container. Authenticated GitHub file updates produced the remote commits; their SHA differs from local intermediate commits.

## Implemented work

- Ordered organization row locks before invitation locks, with PostgreSQL concurrency coverage for two owners, last-owner downgrade, simultaneous transfers, double acceptance, duplicate invites, acceptance/revocation race, and stale authorization after revocation. Tests use separate connections and verify final database state.
- Reconciled foundation OpenAPI 3.1 as v1.0.1 under ADR 0004: session auth status semantics, `new_password`, profile locale/timezone, paginated organizations/memberships/invitations/audit, owner transfer reauthentication and `TRANSFER`, structured errors, and previously undocumented foundation/health routes. Organization deletion request deliberately remains deferred pending safe retention/export lifecycle. Financial routes are unchanged and unimplemented.
- Added PostgreSQL JSON schema contract tests for implemented foundation responses, including health, recovery, invitation revocation, role change and ownership transfer. Added Redis-backed login and recovery throttling, token expiry/reuse, origin/CSRF, secure-cookie, tenant and session checks.
- Added eight real Chromium journeys through Next.js, Django, PostgreSQL, Redis and Mailpit. No API success mocks. Added screen captures and overflow assertions at 1440, 1280, 768 and 390 px.
- Fixed Viewer visibility of an owner-only Team action. Made mobile Team table readable as cards with an empty invitation state, and corrected the mobile landing header button layout. Backend authorization is independent of UI visibility.

## Verified evidence

| Check | Observed result | Evidence |
|---|---|---|
| PostgreSQL backend, migrations, Redis tests | 24/24 tests; checks and migration consistency passed | https://github.com/zeuscode-tech/finora/actions/runs/48846376164 |
| OpenAPI validator | `OpenAPI valid: 58 paths` | Same run, backend job |
| Frontend | ESLint, TypeScript, one unit test and production build passed | Same run, frontend job |
| Security | Gitleaks history scan found no leaks; npm production audit found 0 vulnerabilities; pip-audit found no known vulnerabilities | Same run, security job |
| Compose and Mailpit | PostgreSQL migration, real registration/verification/login/company/audit/logout HTTP smoke passed | Same run, compose-smoke job |
| Browser flows A–H | 8/8 passed, including Editor/Viewer, revocation, password reset, mobile and cross-tenant access | Same run, compose-smoke job |
| Responsive captures | 33 PNGs; overflow assertions for seven screens at four widths passed | https://github.com/zeuscode-tech/finora/actions/runs/48846165670/artifacts |

CI `48846376164` predates the last mobile empty-state polish. The final branch run must pass before merging. Local Docker is unavailable; CI is the integration environment.

## Visual review and limits

Figma file `yge8b047D29ZT1aTnlbrBc` and empty dashboard node `4:93` were inspected as design references. Manual screenshots inspected: landing, registration, login, company onboarding, empty overview, Team, settings and permission denied, with particular attention to mobile 390 px and overview 768/1440 px. The initial screenshots showed a clipped Team action column and landing header overlap; both were corrected, and the later screenshots show the corrected layouts. Sample balances in Figma were intentionally not implemented in Stage 04. A pixel-level review of every frame, assistive-technology testing and real-user testing remain pending.

No application financial models, reports, imports, bank connections, checkout or paid services were added. The audit digest chain is transactional but lacks an external tamper-evident checkpoint. Production incident exercises and full accessibility validation remain future work. A qualified finance professional must review methodology before a paid pilot.

## Stage 05 gate

The final branch CI result and verified PR/main SHA determine readiness. Do not merge a failing or unverified PR. Stage 05 should start with immutable source records and financial accounts, then deterministic Decimal fixtures and reconciled reporting per Stage 02, without live bank access.

## Final verified verdict — 12 December 2026

**READY FOR STAGE 05 (foundation gate).** PR [#1](https://github.com/zeuscode-tech/finora/pull/1) merged into `main` as `e5b25eee63d8be34cd9ec304cf8ddd74a1d9b639`. The final PR head `f669c3d70e703fab04b6b4db1cb7345c0ceaec10` passed all four jobs in [CI run 48847856852](https://github.com/zeuscode-tech/finora/actions/runs/48847856852): 24 PostgreSQL tests, migration consistency, OpenAPI 58 paths, frontend lint/typecheck/unit/build, security audits, Compose/Mailpit and 8/8 browser workflows. The merge preserves the tested tree. The resulting main-branch CI run is [48848461699](https://github.com/zeuscode-tech/finora/actions/runs/48848461699); its final result is reported separately in that run, not inferred here.

This verdict authorizes starting Stage 05 implementation of the approved financial core; it is not approval for a paid pilot or a claim of operational compliance. Remaining tasks include full accessibility testing, real-user validation, external audit checkpoint, incident exercise and finance-professional review before a paid pilot. Local Docker was unavailable; integration tests ran in GitHub Actions.
