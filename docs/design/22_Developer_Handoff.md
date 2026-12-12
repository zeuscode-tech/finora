# 22 — Developer handoff

**Status:** design guidance, not production code. [Figma file](https://www.figma.com/design/yge8b047D29ZT1aTnlbrBc); [screen inventory](20_Screen_Inventory.md); Stage 02 [OpenAPI](https://chatgpt.com/library?file_id=libfile_1030af71d3fc81919a09279ead44c27b&account_id=personal), [financial semantics](https://chatgpt.com/library?file_id=libfile_349b906e146c8191a5d76bf7915bac01&account_id=personal), [security](https://chatgpt.com/library?file_id=libfile_44720c450a2c8191809db3c55a15933a&account_id=personal), [permissions](https://chatgpt.com/library?file_id=libfile_55990866e6088191bfd3a5b1dbbe89a5&account_id=personal).

## Screen-to-route and API mapping

| Route family | Design frames | API dependency | Role boundary |
|---|---|---|---|
| /, /sign-up, /login, /verify-email, recovery | 04 / … | Auth registration, verification, login, reset | Public/session |
| /onboarding/company, /onboarding/account | 05 / … | Organization, currency, account, opening balance | Creator owner |
| /o/[orgId]/overview | 06 / … | Dashboard and status | All view |
| /o/[orgId]/accounts/[id]? | 07 / … | Accounts, snapshots, reconciliation | Owner/editor mutate |
| /o/[orgId]/transactions/[id]? | 08 / … | Transactions, classification, revisions | Owner/editor mutate |
| /o/[orgId]/imports/new, imports/[id] | 09 / … | Upload, mapping, preview, confirm, batch, rollback | Owner/editor import; owner rollback |
| /o/[orgId]/transfers, refunds, loans, obligations | 10 / … | Links, settlements, obligations | Owner/editor mutate |
| /o/[orgId]/reconciliation, exchange-rates, reports/* | 11 / … | Status, historical FX, reports, export | All view/export; editor/owner correct |
| /o/[orgId]/team, audit, settings | 12 / … | Membership, invite, audit, settings | Owner admin; own profile all |

See [20](20_Screen_Inventory.md) for frame-level coverage and gaps. Stage 02 OpenAPI, rather than Figma labels, determines exact endpoint paths and schemas.

## Component-to-code mapping

| Figma pattern | Suggested shadcn/ui or React primitive |
|---|---|
| Button, icon button | Button with variant, pending and focus states |
| Text/numeric input | Input, Label, Field/Error; decimal string form state |
| Select/combobox | Select or Command + Popover |
| Dialog/confirmation | AlertDialog, destructive reason, focus restoration |
| Drawer/mobile navigation | Sheet |
| Tabs | Tabs or ToggleGroup |
| Badge/status | Badge with text and supplemental icon |
| Dense data table | Table, server cursor pagination, mobile cards |
| Date/range | Calendar + Popover, organization timezone |
| Toast/alert | Sonner and Alert |
| File import | Native file input/dropzone; server validates content |
| Trend chart | Recharts with accessible data table |

Some design screens use repeated editable primitives instead of component instances. Extract code patterns from the component page and resolve this design debt before pixel-level implementation.

## CSS token suggestions

| CSS variable | Value |
|---|---|
| --finora-bg | #F8FAFC |
| --finora-surface | #FFFFFF |
| --finora-brand | #0F766E |
| --finora-brand-soft | #E6F4F1 |
| --finora-ink | #101828 |
| --finora-muted | #475467 |
| --finora-border | #E2E8F0 |
| --finora-success | #166534 |
| --finora-warning | #B45309 |
| --finora-error | #B91C1C |

Desktop 1440 px has a 232 px sidebar and ~1060 px content rail. At 1280 px reduce gutters; at 768 px use a nav drawer; at 390 px stack KPIs and replace dense rows with cards/details. These breakpoint behaviors require dedicated visual review; 1440, 1280, 768 and 390 representative frames now exist for seven critical route families. Maintain text expansion room for Russian and 200% zoom.

## Financial formatting and interactions

- API money is decimal string plus ISO currency. Show native account currency, transaction original currency and base equivalent separately. Do not use JavaScript Number for financial summation. Display historical rate direction, effective date and provenance at transaction detail.
- Dashboard and reports expose complete, incomplete, unreconciled and missing-FX causes. Unknown transactions must not silently enter operating totals. Report export and drilldown share filters and report revision.
- Import: upload → validate → map/locale → preview → duplicate/invalid review → confirm → progress/result. Show exact imported/skipped/blocked counts, preserve immutable source rows, use idempotency key and owner-only rollback reason.
- Classification correction requires reason/revision. Transfers, principal, processor payouts and owner capital are not operating revenue. Refunds reverse linked original classification. Unpaid obligations remain separate.
- Hide owner controls for editor/viewer and revalidate on the server. Viewer can export. Revocation invalidates export access and pending jobs. Financial source rows are immutable for all roles.
- Every route needs loading, empty, validation, retryable error, permission denied and appropriate incomplete state. Avoid optimistic financial assertions before server response.

## Security and acceptance

Use explicit orgId and tenant-scoped cache keys, CSRF/session protection, secure file storage, audit events and short-lived signed export downloads from Stage 02. The Figma prototype is navigation only. Stage 04 may begin with project foundation; preserve [QA gaps](23_Design_QA_Report.md), verify exact endpoint schemas, test four viewport widths in implementation, and obtain qualified finance review before a paid pilot.

## Stage 03.1 exact key Figma nodes

| Screen | Figma node | Route / API dependency | Role |
|---|---|---|---|
| Complete USD dashboard | [4:168](https://www.figma.com/design/yge8b047D29ZT1aTnlbrBc?node-id=4-168) | `/o/[orgId]/overview`; dashboard status and source drilldown | All read |
| Import duplicate review | [5:782](https://www.figma.com/design/yge8b047D29ZT1aTnlbrBc?node-id=5-782) | `/o/[orgId]/imports/new`; preview/duplicate API | Owner/editor |
| Import batch detail | [19:64](https://www.figma.com/design/yge8b047D29ZT1aTnlbrBc?node-id=19-64) | `/o/[orgId]/imports/[id]`; row outcomes/rollback | All read, owner rollback |
| Operating result | [7:427](https://www.figma.com/design/yge8b047D29ZT1aTnlbrBc?node-id=7-427) | `/o/[orgId]/reports/operating-result`; report revision/export | All read/export |
| EUR missing FX | [15:82](https://www.figma.com/design/yge8b047D29ZT1aTnlbrBc?node-id=15-82) | report status, missing-rate queue | All read |
| Reconciliation | [7:2](https://www.figma.com/design/yge8b047D29ZT1aTnlbrBc?node-id=7-2) | `/o/[orgId]/reconciliation`; observed balance and source coverage | All read, owner/editor act |
| Owner team | [7:776](https://www.figma.com/design/yge8b047D29ZT1aTnlbrBc?node-id=7-776) | `/o/[orgId]/team`; memberships/invitations | Owner |
| Viewer report | [8:335](https://www.figma.com/design/yge8b047D29ZT1aTnlbrBc?node-id=8-335) | export creation and status | Viewer export allowed |
| Mobile import preview | [responsive page](https://www.figma.com/design/yge8b047D29ZT1aTnlbrBc) | Same import preview contract | Owner/editor |

See [20](20_Screen_Inventory.md) for all 118 desktop node IDs. The 18 mobile and 14 intermediate breakpoint specimens are not separate API routes.

## Implementation behavior and validation

| Concern | UI validation and state | Server dependency |
|---|---|---|
| Bank import | Account, type/size, locale/date, mapping, nine source rows, seven post/one duplicate skip/one invalid blocked; retry leaves review state | Upload/preview/confirm/batch APIs, idempotency and immutable source records |
| Classification/revision | Split principal 50 and interest 5; correction requires reason, shows prior revision | Transactions/classification/revision APIs and audit |
| FX | Original EUR 100, historical EUR→USD 1.10, base USD 110 only after rate; missing value shown blank | Historical rate source and override reason; no current-rate fallback |
| Reports | Complete/incomplete/unreconciled/FX states; source drilldown; export queue/ready/expired/denied | Snapshot revision and source IDs; export request/status/download rechecks membership |
| Admin | Confirmation, reason and reauthentication where specified; direct denied state | Tenant-scoped membership/permission checks, session revalidation |

Use API path/schema names in [10_API_Specification.yaml](https://chatgpt.com/library?file_id=libfile_1030af71d3fc81919a09279ead44c27b&account_id=personal) as authoritative. Figma labels are interaction copy, not a claim that an endpoint already exists. Decimal strings and fixed currency precision from Stage 02 are mandatory. The Stage 03.1 demonstration ledger is [24](24_Demo_Financial_Fixture.md).

Responsive: 1440 full shell; 1280 reduced gutters and table overflow; 768 drawer navigation, paired KPI stacks and detail drawers; 390 single-column cards, full-width primary action and import recovery in stacked steps. Maintain readable ISO currency labels, 44px target guidance, scroll containment and dialog focus. Verify all at 200% zoom and with translated labels after implementation.

## Stage 05.4 rendered interaction handoff
The rates register `7:179`, missing/override `7:255`, posting evidence `4:887`, missing EUR `15:82`, transfer `6:212`, mobile `8:85` and tablet `17:83` informed the existing shell and controls. UI distinguishes native amount, explicitly directed rate and rounded base flow. Confirm corrections with actor/reason, signed impact and previous revision; display a read-only history to Viewer. Missing values never display as zero or green. [Actual screenshots at 1440/1280/768/390](../44_Stage_05_4_Test_Report.md). Source labels/units must remain legible; do not introduce an unimplemented refresh, report, import or reconciliation control.
