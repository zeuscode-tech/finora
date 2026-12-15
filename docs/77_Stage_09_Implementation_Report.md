# Stage 09 implementation checkpoint — not accepted

Baseline: accepted Stage 08 `a7f216cc084eba377bd15d1c41f7d93d0b0bfc0b`. Existing feature branch `feature/stage-09-saas-monetization`; repository visibility is public. This document describes a preliminary engineering checkpoint, not a commercial launch or Stage 09 acceptance.

Implemented source: `backend/apps/billing/models.py`, migrations 0003–0006 (including a PostgreSQL guard for published plan terms), `service.py`, `quota.py`, `provider.py`, `webhook.py`, `views.py` and the `billing_test` operator command; changes to organization/account/finance/import admission; billing UI in `frontend/src/components/billing-workspace.tsx`; OpenAPI 1.0.12 and CI `billing-migration`/`billing-browser` additions. Historical organizations are mapped to legacy compatibility without a payment requirement. Catalog prices are illustrative USD cents, not actual offers. The new owner UI supports a scheduled plan/cancellation request; a separate isolated command creates one trial and signed synthetic period evidence. The customer financial ledger is not written by the billing service.

Incomplete: durable outbox and worker recovery for payment events, complete webhook HTTP delivery, Stripe Sandbox live verification, full seat/account/statement/bank boundary review, 20 browser journeys, 20,000-event benchmarks, invoice lifecycle reconciliation, full commercial RBAC/state matrix and screenshots across all required states. The current isolated local adapter is not proof of a real payment. External AI, bank sync and payment network activation remain disabled by default. No production deployment is authorized.

API operations added: authenticated catalog `GET /billing/plans`; tenant membership `GET /organizations/{orgId}/billing` with invoice omission for non-owners; owner `POST /organizations/{orgId}/billing/changes` with expected revision. No public checkout or payment success endpoint. See [the API matrix](28_API_Implementation_Matrix.md) and [operations runbook](82_Stage_09_Billing_Operations_Runbook.md).


## Draft integration follow-up

The isolated local webhook now queues exact signed deliveries and the bounded worker applies them transactionally. The Owner can preview the pinned plan, reauthenticate, create one pending synthetic intent, and refresh its server-provided status. Checkout does not activate access, charge a card or write to the workspace financial ledger. The Stripe adapter has an injected transport and mock-only tests; no Stripe network use is authorized.

The broader Stage 09 gate remains open: verified scheduled plan transitions/resumption and full lifecycle/operator reconciliation and deployment-grade worker recovery, all required new browser journeys and exact-SHA release evidence are not yet established. No merge or commercial readiness is implied.
