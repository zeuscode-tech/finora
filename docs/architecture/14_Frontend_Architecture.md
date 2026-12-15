# 14 — Frontend architecture / MVP 1.0 page inventory
Next.js 16 App Router + TypeScript + Tailwind 4 + shadcn/ui + Recharts, pending exact patch lock and compatibility smoke. Stage 03 owns visual design. Design is English-first with locale-ready translation keys, ISO currency formatting and timezone-aware boundaries. Numeric strings remain strings until decimal-safe formatting; JavaScript Number never used for financial sums.

## Routes and flows
| Route / layout | Main controls and states | Flow / permission |
|---|---|---|
| `/` public | value proposition, scope and trial CTA | public; no invented integration logos |
| `/sign-up`, `/verify-email`, `/login`, `/forgot-password`, `/reset-password` public auth | validated forms, generic auth errors, rate-limit response | verify before organization creation |
| `/onboarding/company` private | name, base currency, timezone, start date, confirmation that base currency locks after posting | authenticated user becomes owner |
| `/onboarding/account` private | account name/type/currency, opening date/balance, manual/import choice | owner/editor; no bank-connect claim in 1.0 |
| `/o/[orgId]/overview` private | cash cards per currency, surplus card, obligations, data coverage, incomplete warnings, source drilldown | all roles; links to corrective action |
| `/o/[orgId]/accounts` | account list, own currency balance, freshness/reconciliation state | all view; editor adds |
| `/o/[orgId]/accounts/[id]` | balance timeline, transactions, opening stock, observed snapshots and reconcile action | all view; editor adjusts through event |
| `/o/[orgId]/transactions` | filters, cursor paging, uncategorized queue, source and audit link | all view; editor classifies |
| `/o/[orgId]/transactions/[id]` | source evidence, classification allocations, rate provenance, transfer/refund/loan links, revision history | editor corrections; viewer read-only |
| `/o/[orgId]/imports` | batch history, failures, overlapping import notice | all view; editor uploads |
| `/o/[orgId]/imports/new` | account/file selection, validation, mapping template, locale/date format, preview, duplicate warning, confirm, progress/report | editor; separate upload/preview/confirm with retry |
| `/o/[orgId]/imports/[id]` | immutable original-row view, errors, ingested IDs, rollback reason | viewer read; owner rollback |
| `/o/[orgId]/categories` | category list grouped by kind, archive | editor manage |
| `/o/[orgId]/transfers` | match two signed legs, FX actual rate/fee evidence, unresolved queue | editor manage |
| `/o/[orgId]/loans` and `/loans/[id]` | principal history and interest classification | editor create, viewer inspect |
| `/o/[orgId]/refunds` | link refund to original, partial and cumulative guard | editor manage |
| `/o/[orgId]/obligations` and `/obligations/[id]` | due/overdue, partial settlement and source link | editor manage, viewer inspect |
| `/o/[orgId]/reconciliation` | period/observed balance, expected balance, variance, gaps | editor run; viewer inspect |
| `/o/[orgId]/reports/cash-flow`, `/operating-result`, `/obligations` | applicable report scope (period/account for flows, economic as-of for organization obligations), completeness, source and export | all roles; label cash-basis explicitly |
| `/o/[orgId]/reports/exports/[id]` | queued/processing/ready/failed/expired; authenticated same-origin download with current requester check | requestor with current access |
| `/o/[orgId]/exchange-rates` | source/date/rate; missing-rate queue; manual reasoned override | viewer read, editor override |
| `/o/[orgId]/team` | invitations, members, revoke/transfer owner | owner only |
| `/o/[orgId]/settings` | timezone/reporting start, retention/deletion and plan display | owner edit; others own profile via `/settings/profile` |
| `/o/[orgId]/audit` | event history filters | owner only |

Public layout excludes authenticated payload; private layout has org switcher, navigation, account menu, permissions-aware actions. Server-side API remains authoritative even if buttons are hidden. Multi-organization switch clears query cache and report scope; URL orgId is explicit. Folders: `app/(public)`, `app/(auth)`, `app/(private)/o/[orgId]`, `features/{accounts,transactions,imports,finance,reports,team}`, `components/ui`, `lib/{api,auth,decimal,i18n}`. API client generated from OpenAPI after contract approval; typed fetch, abort signal and explicit credentials/CSRF. Query caching key includes orgId, actor role, filters and data_revision; mutations invalidate affected scopes. Sensitive reports never persist in service worker/localStorage. Use form schema validation plus server errors; a locale-aware import form cannot guess ambiguous dates.

Every page supports loading skeleton, empty guidance, partial/incomplete warning, retryable error and permission denied. Responsive: tables become horizontally scrollable or card alternatives; import preview remains inspectable at narrow width. Accessibility target WCAG 2.2 AA where practical: keyboard flows, focus management, labeled inputs, contrast, chart data table alternative, no color-only status, progress announced via live regions. Never show a graph without values and completeness label. No final colors, logo or component styling chosen here.

### Stage 05.7 check workspace

The organization's reconciliation workspace shows separate arithmetic, source coverage and review states. It uses calendar dates without browser-zone conversion and lets the server resolve exact bounds. Financial displays format Decimal strings; missing observations and FX are not represented by zeros. Scoped history and evidence pages do not mix revisions, and authenticated read-only views are distinct from explicit confirmation actions.

## Stage 06 reporting experience

Open **Overview**, then Cash flow, Operating result or Obligations report within the same organization. Keep committed report filters in the URL; editing a dialog does not change applied scope until confirmation. Show the organization's period/timezone, native versus base-flow view, cutoff and quality next to the figures. Obligations are organization-wide as of an economic date rather than guessed from an unpaid item's bank account. Drilldown opens the exact captured evidence, never a client-side slice of the current transaction register.

At 390 CSS px show compact summaries before long account/aging detail. Charts require an exact labeled table with units; suppress unsafe plots, never valid financial strings. Keep retry, incomplete, denial, expired and genuine zero states distinct. On org changes interrupt old requests and clear results rather than retaining charts or downloadable jobs. The [design inventory and comparison limits](../62_Dashboard_And_Reporting_Specification.md) distinguish Figma references from real browser captures.

## Banking review screens

Banking adds derived organization routes for connections, details with mapping
and sync timeline, inbox, immutable source history, and automation rules.
Existing financial detail and reporting screens can link to safe source
evidence; no financial calculations are recomputed in the browser. Source dates
and posted compensation instants have different meanings. Use the existing
design system, responsive layout, accessible controls and private session APIs;
disabled and unsupported states retain a working import path. No Figma pixel
parity is implied.

### Stage 08 assistant workspace

`/o/[orgId]/assistant` uses the existing shell and same-origin private API. It shows scoped amounts as exact text with units, known/unknown states, mode and provenance. Scope changes do not silently rewrite a prior turn. On workspace/authorization changes clear old controls, prompts, turns, evidence and pending requests rather than displaying stale data under a new heading. Dialogs must support keyboard open/close, focus return and readable status; the browser stores no private finance payload in localStorage. [Visual limits and verification](../72_Stage_08_Test_Report.md).
