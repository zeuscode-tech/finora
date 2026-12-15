# 08 — Relational schema (PostgreSQL 17 design)
All tables below use UUID primary key `id` except Currency (`code CHAR(3) PK`) and static Plan (`code TEXT, version INT` composite PK). `created_at TIMESTAMPTZ NOT NULL`, `updated_at TIMESTAMPTZ` on mutable rows; `organization_id UUID NOT NULL FK` on every tenant row unless stated. UUIDv7 preferred if supported by application library, otherwise UUIDv4. PostgreSQL `NUMERIC(24,8)` money and `NUMERIC(30,14)` rates; Python Decimal; UTC timestamps. FK pairs `(organization_id, referenced_id)` require matching composite unique `(organization_id,id)` on referenced tenant tables to enforce same-tenant at DB level. No cascade across financial history. Partial unique indexes ignore soft-deleted records only where explicitly noted.

## Entity dictionary
Notation `PK`, `FK`, `U` unique, `C` check, `I` index. Required fields are NOT NULL unless `?`; scope `T` tenant, `G` global. For every status column, check allowed enum values and reject unknown. For every date range, check end > start. Fields shared above are not repeated. AuditLog and source records are append-only until retention expiry.

| Entity / scope and purpose | Fields (beyond shared) | Constraints, relationships, indexes |
|---|---|---|
| User G, login identity | email CITEXT, password_hash TEXT, verified_at TIMESTAMPTZ?, is_active BOOLEAN, locale TEXT, timezone TEXT | U(email); I(is_active); password not stored plaintext |
| Organization G, tenant root | name TEXT, base_currency CHAR(3) FK Currency, timezone TEXT, reporting_start DATE, status TEXT, data_revision BIGINT DEFAULT 0, deletion_requested_at TIMESTAMPTZ? | C(valid IANA timezone via service); I(status); base currency locks after first posted transaction |
| OrganizationMembership T, access | user_id UUID FK User, role TEXT, state TEXT, joined_at TIMESTAMPTZ, revoked_at TIMESTAMPTZ? | U(organization_id,user_id), C(role in owner/editor/viewer), I(user_id,state); last active owner invariant in serialized service |
| Invitation T, invite token | email CITEXT, role TEXT, token_hash BYTEA, expires_at TIMESTAMPTZ, accepted_at TIMESTAMPTZ?, revoked_at TIMESTAMPTZ?, invited_by UUID FK User | U(token_hash), partial U(org,email) WHERE accepted/revoked NULL; I(expires_at); never store raw token |
| FinancialAccount T, account | name TEXT, type TEXT, currency CHAR(3) FK, external_ref_hash BYTEA?, state TEXT, source_kind TEXT, opened_at DATE | U(org,id), partial U(org,external_ref_hash) where nonnull; I(org,state,currency); immutable currency after posting |
| OpeningBalance T, starting stock | account_id UUID FK, effective_on DATE, amount NUMERIC(24,8), currency CHAR(3), recorded_by UUID FK User | U(account_id); C(currency=account currency) via service/trigger; I(org,effective_on); edit through adjustment, not overwrite |
| AccountBalanceSnapshot T, external statement evidence | account_id UUID FK, as_of TIMESTAMPTZ, amount NUMERIC(24,8), source_record_id UUID?, source_kind TEXT | U(org,account_id,as_of,source_kind); I(org,account_id,as_of DESC); not a transaction |
| Transaction T, normalized cash event | account_id UUID FK, effective_at TIMESTAMPTZ, amount NUMERIC(24,8), currency CHAR(3), status TEXT, description TEXT, counterparty TEXT?, source_id UUID FK TransactionSource, current_revision INT, voided_at TIMESTAMPTZ? | C(amount<>0,current_revision>=0), U(org,id), I(org,account_id,effective_at,id), I(org,status,effective_at); account currency match DB trigger; void requires reversal/audit |
| TransactionSource T, provenance/dedup identity | source_type TEXT, account_id UUID FK, connection_id UUID?, import_record_id UUID?, external_id TEXT?, fingerprint BYTEA, raw_reference TEXT?, first_seen_at TIMESTAMPTZ | U(org,id), U(org,source_type,connection_id,external_id) WHERE external_id nonnull; U(org,account_id,fingerprint) for canonical event identity; collisions are quarantined for review; XOR import_record/connection/manual origin check; I(org,fingerprint) |
| TransactionClassification T, signed allocation and version | transaction_id UUID FK, revision INT, component_no SMALLINT, amount NUMERIC(24,8), kind TEXT, category_id UUID?, loan_id UUID?, author_id UUID FK User, reason TEXT? | U(org,transaction_id,revision,component_no); C(amount<>0,revision>=1); I(org,kind), I(org,transaction_id,revision); deferred trigger verifies sum allocation = transaction amount, consistent signs and category/loan references |
| TransactionCategory T, owned category | name TEXT, kind TEXT, parent_id UUID?, archived_at TIMESTAMPTZ? | partial U(org,kind,lower(name)) where active; C(valid kind); parent same org, cycle prevented in service; I(org,kind) |
| Transfer T, matched pair | from_transaction_id UUID FK, to_transaction_id UUID FK, actual_rate NUMERIC(30,14)?, state TEXT, matched_by UUID FK User | U(org,from_transaction_id), U(org,to_transaction_id); C(distinct legs, signs opposite, rate>0 if given); I(org,state); both accounts same org and different IDs via trigger |
| Refund T, source linkage | original_transaction_id UUID FK, refund_transaction_id UUID FK, amount_original_currency NUMERIC(24,8), kind TEXT | U(org,refund_transaction_id); C(amount>0, kind customer/supplier); I(org,original_transaction_id); cumulative refund <= eligible original allocation validated locked service |
| Loan T, tracked principal | name TEXT, direction TEXT, currency CHAR(3), counterparty TEXT?, opening_principal NUMERIC(24,8), status TEXT | C(opening_principal>=0); I(org,status); principal events via classifications referencing loan; no autonomous balances |
| Obligation T, unpaid commitment | direction TEXT, counterparty TEXT, currency CHAR(3), total_amount NUMERIC(24,8), due_on DATE?, issued_on DATE?, status TEXT, description TEXT? | C(total_amount>0,direction receivable/payable), I(org,direction,status,due_on); no automatic result posting |
| ObligationSettlement T, allocated payment | obligation_id UUID FK, transaction_id UUID FK, classification_component_no SMALLINT, classification_revision INT, amount_obligation_currency NUMERIC(24,8), actual_rate NUMERIC(30,14)? | U(org,obligation_id,transaction_id,component_no,revision); C(amount>0,rate>0 if given); I(org,transaction_id); locked service enforces ≤ outstanding and compatible allocation |
| ImportBatch T, import workflow | account_id UUID FK, file_key TEXT, sha256 BYTEA, filename TEXT, bytes BIGINT, status TEXT, mapping_id UUID?, confirmed_by UUID?, expected_rows INT?, successful_rows INT DEFAULT 0, error_rows INT DEFAULT 0, expires_at TIMESTAMPTZ | C(bytes>0, counts>=0), I(org,account_id,status), I(org,sha256); one active same hash/account via advisory lock, repeated completed file returns prior result |
| ImportRecord T, immutable parsed source row | batch_id UUID FK, row_no INT, raw_json JSONB, row_hash BYTEA, parse_state TEXT, error_code TEXT?, transaction_id UUID? FK | U(org,batch_id,row_no); I(org,batch_id,parse_state), I(org,row_hash); raw values retained encrypted storage policy; errors do not create transactions |
| ImportMapping T, template | name TEXT, format TEXT, column_map JSONB, locale TEXT, date_format TEXT, decimal_separator TEXT, sign_convention TEXT, version INT, archived_at TIMESTAMPTZ? | U(org,name,version); C(valid allowlisted keys/format), I(org,name); immutable version after use |
| Reconciliation T, period check | account_id UUID FK, period_start TIMESTAMPTZ, period_end TIMESTAMPTZ, opening_amount NUMERIC(24,8), expected_closing NUMERIC(24,8), observed_closing NUMERIC(24,8), variance NUMERIC(24,8), state TEXT, snapshot_id UUID?, data_revision BIGINT, performed_by UUID? | U(org,account_id,period_start,period_end,data_revision); C(end>start,variance=observed−expected); I(org,account_id,period_end DESC) |
| Currency G, supported currency metadata | code CHAR(3), minor_units SMALLINT, name TEXT, enabled BOOLEAN | C(0<=minor_units<=4); source ISO 4217 snapshot/version; changed exponent requires reviewed migration |
| ExchangeRate G, provider reference | from_code CHAR(3), to_code CHAR(3), effective_on DATE, published_at TIMESTAMPTZ?, provider TEXT, rate NUMERIC(30,14), source_revision TEXT | U(provider,from,to,effective_on,source_revision); C(rate>0); I(from,to,effective_on DESC); never overwrite published value |
| ExchangeRateSnapshot T, frozen posting valuation | transaction/source, signed original, from/to and both exponents, effective instant + business zone/date, classification_revision, valuation revision, evidence kind and nullable rate/reference/transfer, rounded signed base_amount, actor/reason, policy, event, supersedes | U(transaction,valuation revision), U(org,event); same-tenant/source/evidence guards; known positive rate or explicit null missing; append-only. [ADR 0008](../adr/0008-historical-fx-valuations.md) |
| AuditLog T, tamper-evident history | actor_id UUID?, actor_type TEXT, action TEXT, subject_type TEXT, subject_id UUID, before_hash BYTEA?, after_hash BYTEA?, metadata JSONB, occurred_at TIMESTAMPTZ, request_id UUID, prev_hash BYTEA?, event_hash BYTEA | U(org,event_hash), I(org,occurred_at,id), I(org,subject_type,subject_id); append-only, redact PII; hash chain plus external checkpoint |
| IntegrationConnection T (1.1 reserved) | provider TEXT, external_account_hash BYTEA?, credential_ciphertext BYTEA?, key_version TEXT?, consent_expires_at TIMESTAMPTZ?, state TEXT, cursor_ciphertext BYTEA?, last_success_at TIMESTAMPTZ?, revoked_at TIMESTAMPTZ? | partial U(org,provider,external_account_hash) where active; I(org,state); no production adapter in 1.0 |
| SyncJob T (1.1 reserved) | connection_id UUID FK, status TEXT, started_at TIMESTAMPTZ?, ended_at TIMESTAMPTZ?, cursor_before_hash BYTEA?, cursor_after_hash BYTEA?, missing_from TIMESTAMPTZ?, missing_to TIMESTAMPTZ?, error_code TEXT? | I(org,connection_id,started_at DESC); cursor commit only with ingested data |
| Plan G, product entitlements | code TEXT, version INT, limits JSONB, active BOOLEAN | PK(code,version); immutable version, JSON schema validated |
| Subscription T, access snapshot | plan_code TEXT, plan_version INT, status TEXT, trial_ends_at TIMESTAMPTZ?, period_end TIMESTAMPTZ?, external_billing_ref TEXT? | FK(plan_code,version), U(org) for current subscription, I(status,period_end); no payment data retained |
| Notification T, user-visible event | recipient_id UUID FK User, kind TEXT, subject_id UUID?, payload JSONB, read_at TIMESTAMPTZ?, delivery_state TEXT, dedup_key TEXT | U(org,recipient_id,dedup_key), I(recipient_id,read_at); no sensitive figures in email body |

