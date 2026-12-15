# 28 — API implementation matrix

OpenAPI v1.0.12 covers 111 paths and 140 operations (139 implemented). Stage 09 adds seven local billing operations. The account deletion-request remains deferred.

| Method / path | Status | Contract note |
|---|---|---|
| `GET /billing/plans` | Implemented Stage 09, synthetic mode | Authenticated illustrative plan catalog; no live offer. |
| `GET /organizations/{orgId}/billing` | Implemented Stage 09, synthetic mode | Membership-scoped state and owner-only simulated invoice history. |
| `POST /organizations/{orgId}/billing/changes` | Implemented Stage 09, synthetic mode | Owner-only scheduled change/resumption with password reauthentication and expected revision; no payment activation. |
| `POST /organizations/{orgId}/billing/checkout/preview` | Implemented Stage 09, local test only | Owner-only local quote; confirms plan version and interval without taking payment. |
| `POST /organizations/{orgId}/billing/checkout` | Implemented Stage 09, local test only | Owner-only confirmation creates a pending local intent; no external provider or paid activation. |
| `GET /organizations/{orgId}/billing/checkout/{intentId}` | Implemented Stage 09, local test only | Reads checkout status for the authorized owner in the same organization. |
| `POST /billing/webhooks/local-test` | Implemented Stage 09, local test only | Disabled outside the local test adapter; signed synthetic evidence enters the durable worker queue. |
| `GET /auth/csrf` | Implemented, contract sample tested | Session bootstrap for authenticated browser actions. |
| `POST /auth/verify-email/resend` | Implemented, contract sample tested | Non-enumerating verification response. |
| `GET /auth/me` | Implemented, deprecated | Alias of GET /me. |
| `PATCH /auth/me` | Implemented, deprecated | Alias of PATCH /me. |
| `GET /organizations/{orgId}/my-membership` | Implemented, contract sample tested | Current scoped role. |
| `GET /health/live` | Implemented, contract sample tested | Root server, outside /api/v1. |
| `GET /health/ready` | Implemented, contract sample tested | Root server database readiness. |
| `POST /auth/register` | Implemented, contract sample tested | Response checked by PostgreSQL API test. |
| `POST /auth/verify-email` | Implemented, contract sample tested | OpenAPI now records HTTP 200. |
| `POST /auth/login` | Implemented, contract sample tested | OpenAPI records HTTP 200 and timezone. |
| `POST /auth/logout` | Implemented, contract sample tested | OpenAPI now records HTTP 200. |
| `POST /auth/password/request` | Implemented, contract sample tested | OpenAPI now records HTTP 200. |
| `POST /auth/password/reset` | Implemented, contract sample tested | Uses new_password and HTTP 200. |
| `GET /me` | Implemented, contract sample tested | Canonical profile route. |
| `PATCH /me` | Implemented, contract sample tested | Locale and IANA timezone. |
| `GET /organizations` | Implemented, partially tested | Returns Page items/meta as documented. |
| `POST /organizations` | Implemented, contract sample tested | Response checked by PostgreSQL API test. |
| `GET /organizations/{orgId}` | Implemented, contract sample tested | Response checked by PostgreSQL API test. |
| `PATCH /organizations/{orgId}` | Implemented, contract sample tested | Response checked by PostgreSQL API test. |
| `POST /organizations/{orgId}/deletion-request` | Deferred / unimplemented | — |
| `GET /organizations/{orgId}/memberships` | Implemented, partially tested | Membership includes email and user_id in v1.0.1. |
| `PATCH /organizations/{orgId}/memberships/{id}` | Implemented, contract sample tested | Response checked by PostgreSQL API test. |
| `POST /organizations/{orgId}/ownership-transfer` | Implemented, partially tested | Requires target_membership_id, password reauthentication and TRANSFER confirmation. |
| `GET /organizations/{orgId}/invitations` | Implemented, contract sample tested | Response checked by PostgreSQL API test. |
| `POST /organizations/{orgId}/invitations` | Implemented, contract sample tested | Response checked by PostgreSQL API test. |
| `DELETE /organizations/{orgId}/invitations/{id}` | Implemented, contract sample tested | Response checked by PostgreSQL API test. |
| `POST /invitations/accept` | Implemented, contract sample tested | Response checked by PostgreSQL API test. |
| `GET /organizations/{orgId}/accounts` | Implemented Stage 05.1 | Real PostgreSQL response validated; see ADR 0005 |
| `POST /organizations/{orgId}/accounts` | Implemented Stage 05.1 | Real PostgreSQL response validated; see ADR 0005 |
| `GET /organizations/{orgId}/accounts/{id}` | Implemented Stage 05.1 | Real PostgreSQL response validated; see ADR 0005 |
| `PATCH /organizations/{orgId}/accounts/{id}` | Implemented Stage 05.1 | Real PostgreSQL response validated; see ADR 0005 |
| `GET /organizations/{orgId}/accounts/{id}/balance-snapshots` | Implemented, extended 05.7 | Explicit version at each observed instant; historical observations remain readable. |
| `POST /organizations/{orgId}/accounts/{id}/balance-snapshots` | Implemented Stage 05.1 | Real PostgreSQL response validated; see ADR 0005 |
| `GET /organizations/{orgId}/transactions` | Implemented Stage 05.2 | Real request/response and role tests; ADR 0006 |
| `POST /organizations/{orgId}/transactions` | Implemented Stage 05.2 | Real request/response and role tests; ADR 0006 |
| `GET /organizations/{orgId}/transactions/{id}` | Implemented, extended 05.6 | Active settlement links: up to 50 per page, signed revision-bound cursor. Complete component totals and protection do not depend on the visible page. |
| `POST /organizations/{orgId}/transactions/{id}/classifications` | Implemented Stage 05.2 | Real request/response and role tests; ADR 0006 |
| `POST /organizations/{orgId}/transactions/{id}/void` | Implemented Stage 05.2 | Real request/response and role tests; ADR 0006 |
| `GET /organizations/{orgId}/categories` | Implemented Stage 05.2 | Real request/response and role tests; ADR 0006 |
| `POST /organizations/{orgId}/categories` | Implemented Stage 05.2 | Real request/response and role tests; ADR 0006 |
| `PATCH /organizations/{orgId}/categories/{id}` | Implemented Stage 05.2 | Real request/response and role tests; ADR 0006 |
| `GET /organizations/{orgId}/transfers` | Implemented, PostgreSQL contract-tested | See [relationship invariants](41_Financial_Relationships_Specification.md). |
| `POST /organizations/{orgId}/transfers` | Implemented, PostgreSQL contract-tested | See [relationship invariants](41_Financial_Relationships_Specification.md). |
| `DELETE /organizations/{orgId}/transfers/{id}` | Implemented, PostgreSQL contract-tested | See [relationship invariants](41_Financial_Relationships_Specification.md). |
| `GET /organizations/{orgId}/refunds` | Implemented, PostgreSQL contract-tested | See [relationship invariants](41_Financial_Relationships_Specification.md). |
| `POST /organizations/{orgId}/refunds` | Implemented, PostgreSQL contract-tested | See [relationship invariants](41_Financial_Relationships_Specification.md). |
| `DELETE /organizations/{orgId}/refunds/{id}` | Implemented, PostgreSQL contract-tested | See [relationship invariants](41_Financial_Relationships_Specification.md). |
| `GET /organizations/{orgId}/loans` | Implemented, PostgreSQL contract-tested | See [relationship invariants](41_Financial_Relationships_Specification.md). |
| `POST /organizations/{orgId}/loans` | Implemented, PostgreSQL contract-tested | See [relationship invariants](41_Financial_Relationships_Specification.md). |
| `GET /organizations/{orgId}/loans/{id}` | Implemented, PostgreSQL contract-tested | See [relationship invariants](41_Financial_Relationships_Specification.md). |
| `PATCH /organizations/{orgId}/loans/{id}` | Implemented, PostgreSQL contract-tested | See [relationship invariants](41_Financial_Relationships_Specification.md). |
| `GET /organizations/{orgId}/obligations` | Implemented Stage 05.6 | Signed keyset, fixed knowledge time, due date filters and native totals before pagination. |
| `POST /organizations/{orgId}/obligations` | Implemented Stage 05.6 | Positive exact currency amount; idempotent informational commitment, not cash. |
| `GET /organizations/{orgId}/obligations/{id}` | Implemented Stage 05.6 | Private history pages (default 50, max 100), safe source coordinates and pinned valuation. |
| `PATCH /organizations/{orgId}/obligations/{id}` | Implemented Stage 05.6 | Reviewed due-date correction **or** unallocated cancellation. No hard delete. |
| `POST /organizations/{orgId}/obligations/{id}/settlements` | Implemented Stage 05.6 | Independent native and obligation caps; pins classification, component, FX and any explicit execution evidence. |
| `POST /organizations/{orgId}/obligations/{id}/settlements/{settlementId}/release` | Implemented Stage 05.6 | Documented release, never a cash refund. Replaying returns the original settlement at its current authorized state. |
| `GET /organizations/{orgId}/import-mappings` | Implemented, scoped and tested | [Stage 05.5 contract and evidence](48_Stage_05_5_Test_Report.md). |
| `POST /organizations/{orgId}/import-mappings` | Implemented, scoped and tested | [Stage 05.5 contract and evidence](48_Stage_05_5_Test_Report.md). |
| `GET /organizations/{orgId}/imports` | Implemented, scoped and tested | [Stage 05.5 contract and evidence](48_Stage_05_5_Test_Report.md). |
| `POST /organizations/{orgId}/imports` | Implemented, scoped and tested | [Stage 05.5 contract and evidence](48_Stage_05_5_Test_Report.md). |
| `GET /organizations/{orgId}/imports/{id}` | Implemented, extended 05.6 | Rollback blockers are paged by a signed resource revision. The 409 continuation is a relative authorized detail URL, not a fresh rollback request. |
| `POST /organizations/{orgId}/imports/{id}/preview` | Implemented, scoped and tested | [Stage 05.5 contract and evidence](48_Stage_05_5_Test_Report.md). |
| `GET /organizations/{orgId}/imports/{id}/preview` | Implemented, scoped and tested | [Stage 05.5 contract and evidence](48_Stage_05_5_Test_Report.md). |
| `POST /organizations/{orgId}/imports/{id}/confirm` | Implemented, scoped and tested | [Stage 05.5 contract and evidence](48_Stage_05_5_Test_Report.md). |
| `POST /organizations/{orgId}/imports/{id}/rollback` | Implemented, scoped and tested | [Stage 05.5 contract and evidence](48_Stage_05_5_Test_Report.md). |
| `POST /organizations/{orgId}/imports/{id}/retry` | Implemented, guarded infrastructure retry | [ADR 0009](adr/0009-statement-imports.md). |
| `GET /organizations/{orgId}/reconciliations` | Implemented Stage 05.7 | Newest recorded first. Optional account filter; from inclusive / to_exclusive on frozen local start date. |
| `POST /organizations/{orgId}/reconciliations` | Implemented Stage 05.7 | Preview precondition; missing observation is explicit null. Never creates a cash adjustment. |
| `GET /organizations/{orgId}/reconciliations/preview` | Implemented Stage 05.7 | Exact native [start, end), bounded snapshot candidate and ETag. No check or observation saved. |
| `GET /organizations/{orgId}/reconciliations/coverage` | Implemented Stage 05.7 | Source candidates, operator declarations and gaps, independently from balance arithmetic. |
| `POST /organizations/{orgId}/reconciliations/coverage` | Implemented Stage 05.7 | Reasoned, scoped declaration, correction or withdrawal using current coverage ETag. |
| `GET /organizations/{orgId}/reconciliations/{id}` | Implemented Stage 05.7 | Pinned decision plus separate current native and reporting staleness. |
| `GET /organizations/{orgId}/reconciliations/{id}/evidence` | Implemented Stage 05.7 | Ordered posting, relationship (up to 25 lifecycle events per chunk) or coverage evidence. Scoped cursor, optional kind filter and matching count. |
| `POST /organizations/{orgId}/reconciliations/{id}/review` | Implemented Stage 05.7 | Reasoned, explicit review with detail ETag. New immutable decision, never a flag toggle. |
| `GET /organizations/{orgId}/dashboard` | Implemented Stage 06 | Management overview. |
| `GET /organizations/{orgId}/reports/cash-flow` | Implemented Stage 06 | Cash flow. |
| `GET /organizations/{orgId}/reports/operating-result` | Implemented Stage 06 | Cash-basis operating result. |
| `GET /organizations/{orgId}/reports/obligations` | Implemented Stage 06 | Organization-wide obligation aging. |
| `POST /organizations/{orgId}/reports/snapshots` | Implemented Stage 06 | Capture the reviewed report. |
| `GET /organizations/{orgId}/reports/snapshots/{id}` | Implemented Stage 06 | Read a private captured report. |
| `GET /organizations/{orgId}/reports/snapshots/{id}/evidence` | Implemented Stage 06 | Page the captured source evidence. |
| `GET /organizations/{orgId}/reports/exports` | Implemented Stage 06 | List own report exports. |
| `POST /organizations/{orgId}/reports/exports` | Implemented Stage 06 | Queue a private CSV/PDF export. |
| `GET /organizations/{orgId}/reports/exports/{id}` | Implemented Stage 06 | Read own job status. |
| `GET /organizations/{orgId}/reports/exports/{id}/download` | Implemented Stage 06 | Download verified bytes by authenticated request. |
| `GET /organizations/{orgId}/exchange-rates` | Implemented 05.4 | Directed reference register; tenant-scoped missing and frozen movements, date/pair/cursor, Decimal strings. |
| `POST /organizations/{orgId}/exchange-rates/overrides` | Implemented 05.4 | Reasoned transaction-local override; membership, permanent idempotency, quoted composite If-Match. |
| `POST /organizations/{orgId}/exchange-rates/resolutions` | Implemented 05.4 | Explicit eligible historical evidence reselection; same concurrency/authorization boundary. |
| `GET /organizations/{orgId}/transactions/{id}/valuations/{revision}` | Implemented 05.4 | Pinned frozen revision and optional immutable classification_revision; history never mutates on GET. |
| `GET /organizations/{orgId}/audit-events` | Implemented, contract sample tested | Response checked by PostgreSQL API test. |
| `GET /organizations/{orgId}/settings` | Implemented, contract sample tested | Response checked by PostgreSQL API test. |
| `PATCH /organizations/{orgId}/settings` | Implemented, contract sample tested | Response checked by PostgreSQL API test. |
| `GET /organizations/{orgId}/integrations/capabilities` | Implemented, isolated banking contract | Verified member: read safe banking configuration. |
| `GET /organizations/{orgId}/integrations/connections` | Implemented, isolated banking contract | Verified member: list scoped connections. |
| `GET /organizations/{orgId}/integrations/connections/{connectionId}` | Implemented, isolated banking contract | Verified member: read connection lifecycle and freshness. |
| `POST /organizations/{orgId}/integrations/reauthenticate` | Implemented, isolated banking contract | Verified Owner: reauthenticate the current Owner session. |
| `POST /organizations/{orgId}/integrations/consent/start` | Implemented, isolated banking contract | Recently reauthenticated Owner: start a single-use isolated consent attempt. |
| `POST /organizations/{orgId}/integrations/consent/complete` | Implemented, isolated banking contract | Recently reauthenticated original Owner: complete consent and discover accounts server-side. |
| `POST /organizations/{orgId}/integrations/consent/{attemptId}/cancel` | Implemented, isolated banking contract | Recently reauthenticated original Owner: cancel the issuing Owner session's pending consent. |
| `GET /organizations/{orgId}/integrations/connections/{connectionId}/accounts` | Implemented, isolated banking contract | Verified member: list redacted external accounts and mappings. |
| `POST /organizations/{orgId}/integrations/connections/{connectionId}/account-mappings` | Implemented, isolated banking contract | Recently reauthenticated Owner: set or disable explicit native-currency account mapping. |
| `POST /organizations/{orgId}/integrations/connections/{connectionId}/sync` | Implemented, isolated banking contract | Owner or explicitly delegated Editor: queue eligible transaction sync or retry. |
| `GET /organizations/{orgId}/integrations/connections/{connectionId}/sync-jobs` | Implemented, isolated banking contract | Verified member: list sync job states. |
| `GET /organizations/{orgId}/integrations/connections/{connectionId}/sync-jobs/{jobId}` | Implemented, isolated banking contract | Verified member: read one scoped sync job. |
| `POST /organizations/{orgId}/integrations/connections/{connectionId}/disconnect` | Implemented, isolated banking contract | Recently reauthenticated Owner: disable local access and request bounded remote revocation. |
| `GET /organizations/{orgId}/integrations/connections/{connectionId}/schedule` | Implemented, isolated banking contract | Verified member: read the current fetch schedule. |
| `PATCH /organizations/{orgId}/integrations/connections/{connectionId}/schedule` | Implemented, isolated banking contract | Recently reauthenticated Owner: review and change the current fetch schedule. |
| `GET /organizations/{orgId}/integrations/connections/{connectionId}/inbox` | Implemented, isolated banking contract | Verified member: list scoped immutable normalized bank events. |
| `GET /organizations/{orgId}/integrations/connections/{connectionId}/inbox/{eventId}` | Implemented, isolated banking contract | Verified member: read normalized history and review options. |
| `GET /organizations/{orgId}/integrations/connections/{connectionId}/inbox/{eventId}/history` | Implemented, isolated banking contract | Verified member: list immutable source revisions with signed pagination. |
| `POST /organizations/{orgId}/integrations/connections/{connectionId}/inbox/{eventId}/decisions` | Implemented, isolated banking contract | Verified Owner or Editor: record an explicitly reviewed source outcome. |
| `GET /organizations/{orgId}/automation/rules` | Implemented, isolated banking contract | Verified member: list deterministic rules. |
| `POST /organizations/{orgId}/automation/rules` | Implemented, isolated banking contract | Verified Owner or Editor: create a deterministic rule. |
| `GET /organizations/{orgId}/automation/rules/{id}` | Implemented, isolated banking contract | Verified member: read current rule revision. |
| `PATCH /organizations/{orgId}/automation/rules/{id}` | Implemented, isolated banking contract | Verified Owner or Editor: review a rule change or archive. |
| `GET /organizations/{orgId}/automation/rules/{id}/versions` | Implemented, isolated banking contract | Verified member: list immutable rule revisions. |
| `GET /organizations/{orgId}/automation/suggestions` | Implemented, isolated banking contract | Verified member: list deterministic suggestions. |
| `POST /organizations/{orgId}/automation/suggestions/preview` | Implemented, isolated banking contract | Verified Owner or Editor: evaluate a current posted source without changing money. |
| `GET /organizations/{orgId}/automation/suggestions/{id}` | Implemented, isolated banking contract | Verified member: read deterministic suggestion and known outcome. |
| `POST /organizations/{orgId}/automation/suggestions/{id}/decision` | Implemented, isolated banking contract | Verified Owner or Editor: accept or reject a current deterministic suggestion. |
| `POST /banking/webhooks/{mode}` | Implemented, isolated banking contract | Verified provider: accept a verified provider hint with opaque acknowledgement. |
| `GET /organizations/{orgId}/assistant/capabilities` | Implemented, read-only financial boundary | Read assistant capabilities, mode and limits. |
| `GET /organizations/{orgId}/assistant/threads` | Implemented, read-only financial boundary | List private assistant threads. |
| `POST /organizations/{orgId}/assistant/threads` | Implemented, read-only financial boundary | Create an empty private thread. |
| `GET /organizations/{orgId}/assistant/threads/{threadId}` | Implemented, read-only financial boundary | Read private thread metadata. |
| `DELETE /organizations/{orgId}/assistant/threads/{threadId}` | Implemented, read-only financial boundary | Hide one thread and schedule private content purge. |
| `GET /organizations/{orgId}/assistant/threads/{threadId}/turns` | Implemented, read-only financial boundary | List turns within a private thread. |
| `POST /organizations/{orgId}/assistant/threads/{threadId}/turns` | Implemented, read-only financial boundary | Queue a reviewed question without writing financial facts. |
| `GET /organizations/{orgId}/assistant/threads/{threadId}/turns/{turnId}` | Implemented, read-only financial boundary | Read current turn status and its authorized answer. |
| `POST /organizations/{orgId}/assistant/threads/{threadId}/turns/{turnId}/cancel` | Implemented, read-only financial boundary | Cancel eligible work without a later stale publication. |
| `GET /organizations/{orgId}/assistant/threads/{threadId}/turns/{turnId}/evidence` | Implemented, read-only financial boundary | Resolve or list reauthorized private evidence references. |
| `GET /organizations/{orgId}/assistant/attention` | Implemented, read-only financial boundary | Read deterministic authorized issues and evidence. |

