# 17 — Future monorepo structure
Conceptual tree only. **No repository created.** The top-level folders requested for Stage 04 are:

```text
finora/
├── frontend/
│   ├── app/(public)/                 # marketing and scope
│   ├── app/(auth)/                   # verification and login
│   ├── app/(private)/o/[orgId]/      # authenticated company routes
│   ├── features/                     # accounts, imports, transactions, finance, reports, team
│   ├── components/ui/                # reviewed shadcn components
│   ├── lib/api/                      # generated typed client, CSRF, errors
│   ├── lib/decimal/                  # format strings, never calculate money via float
│   ├── lib/i18n/                     # locale and timezone support
│   └── tests/                        # component and E2E fixtures
├── backend/
│   ├── config/                       # Django, Celery, environment settings
│   ├── apps/identity/                # User and sessions
│   ├── apps/organizations/           # tenant, membership and invitation
│   ├── apps/accounts/                # accounts, opening and snapshots
│   ├── apps/ingestion/               # import, source, normalization
│   ├── apps/finance/                 # allocations, transfers, refunds, loans, obligations
│   ├── apps/fx/                      # rates and frozen valuations
│   ├── apps/reporting/               # reconciliation, reports, exports
│   ├── apps/audit/                   # append-only event logging
│   ├── apps/billing/                 # subscription entitlement interface
│   ├── apps/integration/             # provider-neutral interface; adapters only in 1.1
│   ├── apps/notification/            # outbox and email
│   ├── api/v1/                       # DRF serializers/views/version routing
│   └── tests/                        # ORM/service/API/security
├── infrastructure/
│   ├── docker/                       # images and hardening
│   ├── compose/                      # local and isolated smoke environments
│   ├── migrations/                   # operations runbooks, not Django migration duplicates
│   └── monitoring/                   # alert definitions and dashboards
├── docs/
│   ├── product/                      # Stage 01 decisions, source links
│   ├── architecture/                 # Stage 02 approved copies
│   ├── runbooks/                     # incidents, backup, restore, deletion
│   └── adr/                          # decision records and changes
├── tests/
│   ├── fixtures/                     # independently calculated financial oracle
│   ├── contracts/                    # OpenAPI/schema compatibility
│   ├── security/                     # cross-tenant and parser tests
│   └── e2e/                          # end-to-end business journeys
├── .github/workflows/                # CI/CD when repository exists
├── .env.example                      # placeholder keys only
└── README.md
```

One backend package owns models per 07/08, avoid cyclic imports through service interfaces. API OpenAPI file generated/checked against reviewed 10 contract; no divergent handwritten endpoints. Repo permissions and branch protection determined at repository creation stage, not here.