**Roles and Permission:** three fixed role identifiers in Membership with policy table in code; no Role/Permission relational tables in MVP. Prevents editable grants and avoids redundant state. **ImportRecord/TransactionSource:** separate because one source row may fail or produce zero/one normalized cash event, while manual/connector events need common provenance. **BalanceSnapshot:** evidence supplied by statement, never substitute computed balance.

## Lifecycle / deletion
Global Currency/Plan/ExchangeRate retained as versioned reference data; User deactivated, credentials/sessions erased upon verified deletion unless retained for legitimate obligation, audit pseudonymized. Organization and all T rows enter `deletion_pending`; immediate access and tokens revoked; exports/files blocked; purge live records and encrypted objects after configured retention window, backups age out on documented schedule; exact schedule set after legal review. Financial events, classifications, snapshots, source records, reconciliation and audit are append-only during permitted retention; correction is compensating version/event, not overwrite. Import upload quarantined max 24h before confirmation, then original file retained provisionally 30 days; parsed raw records provisionally 90 days, subject to selected jurisdiction and customer contract. Failed uploads purge within 24h. Export expires after 24h. These values are policy proposals, not legal determinations. No `ON DELETE CASCADE` on financial history; purge is audited coordinated job.

## ER relationships
```mermaid
 erDiagram
  User ||--o{ OrganizationMembership : joins
  Organization ||--o{ OrganizationMembership : grants
  Organization ||--o{ FinancialAccount : owns
  FinancialAccount ||--o| OpeningBalance : opens
  FinancialAccount ||--o{ AccountBalanceSnapshot : evidenced
  FinancialAccount ||--o{ Transaction : holds
  ImportBatch ||--o{ ImportRecord : contains
  ImportRecord o|--o| TransactionSource : supports
  TransactionSource ||--o| Transaction : identifies
  Transaction ||--o{ TransactionClassification : versions
  TransactionCategory o|--o{ TransactionClassification : categorizes
  Transfer ||--|| Transaction : sends
  Transfer ||--|| Transaction : receives
  Refund ||--|| Transaction : refund_event
  Loan o|--o{ TransactionClassification : principal
  Obligation ||--o{ ObligationSettlement : settles
  Transaction ||--o{ ObligationSettlement : pays
  Transaction ||--o{ ExchangeRateSnapshot : valued
  FinancialAccount ||--o{ Reconciliation : checks
  Organization ||--o{ AuditLog : records
  Organization ||--o{ Invitation : invites
  Organization ||--o{ IntegrationConnection : links
  IntegrationConnection ||--o{ SyncJob : runs
  Plan ||--o{ Subscription : entitles
  Organization ||--o| Subscription : subscribes
  User ||--o{ Notification : receives
  Currency ||--o{ ExchangeRate : quotes
```
Mermaid labels for two Transfer→Transaction edges are semantic; physical constraints use distinct from/to foreign keys. Every tenant relationship additionally carries matching organization_id and is checked in the database. Cross-row invariants use serializable transactions/row locks plus deferrable triggers where indicated; PostgreSQL CHECK alone cannot validate them.

