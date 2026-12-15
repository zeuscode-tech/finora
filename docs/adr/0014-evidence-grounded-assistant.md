# ADR 0014: explain verified financial evidence without authority over the ledger

**Scope:** Stage 08 bounded engineering release. The decision does not enable external requests, change the CSV-first release promise, start Stage 09, authorize a pilot or certify accounts. See the [test record](../72_Stage_08_Test_Report.md) for verification, not this ADR.

## Problem

An answer can be grammatically convincing while adding incompatible currencies, inventing an exchange rate, treating an observation as a posting, citing a source after access is revoked, or disclosing a customer prompt. An Owner can administer a workspace without having permission to read another actor's conversations. A schema-valid model response alone solves none of these problems.

## Decision

1. **Use existing financial truth.** Read the Stage 06 projection inside its established authorization and coherent snapshot boundary. Pin scope, policy, status, revision, knowledge time and evidence selector to the turn. Independent existing rule suggestions and safe bank-source status have their own lineage. Do not give the assistant bank raw data, a ledger-write service, report-export capability or general-purpose tools.
2. **Keep the language layer replaceable.** Local evidence mode routes a bounded set of questions to typed facts and server-owned wording. Synthetic mode exercises the provider contract, without contacting a model. Optional external mode may select only pre-authorized aliases and template/relation codes in an isolated synthetic workspace. Never send free-form customer messages. Model numbers, arbitrary text, URLs or commands are not financial evidence.
3. **A link is a new authorization check.** Bind private threads and turns to current organization, creator and membership continuity. Carry a typed source reference rather than a bearer URL. Cancellation, expiry, deletion, membership revocation and global policy disable take precedence over eventual worker completion. A regrant is not a continuation of the previous grant. Deliberate refresh creates a new turn.
4. **Short retention is an upper bound, not a deletion guarantee everywhere.** Logical access ends no later than 24 hours or the earliest dependent private source expiry. Clear/delete removes access straight away. Encrypted content cleanup, metadata retention, operating backups and possible provider retention are distinct. Never use financial source deletion to remove chat.
5. **Meter the operation, never the customer's money.** Reserve bounded tokens and provider-cost exposure atomically before dispatch. Refuse work when budget, runtime, consent, membership, model eligibility or data origin cannot be established. Unknown usage stays reserved; ambiguous paid attempts are not auto-replayed. A saved cost counter is neither an invoice nor a cash movement.
6. **Fail visibly.** An unknown metric is null with a reason. An unfamiliar or action-oriented question is explicitly unsupported or needs clarification. An external refusal/outage is not proof that the financial record is clean. Show fallback provenance separately from the requested mode.

## Rejected alternatives

- A vector index over bank/raw or uploaded data creates an additional access/retention boundary for no necessary bounded question.
- Having a model calculate from selected rows loses denominator, currency, missing-source and period semantics. Adding a finance formula to the UI creates the same drift.
- A public citation URL, shared transcript, timeless response cache or assistant-managed external conversation would outlive the actor or the source.
- Automatically acting on a statement such as “confirm everything” confuses a sentence with role, reviewed inputs and explicit authorization. Navigation to an existing guarded human workflow is sufficient.
- An externally powered label for a local template or fake transport is misleading. The three modes have distinct evidence, budgets and product disclosure.

**Consequences:** no automatic classification, statutory/forecast/investment/tax assertions, payment, banking activation or commercial entitlement follows. The [financial policy](../73_AI_Assistant_And_Evidence_Specification.md), [provider review](../74_AI_Provider_Privacy_And_Evaluation_Specification.md), [operator instructions](../75_Stage_08_Assistant_Operations_Runbook.md) and [handoff](../76_Stage_09_Handoff.md) are separate from the release vote.
