# 13 — Provider-neutral integration architecture (future 1.1)
No production connector is included in MVP 1.0. Stage 01 provider research is in 03_Integration_Research.md. Production connection gate: exact country + bank/business account type + legal-entity eligibility + written price/contract + consent/security review. Sandbox success alone is insufficient.

## Contract
`ProviderAdapter` conceptual interface: `capabilities(market,account_type)`, `start_consent(org,actor,scopes,callback_nonce)`, `complete_consent(code,state)`, `list_accounts(connection)`, `fetch_changes(connection,cursor,window) -> {events,next_cursor,coverage}`, `verify_webhook(headers,raw_body)`, `revoke(connection)`. Provider events normalize to `source_type, provider, external_account_id, external_transaction_id, status, effective_at, original_amount/currency, account_amount/currency, description, related_event_ids, fee, raw_digest`. Adapter never assigns revenue/expense; it marks hints only. Currency precision and data licensing validated per provider. Historical FX adapter returns directed rate, effective/published date, provider/source revision; manual override requires reason.

## State machine
```mermaid
stateDiagram-v2
  [*] --> pending_consent
  pending_consent --> active: verified consent
  pending_consent --> expired: timeout
  active --> degraded: sync failure or gap
  degraded --> active: replay and reconcile
  active --> reconnect_required: expired consent
  degraded --> reconnect_required: revoked scope
  reconnect_required --> active: new consent
  active --> revoked: user disconnect
  reconnect_required --> revoked: user disconnect
  revoked --> [*]
```
Scopes are read-only, minimum required, disclosed before redirect. Encrypt tokens and cursor independently at rest, keep only masked account identifiers in UI. Consent expiry displayed; reconnect does not discard old source history. Revocation invokes provider endpoint if supported, destroys local credentials and disables jobs; historical financial records remain according to retention policy, with clear notice.

## Sync semantics
Each connection has provider-specific cursor and exclusive lease. Webhook authenticates HMAC/certificate, timestamp and event ID, queues sync; callback never trusts webhook data as a transaction. Scheduled polling/backfill is bounded. Fetch page -> normalize/validate -> DB transaction upsert source identities and cash events -> commit cursor **in same transaction**; crash replays safely. Idempotent unique external ID per provider/account with fingerprint fallback and collision review. Pending-to-posted updates link original IDs and avoid double counting. Reversal/refund creates linked event, never mutates prior source row. Retry transient 429/5xx with exponential backoff, jitter and provider Retry-After; permanent 401/403 -> reconnect_required, 4xx validation -> quarantined; dead-letter after bounded attempts with operator alert. Do not retry payment initiation (out of scope). Track last successful sync, last provider data time, source coverage ranges, missing intervals and next attempt; incomplete reports if gaps. Reconcile to provider balance only where comparable timestamp semantics are understood.

## Provider caveats
Plaid: country/institution/product availability and business account eligibility checked per launch; [docs](https://plaid.com/docs/api/institutions/). Stripe: merchant balance activity, not bank aggregation; distinguish gross charge, fee and payout; [docs](https://docs.stripe.com/api/balance_transactions). PayPal: transaction-search permissions for third-party merchants unverified; [docs](https://developer.paypal.com/api/transaction-search/v1). Tink/GoCardless future candidates by market, no assumed global business coverage. Stage 05.4 FX uses a bounded read-only [ECB direct daily reference adapter](../45_Historical_FX_And_Valuation_Specification.md) rather than an aggregator. Its only outbound inputs are an allowlisted public pair and exact date. This is not a bank connector or a trading feed. Missing evidence stays missing.


### Implemented Stage 05.5 amendment
The local reference is a private authenticated S3-compatible service and a PostgreSQL outbox delivered via Celery/Redis. Statement import is not a bank connection. No production credentials, commercial service or live account is required. See [ADR 0009](../adr/0009-statement-imports.md) and [operation/retention limits](../49_Statement_Import_And_Deduplication_Specification.md).

Stage 07 adds an isolated read-only banking boundary. The approved deployment
still has no production connector. Default mode is disabled; explicit synthetic
and Plaid Sandbox modes are reserved for separate test installations. See
[ADR 0013](../adr/0013-read-only-bank-events.md) for ownership and financial
review, and the [runbook](../70_Stage_07_Banking_Operations_Runbook.md) for
operation without exposing credentials.