## Stage 05.3 reconciliation
[ADR 0007](../adr/0007-financial-relationships.md) refines the design's transfer/refund unique keys to **active** relationships and pins refunds to a specific immutable original allocation. Signed cash facts stay authoritative. Loan gains an explicit local opening date/timezone. All new registers have durable actor-scoped creation identities, reasoned or versioned history and protected deletion; current classification components may explicitly reference loans. See [implemented constraints](../../backend/apps/finance/migrations/0005_relationship_integrity.py) and [specification](../41_Financial_Relationships_Specification.md).


### Implemented Stage 05.5 amendment
The deployed batch/mapping/preview/record/outcome/raw/job tables and cross-account deferred source checks supersede illustrative import schema sketches. Transactions remain in the existing authoritative ledger. See [ADR 0009](../adr/0009-statement-imports.md) and [operation/retention limits](../49_Statement_Import_And_Deduplication_Specification.md).

### Stage 05.6 qualification

The implemented commitment projection has **no editable paid/outstanding/status column**; cancellation is explicit, other statuses derive from immutable facts. ObligationSettlement pins both currency magnitudes, original source/account/payment, immutable component and frozen valuation. ObligationEvent holds append-only revisions and releases. The PostgreSQL migration adds scoped lineage anchors and two commit-time caps, not another ledger. [Details and limits](../53_Obligations_And_Settlements_Specification.md); [ADR 0010](../adr/0010-obligations-settlements.md).

