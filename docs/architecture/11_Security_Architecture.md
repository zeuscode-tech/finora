# 11 — Security architecture and threat model
Design controls, not a compliance certification. Production use requires jurisdiction-specific legal/security review.

## Identity and authorization
Django server sessions in opaque `Secure; HttpOnly; SameSite=Lax` cookie; CSRF token + Origin/Referer validation on unsafe methods. Session ID rotated at login, reset, privilege changes; idle 12h, absolute 7d proposed, revoke all on password reset or account compromise. Password Argon2id with managed pepper if feasible; email verification required before company creation; one-use hashed verification and reset tokens with 30-minute expiry; no account-enumerating response. Optional TOTP 2FA with encrypted recovery codes and rate-limited verification; stronger owner requirement before paid pilot considered. No refresh token because session architecture chosen. Rate limit by IP + account + tenant with Redis; fail closed on sensitive login/invite/export actions when rate limiter unavailable. Internal service-to-service worker credentials do not grant user rights; workers recheck membership and revision.

Owner/editor/viewer policy centralized in service authorization; all queryset filters include organization_id. FK composite organization checks protect writes; object ID alone never authorizes access. No implicit organization in session for API writes. Current company in frontend is convenience only. Viewer export allowed with auditable event per Stage 01; optional owner revocation of export right is deferred (would add role). Membership revocation invalidates caches and active organization sessions immediately via DB policy check. Last active owner cannot be removed or downgraded. See 12.

## Data handling
TLS end-to-end; managed database encryption at rest plus application envelope encryption for connector tokens and potentially high-sensitivity raw financial files. Keys in dedicated secret/KMS system with versioned rotation; never in repo, logs, Redis payload or user-visible errors. Private object storage with DB authorization. Report exports use an authenticated same-origin download; do not issue bearer storage URLs for these files. Parser consumes streamed bounded file, runs with no outbound network and restricted CPU/memory; XLSX formulas, macros, external links and embedded files rejected. Exports are private, short-lived and annotated with query/data_revision; formula injection neutralized in CSV fields. No client-side persistent storage of financial statements. Redis TTL, no raw transaction data in task payload/cache; cache keys include organization + actor/role + revision; invalidate on classification, membership and FX changes. Logs contain request ID, codes, timing and hash references only; scrub email and bank details.

Audit events include actor, action, subject, request ID, before/after digests and chained digest, written in same DB transaction; regular external append-only checkpoints/alerting. Tamper evidence is not absolute protection from DB superuser; least-privilege access and offsite copies needed. Secrets/tokens revoked on disconnect and deletion; client only sees masked connector metadata. Backup encrypted, separate credentials, daily full + PITR WAL target RPO 1h/RTO 4h (hypotheses); monthly isolated restoration drill, every release before pilot. Deletion: block access immediately, revoke tokens, scheduled purge and backup expiry according to reviewed retention policy. Incident response: alert, contain, preserve forensic logs, rotate credentials, assess scope and required notification with counsel, restore, retrospective. Never assert GDPR/SOC 2 completion.

## Threat model
| Threat | Entry | Controls and validation |
|---|---|---|
| Cross-tenant leak/BOLA | forged orgId/object UUID or export job | DB composite FK, scoped queryset, service permission, cross-org API/worker tests |
| Account takeover | credential stuffing, reset token | Argon2id, throttles, optional TOTP, one-use tokens, session revoke, login alert |
| Malicious import | XLSX zip bomb, formula, links, CSV injection | byte/row/ratio caps, streaming parse, reject formulas/macros/links, sandbox worker, export escaping |
| Financial tampering | classification edits or rollback | optimistic revision, immutable source, maker audit, provenance, reconciliations and alerts |
| Duplicate/racing imports | repeated upload and concurrent confirm | permanent source uniqueness + account lock + idempotency key + retry tests |
| Sensitive log exposure | web, worker, exception | structured allowlist, no raw payload/token, redaction tests and restricted log access |
| Unauthorized export | stale download link, revoked viewer | current requester/membership check at download, immediate logical expiry, private encrypted storage and audit |
| Token theft (1.1) | DB, worker, webhook | envelope encryption/KMS, limited scopes, webhook HMAC/time window, rotate/revoke, no token in Redis |
| Task impersonation | Celery message with guessed org ID | trusted queue ACL, signed or DB-recorded task ID, worker DB actor revalidation, narrow payload |
| Cache crossover | shared cache key | tenant + actor + role + revision key, strict TTL, negative authorization tests |
| CSRF/XSS | cross-site form, untrusted statement text | CSRF and Origin checks, output encoding, CSP, sanitized downloads, no arbitrary HTML |

