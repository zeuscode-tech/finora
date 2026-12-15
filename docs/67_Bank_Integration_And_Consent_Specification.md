# Stage 07 banking integration and consent

The [provider capability and official sources matrix](architecture/Stage_07_Provider_Capabilities.md)
is the authority for provider scope, permitted endpoints, amounts, linked
public-token binding, signature verification, bounded network behavior,
configuration and key rotation. The availability of an official Sandbox does
not prove terms, access, eligibility or support for a particular entity or
financial institution.

## Durable records and authorization

- IntegrationConnection owns the provider mode and item namespace, consent,
  generation and reviewed account scope. Credential and cursor envelopes are
  context-bound; safe identifiers alone are emitted to clients and task routing.
- ConsentAttempt owns the short-lived authorization and single-use exchange
  intent, bound to the authenticated initiating Owner and Finora session.
  Durable request keys prevent an exact browser retry from making a second item.
  Separate cleanup state handles the result that can no longer be committed
  under the current authorization. The exchange token is never recorded in
  an HTTP replay record.
- An ExternalAccount identifies a bank source independently of job and
  generation. The mapping to a Finora account is explicit, same-tenant,
  supported and native-currency compatible. It is never inferred from a label,
  digits or a current balance. The ledger opening is reviewed independently.
- SyncJob is a durable request; each attempted SyncRound records its generation
  and cursor base, with ordered SyncPage metadata. A valid lease and current
  authority are rechecked when processing the response. A coherent round seals
  normalized evidence and commits its next cursor together. A durable row is not
  an instruction to post money. The source review is separate.
- WebhookReceipt deduplicates a verified hint scoped to one recognized item,
  mode and generation. Do not infer tenant from caller JSON. Signature policy
  belongs to the provider adapter. A hint can queue a bounded fetch, never
  create a movement or alter authorization.
- ProviderIdentity, ProviderEvent and ReviewDecision own immutable source
  evidence and decisions; authorized normalized evidence stays readable
  after raw bytes expire or the integration is disconnected.

A recently reauthenticated Owner alone controls consent, mapping, schedules
and revocation. Owner policy can authorize an Editor to request an eligible
manual sync. Owner and Editor retain normal financial review authority;
Viewer cannot mutate any of these resources. Roles and generation are
checked again for durable actions and receipt replay. Failed remote revocation
cannot leave local access usable; only the bounded cleanup process can read
a minimal revocation envelope. No provider data is sent to an AI service.

The production settings module refuses banking. Real Plaid Sandbox is separate
from deterministic acceptance and has not been run in the absence of approved
runtime credential files. Deployment, pilot authorization, data rights and
market or professional accounting acceptance are out of scope.

Link update mode is not a new Item exchange. For a recoverable original
Plaid Sandbox Item, start with its existing server-side grant strictly for
read-only consent update. Accept completion only when provider session evidence
matches that attempt and an account read confirms the original Item. Preserve
identity and cursor only on that verified same-Item path. If the session
evidence has not materialized, retry the same request within the original
attempt bounds without exchanging or copying a token. A remotely removed or
locally erased grant cannot resume; creating a new connection requires a new
reviewed mapping and does not inherit the old cursor. The network path still
requires the optional, separately approved Sandbox smoke before any live
connection claim.