### Stage 05.7 qualification

See [ADR 0011](../adr/0011-native-reconciliation.md) and [the reconciliation contract](../57_Reconciliation_And_Coverage_Specification.md) for the implementation of the former illustrative `Reconciliation` row. One organization/account/time range has a version chain of immutable decisions. Gross amounts are exact, have the observed value and signed difference only when independently available, and have wider bounds than a posting. The immutable evidence manifest pins the actual posting, source, classification and frozen FX witness in order. Same-time corrected observations are versioned, not changed in place.

## Stage 06 reporting copies

Reporting adds no cash, FX, classification, or obligation ledger tables.
Authoritative records continue to be owned by the original applications.

| Table | Role and constraints |
|---|---|
| `ReportSnapshot` | Immutable organization/actor/role membership, report type, canonical query digest, projection fingerprint, ordered evidence digest, revision, creation and 24-hour expiry. The encrypted projection may only be cleared after expiry. |
| `ReportEvidence` | One position per emitted source anchor; tenant and protected source keys, encrypted payload, bounded selector/position indexes for exact pagination. Evidence is sealed as a set by the snapshot transaction. |
| `ReportExportJob` | Permanent actor-scoped request identity and payload digest, snapshot/type, format, review acknowledgement, bounded attempts and lease fence, expected object checksum/size. A job is never an entitlement. |
| `ReportArtifact` | Bounded reservation for one attempt and lease, private generated locator, application-level encrypted object lifecycle. Only verified eligible bytes get promoted to ready. |

Composite foreign keys and PostgreSQL guards reject tenant/source identity
mismatch, changes to frozen anchors, misbound jobs and unfenced publication.
Temporary report data has no inverse ownership link back to ledger history:
expiry cannot delete finance records. Metadata/audit retention is distinct from
ciphertext deletion, including backup copies. The migration allows empty
reporting rollback and refuses to destroy populated report history.
See [Stage 06 lifecycle](../63_Report_Snapshot_And_Secure_Export_Specification.md).

## Read-only banking extension (Stage 07)

The integration app adds connection, credential, consent attempt, external
account and mapping history, job/round/page, webhook receipt, normalized
provider identity/event, immutable review outcome, deterministic rule/version,
suggestion/outcome and schedule families. Connections and stable identities
are distinct from job attempts. New composite constraints scope references
to the same organization; provider-backed signed sources anchor the reviewed
provider event, native amount, account and currency, not a borrowed import row.
A populated integration cannot be silently reversed into a schema that would
discard those anchors. See [the banking specification](../67_Bank_Integration_And_Consent_Specification.md).

### Stage 08 private assistant records

The assistant adds its own actor/organization-anchored threads, turns, jobs, durable command receipts, membership grant generation and reserved daily external allowance. See [the implementation](../71_Stage_08_Implementation_Report.md) and [ADR 0014](../adr/0014-evidence-grounded-assistant.md). Financial postings, report snapshots, exports and bank credentials remain in their original services, not an assistant index. The release migration must compare populated rows and guards before/after; online content expiry is distinct from backup erasure.