## Security release gates
Independent cross-org tests for every object and async export; restore drill; secret scan and dependency audit; security review of parser and all financial mutations; incident runbook; deletion dry-run; authenticated and time-bounded report export verification. Threat model reviewed when integrations go live.


### Implemented Stage 05.5 amendment
Only scoped normalized evidence is exposed. Raw rows and originals have authenticated encryption and separate bounded lifetimes. Parse in a no-network Linux subprocess, authorize at upload and worker commit, require owner password for rollback. See [ADR 0009](../adr/0009-statement-imports.md) and [operation/retention limits](../49_Statement_Import_And_Deduplication_Specification.md).

### Stage 05.7 reconciliation policy

Reconciliation creates normalized evidence, not raw financial storage. Secure the exact same tenant/account/currency at the write and query boundaries; use stable normalized references instead of statement bytes. A review must revalidate current membership and evidence under the organization lock. Financial evidence, operator assertions and audit are append-only and transactionally consistent; the digest helps detect inconsistency but is not legal certification or hardware-backed attestation. Evidence pages are bounded and their continuation context is signed.

An authorized reconciliation writer builds the normalized posting/lifecycle population once in a PostgreSQL transaction-local temporary relation, under the established organization lock. Stale/rejected commands leave no permanent pins; the successful insert consumes the same materialized facts and immediately drops the relation. PostgreSQL also drops it on commit and rolls it back on failure. The database role needs TEMP on its own database; this is not a reason to grant elevated roles. No customer document bytes belong in that relation or in CI logs. The public CI retains synthetic PNGs and narrowly scoped manifests, not service dumps or browser traces; the test database preflights SQL/error logging policy before it loads fixtures.

## Stage 06: report delivery is not an object-store URL

Scope every current/saved read, cursor, reviewed capture, job, publication and download to verified active membership. A viewer can request an export but cannot authorize another actor's job. A signed **report review or pagination token** binds specific coordinates; it is not a login, download link or grant. Private encrypted objects are never linked from the browser; the requester retrieves bytes through the same-origin authenticated API. Blocking access on revoke or expiry cannot recall a previously delivered file.

Publish only sanitized status/IDs/checksums and approved synthetic screenshots. Do not include a report archive, statement, cookie, signed token or HTML trace in CI evidence. The exact retention clock, logical-versus-physical purge, tamper checks and residual limits belong in the [secure export specification](../63_Report_Snapshot_And_Secure_Export_Specification.md); production TLS/KMS, retention and restore review remain separate gates.

## Banking test boundary

Default-disabled banking and production refusal are separate from organization
authorization. Browser grants are recent, CSRF-protected and session/actor/org
bound. Bank tokens, external IDs and cursors live only in authenticated
encrypted envelopes with purpose-separated keying; Redis routes safe internal
IDs. External provider webhook authentication is not user session auth and
does not accept a caller-specified organization. See [consent and security
policy](../67_Bank_Integration_And_Consent_Specification.md).

### Stage 08 conversation and provider boundaries

Private threads are actor-owned even against another verified Owner. Re-authorize on every state/citation read and worker publication; revocation then regrant cannot resurrect an old conversation. No bearer source URLs or sharing by guessed identifiers. Effective access requires all of session, verified membership, actor, continuity, current source, expiry and server policy. The provider sees no real customer-derived content; synthetic aliases are distinct from source/turn identifiers. [Threat and data-use review](../74_AI_Provider_Privacy_And_Evaluation_Specification.md), [operator controls](../75_Stage_08_Assistant_Operations_Runbook.md).