Additional Stage 04 endpoints `/auth/csrf`, deprecated `/auth/me`, `/auth/verify-email/resend`, `/organizations/{orgId}/my-membership`, health/live and health/ready are recorded in v1.0.1. The deletion request remains deliberately deferred; no fake 2xx response. See ADR 0004 and tests/contracts/validate_contract.py.

Foundation contract tests now also check resend verification, recovery request/reset, PATCH settings, invitation deletion, role change, ownership transfer, and both health responses on PostgreSQL. The other defined error/filter variants are not exhaustively schema-tested; public reporting endpoints remain planned, not implemented.

Transaction details expose frozen valuation/history and classification amounts; transfers expose each distinct reporting leg plus nullable translation effect. See [ADR 0008](adr/0008-historical-fx-valuations.md).

Stage 05.6: [wire contract](architecture/10_API_Specification.yaml), [domain policy](53_Obligations_And_Settlements_Specification.md), and [HTTP response/schema tests](../backend/tests/test_obligation_http.py). The former planned standalone DELETE has been replaced by reasoned POST release; no report endpoint was enabled.


Stage 05.7: [real HTTP request/response tests](../backend/tests/test_reconciliation_http.py). All six reconciliation paths use the existing Django session cookie (`sessionid`, correcting the former illustrative name in the contract without changing any sessions). Verified members can read private, no-store results; Owner/Editor writes require session CSRF, a quoted operation-specific fingerprint and an idempotency key. Repeat the exact body and precondition on a retry. A changed request under an existing identity conflicts; stale preconditions require a fresh review. Date-only scope inputs mean unique local midnights; explicit timestamps carry an offset. Responses use exact instants and frozen local date labels, not the earlier illustrative date-only Period object. `status` and `state` describe the saved native result, not current report completeness.

