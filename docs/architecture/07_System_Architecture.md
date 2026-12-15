# 07 — System architecture
Status: design only, 10 December 2026. Source of truth: Stage 01 files 04 and 06; basic invitations are promoted to 1.0 to satisfy multiple-user onboarding and the explicit Stage 02 requirement (see 18). Modular monolith, one Django deployment plus Celery processes; no provider adapters implemented.

## Runtime topology
```mermaid
flowchart TD
  Browser["Next.js browser UI"] --> Web["Next.js server"]
  Web --> API["Django DRF API"]
  Browser --> API
  API --> DB[(PostgreSQL)]
  API --> Store[(Private object storage)]
  API --> Redis[(Redis broker/cache)]
  Redis --> Worker[Celery worker]
  Worker --> DB
  Worker --> Store
  Worker --> FX["Historical FX source"]
  Worker --> Mail["Transactional email"]
```
Browser calls are same-site behind reverse proxy; Next server may render shell but never caches private HTML across tenants. Redis is not a financial source of truth. Report aggregates are computed from committed PostgreSQL rows; expensive exports run as jobs, with snapshot revision included.

## Module contract and dependencies
| Django app | Owns | May depend on | Public service boundary |
|---|---|---|---|
| identity | User, credentials, sessions, verification | organization for membership lookup | authenticate, revoke session |
| organizations | Organization, Membership, Invitation, permissions | identity | resolve organization-scoped actor |
| accounts | FinancialAccount, OpeningBalance, BalanceSnapshot | organizations | account balance timeline |
| ingestion | ImportBatch/Record/Mapping, Transaction/Source | accounts, FX | normalize and commit source data |
| finance | Classification/Category, Transfer, Refund, Loan, Obligation/Settlement | ingestion, accounts, FX | validated financial posting/reversal |
| fx | Currency, ExchangeRate, Snapshot | none | immutable conversion quote |
| reporting | Reconciliation, report calculations, exports | finance, accounts, FX | report with completeness and provenance |
| audit | AuditLog append-only events | identity, organizations | transactional event append |
| billing | Plan, Subscription/entitlement snapshot | organizations | read-only entitlement decision |
| integration (1.1) | Connection, SyncJob | ingestion, audit | provider-neutral normalized feed |
| notification | Notification/outbox | identity, organizations | delivery without financial mutations |

Dependency rule: API views call application services, services write through repositories/ORM within `transaction.atomic`; reporting reads authoritative models, never parses raw files. Avoid cross-app model signals for financial side effects. All writes, including worker tasks, take explicit actor/organization context. Audited corrections create new classification versions; imported source records stay unchanged.

## Data flow
```mermaid
flowchart TD
 Upload["Upload to quarantine"] --> Parse["Validate and preview"]
 Parse --> Confirm["User confirms"]
 Confirm --> Commit["Atomic per-row ingestion"]
 Commit --> Review["Classification and links"]
 Review --> Reconcile["Balance reconciliation"]
 Reconcile --> Reports["Reports plus completeness status"]
```
Previews do not modify financial totals. Failed rows are reported, never silently skipped. Deferred async tasks reference IDs and recheck tenant/entitlements. Commit is serialized per account and import window; an outbox event is written in the same database transaction then delivered asynchronously. Reports carry `data_revision`, source coverage, FX gaps and reconciliation state.

## Versions and dependency selection
Target Python 3.12; Django 5.2 LTS; DRF 3.17; Celery 5.6; PostgreSQL 17; Redis 8; Next.js 16 Active LTS with supported Node >=20.9 (choose supported Node 22 LTS at build); TypeScript 5.x, Tailwind 4, shadcn/ui components from reviewed revision, Recharts stable 2/3 after compatibility check. Pin exact patch and lockfiles at Stage 04, compatibility smoke tests before freeze. Official support: [Django 5.2](https://docs.djangoproject.com/en/5.2/releases/5.2/), [DRF 3.17](https://www.django-rest-framework.org/community/release-notes/), [Celery](https://docs.celeryq.dev/en/stable/django/index.html), [PostgreSQL](https://www.postgresql.org/support/versioning/), [Next LTS](https://nextjs.org/support-policy), [Next requirements](https://nextjs.org/docs/app/getting-started/installation), [Tailwind](https://tailwindcss.com/docs/installation/using-postcss), [shadcn](https://ui.shadcn.com/docs/installation/next), [Recharts](https://recharts.org/). Exact package combination is a proposed target, not a tested installation.

## Non-functional boundaries
UTC timestamps, organization timezone for local date boundaries; reporting periods half-open `[start,end)`; 99th percentile targets (hypotheses): dashboard <3s for 20k rows, upload acknowledgment <2s, 10k-row import <5min. Measure before SLA. A stale export request requires a fresh review; an already captured export remains pinned to its original revision. No multi-entity consolidated reports in 1.0.

## Stage 06 reporting boundary

Interactive reads project the accepted financial models in PostgreSQL at a consistent knowledge instant. There is one ledger. The overview and all three reports share this projection; frontend code renders the supplied exact values rather than computing another financial interpretation. Opening and closing stock are native per account, never a sum of unlike currencies.

An explicit tenant/requester capture can pin that projection and its ordered source evidence for a bounded lifetime. Export is a separate durable, fenced job that renders the pinned facts. It does not silently regenerate revised figures. Redis carries work coordinates, not the financial payload; encrypted artifacts are private. A future verified provider may supply **source evidence**, not overwrite these projections. See [report definitions](../62_Dashboard_And_Reporting_Specification.md), [snapshot/export boundaries](../63_Report_Snapshot_And_Secure_Export_Specification.md) and [ADR 0012](../adr/0012-reporting-stocks-and-capture.md).
