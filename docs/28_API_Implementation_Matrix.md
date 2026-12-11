# 28 — API implementation matrix

Generated from Stage 02 10_API_Specification.yaml. Status **implemented, not fully contract-conformant** where noted. Local Django smoke tests cover a subset only. Financial routes are planned for Stage 05, no fabricated responses.

| Method / path | Status | Contract note |
|---|---|---|
| `POST /auth/register` | Implemented, partially tested | Schema compatibility unverified. |
| `POST /auth/verify-email` | Implemented, partially tested | Response 200; spec expects 201. |
| `POST /auth/login` | Implemented, partially tested | Response 200; spec expects 201; implementation omits timezone. |
| `POST /auth/logout` | Implemented, partially tested | Response 200; spec expects 201. |
| `POST /auth/password/request` | Implemented, partially tested | Response 200; spec expects 201. |
| `POST /auth/password/reset` | Implemented, partially tested | Request password vs spec new_password; response 200 vs 201. |
| `GET /me` | Deferred / unimplemented | — |
| `PATCH /me` | Deferred / unimplemented | — |
| `GET /organizations` | Implemented, partially tested | Bare list vs Page schema. |
| `POST /organizations` | Implemented, partially tested | Schema compatibility unverified. |
| `GET /organizations/{orgId}` | Implemented, partially tested | Schema compatibility unverified. |
| `PATCH /organizations/{orgId}` | Implemented, partially tested | Schema compatibility unverified. |
| `POST /organizations/{orgId}/deletion-request` | Deferred / unimplemented | — |
| `GET /organizations/{orgId}/memberships` | Implemented, partially tested | Includes email; spec Membership has user_id, no email. |
| `PATCH /organizations/{orgId}/memberships/{id}` | Implemented, partially tested | Schema compatibility unverified. |
| `POST /organizations/{orgId}/ownership-transfer` | Implemented, partially tested | Reauthentication password/member_id vs spec confirmation/target_membership_id; Stage 02 requires reauth. |
| `GET /organizations/{orgId}/invitations` | Implemented, partially tested | Schema compatibility unverified. |
| `POST /organizations/{orgId}/invitations` | Implemented, partially tested | Schema compatibility unverified. |
| `DELETE /organizations/{orgId}/invitations/{id}` | Implemented, partially tested | Schema compatibility unverified. |
| `POST /invitations/accept` | Implemented, partially tested | Schema compatibility unverified. |
| `GET /organizations/{orgId}/accounts` | Planned Stage 05 | — |
| `POST /organizations/{orgId}/accounts` | Planned Stage 05 | — |
| `GET /organizations/{orgId}/accounts/{id}` | Planned Stage 05 | — |
| `PATCH /organizations/{orgId}/accounts/{id}` | Planned Stage 05 | — |
| `GET /organizations/{orgId}/accounts/{id}/balance-snapshots` | Planned Stage 05 | — |
| `POST /organizations/{orgId}/accounts/{id}/balance-snapshots` | Planned Stage 05 | — |
| `GET /organizations/{orgId}/transactions` | Planned Stage 05 | — |
| `POST /organizations/{orgId}/transactions` | Planned Stage 05 | — |
| `GET /organizations/{orgId}/transactions/{id}` | Planned Stage 05 | — |
| `POST /organizations/{orgId}/transactions/{id}/classifications` | Planned Stage 05 | — |
| `POST /organizations/{orgId}/transactions/{id}/void` | Planned Stage 05 | — |
| `GET /organizations/{orgId}/categories` | Planned Stage 05 | — |
| `POST /organizations/{orgId}/categories` | Planned Stage 05 | — |
| `PATCH /organizations/{orgId}/categories/{id}` | Planned Stage 05 | — |
| `GET /organizations/{orgId}/transfers` | Planned Stage 05 | — |
| `POST /organizations/{orgId}/transfers` | Planned Stage 05 | — |
| `DELETE /organizations/{orgId}/transfers/{id}` | Planned Stage 05 | — |
| `GET /organizations/{orgId}/refunds` | Planned Stage 05 | — |
| `POST /organizations/{orgId}/refunds` | Planned Stage 05 | — |
| `DELETE /organizations/{orgId}/refunds/{id}` | Planned Stage 05 | — |
| `GET /organizations/{orgId}/loans` | Planned Stage 05 | — |
| `POST /organizations/{orgId}/loans` | Planned Stage 05 | — |
| `GET /organizations/{orgId}/loans/{id}` | Planned Stage 05 | — |
| `PATCH /organizations/{orgId}/loans/{id}` | Planned Stage 05 | — |
| `GET /organizations/{orgId}/obligations` | Planned Stage 05 | — |
| `POST /organizations/{orgId}/obligations` | Planned Stage 05 | — |
| `GET /organizations/{orgId}/obligations/{id}` | Planned Stage 05 | — |
| `PATCH /organizations/{orgId}/obligations/{id}` | Planned Stage 05 | — |
| `POST /organizations/{orgId}/obligations/{id}/settlements` | Planned Stage 05 | — |
| `DELETE /organizations/{orgId}/settlements/{id}` | Deferred / unimplemented | — |
| `GET /organizations/{orgId}/import-mappings` | Deferred / unimplemented | — |
| `POST /organizations/{orgId}/import-mappings` | Deferred / unimplemented | — |
| `GET /organizations/{orgId}/imports` | Planned Stage 05 | — |
| `POST /organizations/{orgId}/imports` | Planned Stage 05 | — |
| `GET /organizations/{orgId}/imports/{id}` | Planned Stage 05 | — |
| `POST /organizations/{orgId}/imports/{id}/preview` | Planned Stage 05 | — |
| `GET /organizations/{orgId}/imports/{id}/preview` | Planned Stage 05 | — |
| `POST /organizations/{orgId}/imports/{id}/confirm` | Planned Stage 05 | — |
| `POST /organizations/{orgId}/imports/{id}/rollback` | Planned Stage 05 | — |
| `GET /organizations/{orgId}/reconciliations` | Planned Stage 05 | — |
| `POST /organizations/{orgId}/reconciliations` | Planned Stage 05 | — |
| `GET /organizations/{orgId}/dashboard` | Planned Stage 05 | — |
| `GET /organizations/{orgId}/reports/cash-flow` | Planned Stage 05 | — |
| `GET /organizations/{orgId}/reports/operating-result` | Planned Stage 05 | — |
| `GET /organizations/{orgId}/reports/obligations` | Planned Stage 05 | — |
| `POST /organizations/{orgId}/reports/exports` | Planned Stage 05 | — |
| `GET /organizations/{orgId}/reports/exports/{id}` | Planned Stage 05 | — |
| `GET /organizations/{orgId}/exchange-rates` | Planned Stage 05 | — |
| `POST /organizations/{orgId}/exchange-rates/overrides` | Planned Stage 05 | — |
| `GET /organizations/{orgId}/audit-events` | Implemented, partially tested | Schema compatibility unverified. |
| `GET /organizations/{orgId}/settings` | Implemented, partially tested | Schema compatibility unverified. |
| `PATCH /organizations/{orgId}/settings` | Implemented, partially tested | Schema compatibility unverified. |

Additional Stage 04 endpoints `/auth/csrf`, `/auth/me`, `/auth/verify-email/resend`, `/organizations/{orgId}/my-membership`, health/live and health/ready are implementation extensions pending reviewed OpenAPI changes. Avoid generating an incompatible typed client until the contract is reconciled.