Register and evidence pages use timestamp/UUID and position keysets respectively (default 20, maximum 50). Each page rechecks membership and verified identity in a read-only repeatable-read snapshot (nested transactions use the tenant shared lock instead). A signed continuation binds actor, tenant, account/check as applicable, filters, page size, snapshot fingerprint where present, and organization data, authorization and timezone revisions. A new normalized import batch also invalidates register cursors. Import-bearing accounts always need a detailed recheck in the list because file availability can change without a financial write. A period that splits a date-only source day is explicitly flagged `DATE_ONLY_BOUNDARY`, independent of the date labels in the organization timezone. A changed revision returns 412 `stale_cursor`: restart from page one, even for unrelated tenant writes. A restart never changes past checks. A foreign, malformed or differently filtered token is rejected. Coverage continuation is separately bound to the assessed source context. Run `python tests/contracts/matrix.py` to check this inventory against OpenAPI without overwriting reviewed notes.

Stage 07 adds isolated integration and automation endpoints. No route implies
a live provider, permission to request banking credentials, or evidence of
production availability. A dedicated password reauthentication endpoint creates
a short-lived grant only in the current Finora Owner session. The provider
webhook does not use session authentication; a verified webhook is a fetch hint,
not a posting instruction. Exact path and method counts are validated against
the live Django resolver tree by the inventory test.

Stage 09 synthetic billing routes: `GET /billing/plans` lists illustrative versioned prices; `GET /organizations/{orgId}/billing` returns a membership-scoped snapshot with owner-only invoice records; `POST /organizations/{orgId}/billing/changes` accepts an owner-only expected-revision plan/cancel request. The local-only webhook queues signed evidence; preview, confirm and status endpoints create and read only pending local intents. No real checkout or paid activation is exposed. [Stage 09 engineering acceptance](78_Stage_09_Test_Report.md) covers synthetic billing only. It does not authorize live providers or remove the account deletion deferral.
