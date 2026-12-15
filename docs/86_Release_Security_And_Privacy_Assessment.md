# Stage 10 security and privacy assessment

Source reviewed: accepted Stage 09 main 10723b4fef2e340c640eecd5de878ceb8fe8d9e7. This review is not independent penetration testing, certification, legal advice, or approval to process customer data.

| Threat / trust boundary | Observed control and remaining proof |
| --- | --- |
| Browser and deployment proxy | Production enforces HTTPS/HSTS, host/CSRF configuration, HttpOnly secure session cookies and Lax SameSite. Production trusts forwarded scheme; must prove an isolated API listener and proxy overwriting forwarded headers. Baseline frontend has no established CSP; evaluate at actual serving boundary. |
| Identity and privileges | Django login establishes the session; DB-backed sessions support password-reset revocation. Settings and middleware impose 12h renewal and 7-day absolute age. Verification/reset tokens are hashed, one-time, and expire in 30 min. Auth throttle hashes identifiers and denies on cache failure. Test foundation, last-owner races and session invalidation; independent review and owner MFA enrollment/recovery are still commercial gates. |
| Tenant boundaries and historical data | Authorization combines membership, role, actor, grant epoch and object scope; possession of a UUID alone is not authorization. Preserve composite DB constraints. Re-run account/ledger/relationship/FX/reconciliation/role tests, plus async revocation/regrant races, against the integrated candidate. |
| Untrusted files and renderers | The statement parser and storage implement validation, quarantine and bounded handling; existing parser/import/export test suites are required. Verify parser network isolation, no executable formula/macro/remote link evaluation, CSV safety, and download responses in the staging bundle. |
| Async exports, assistant, banking and billing | Verify authorization again at scoped worker/publication boundaries, not merely submission; signed synthetic billing is not ledger input. Required evidence includes durable worker recovery and no stale access; scope/expiry must deny even before eventual cleanup. External modes remain disabled; no provider access inferred from synthetic runs. |
| Logging, audit and packages | New canary tests cover login failure response and hashed throttle keys only. Independently verify no transport/proxy/worker log or public artifact canary leakage and audit append-only/digest checks; DB administrators are outside the tamper-proof claim. Keep Gitleaks/dependency checks; final report requires actual scanner versions, database dates, findings and dispositions. Source review does not clear high-impact unknowns. |

## Data inventory and deletion boundaries

| Asset | Scope, storage/custody | Observed online lifecycle |
| --- | --- | --- |
| Identity, invitation, session and token data | Actor and tenant according to subject; PostgreSQL identity/session, hashed credentials/action secrets; outbound mail contains private action links. Identity operator and tenant owner privileges differ. | 30-minute token validity, revocable sessions. Expiry does not establish physical deletion or any universal mailbox/backup lifetime. |
| Statement originals and raw row evidence | Tenant private quarantine object; encrypted raw rows in DB; separate IDs/digests/status. Storage and data operators own configuration. | Upload original expiry 24 h; confirmation changes expiry to 30 days after confirmation; raw expiry 90 days from upload. Bounded dry-run/purge in ingestion.retention.sweep applies to original/raw evidence, not durable lineage. |
| Normalized evidence and financial facts | Tenant PostgreSQL facts, allocations, FX, observations, history and source lineage. | Correct/compensate without destructive overwrite; no uniform retention TTL verified. Stable author/source identifiers and required history must survive any approved lifecycle. |
| Report snapshots and export objects | Creator/member/grant and tenant scope; encrypted projection, private storage, and durable job/digest metadata. | Capture expires after 24 h; export expiry cannot exceed capture. Read denial is separate from physical cleanup and previously downloaded bytes. |
| Banking credential vault, consent, staged data and events | Tenant/provider and actor as applicable; private encrypted credential/staged envelopes and separate normalized event history. | Consent attempt starts with at most 10 min; cleanup credential deadlines and 24 h staged-page expiry fence local cleanup. Revocation does not delete reconciled historical facts. No real bank/provider retention claim. |
| Assistant content and reservations | Actor/tenant/grant scope; encrypted private prompt/answer/evidence and separate metering, reservations and job IDs. | Maximum 24 h, possibly earlier if a dependent source expires. Purge clears ciphertext and fences stale publication; preserves relevant tombstones and non-content metadata. No external model or retention reliance. |
| Billing and audit | Tenant and provider scopes, owner-only invoice history, constrained event and audit metadata. No real card data. | Expiry of intent or lease is not invoice erasure. No established uniform billing or audit retention; guard history and do not mischaracterize digest chains as a guarantee against DB administrators. |

Backups, old replicas, downloaded bytes and external services are separate from online logical denial and purging. Custody must preserve key versions without exposing them together with an unprotected backup. Rehearse restore with new sessions, pre-existing tombstones and expired/revoked object denial, on disposable fixtures only.

**Blocked policy decision:** the organization deletion-request operation remains deferred, and no new personal deletion endpoint or unsafe cascade is provided. Existing authenticated report/export is bounded and not an account data dump. Product owner must settle personal vs organizational authority and owner continuity; privacy/legal reviewer must approve retention, legal holds, deletion, backup expiry and pseudonymization; finance custodian must approve preserved facts; operations must approve key custody and auditable review. After written policy, test a bounded authenticated request, reauthentication, receipt and scoped dry-run, immediate revoke/fence on authorized transition, eligible removal, retry, restore tombstones, and no orphaned memberships. Until then destructive execution remains disabled. Do not extrapolate statutory rights from the current behavior.

## Added defensive tests

The Django HTTP test module tests missing CSRF before authentication, fail-closed login when its rate-limit store fails, a hashed cache key and safe public failure body, and no registered destructive organization-deletion route. It is not a live Redis outage, deployment-proxy test or substitute for PostgreSQL and multi-feature end-to-end acceptance.

Two focused negative HTTP tests additionally checked that fake login
credentials and private-report query values stay out of Django request
logs and that anonymous report requests cannot open storage. The local
privacy suites passed five tests in total. These tests do not validate
proxy, worker or valid-owner logging in a deployed system.
