# 19 — Finora design system (Stage 03)

**Status:** Figma design specification and editable component foundations, 10 December 2026. [Design file](https://www.figma.com/design/yge8b047D29ZT1aTnlbrBc). The Figma Starter workspace permits three pages; native named sections organize screens within `00–02 — Foundations & Components`, `03–12 — Desktop Journeys`, and `13–15 — Responsive & Handoff`. This is a plan constraint, not a change to the product scope.

## Principles

Use an English-first, light, compact B2B interface. Every financial value shows its currency, period and completeness state. Source rows remain accessible from metrics and reports. Never call cash-basis operating surplus “net profit”; exclude transfers, loan principal and owner capital from operating revenue. Do not imply live banking connections in MVP 1.0. The ◈ Finora wordmark is an editable typographic concept; brand name and trademark status are provisional.

## Foundations

| Token | Value | Usage |
|---|---|---|
| `bg/page` | `#F8FAFC` | App canvas |
| `bg/surface` | `#FFFFFF` | Cards, tables, dialogs |
| `bg/brand` | `#0F766E` | Primary controls and active navigation |
| `bg/brand-soft` | `#E6F4F1` | Selected items and positive status |
| `text/primary` | `#101828` | Headings, financial amounts |
| `text/secondary` | `#475467` | Supporting content |
| `border/default` | `#E2E8F0` | Dividers and card borders |
| `status/success` | `#166534` | Reconciled, complete |
| `status/warning` | `#B45309` | Incomplete, pending review |
| `status/error` | `#B91C1C` | Invalid, failed, destructive |

There are **46 editable Figma color/spacing variables** in Primitive, Semantic and Spacing collections. Implementation should retain semantic naming. Contrast must be retested on final rendered components, including selected controls and status backgrounds, against WCAG 2.2 AA. Status always has an icon or text label; color alone is insufficient.

- Typography: Inter; 30/36 page title, 25/32 KPI, 18/26 section, 14/22 body, 13/20 table, 12/18 metadata. Use tabular numerals in monetary columns.
- Spacing: 4, 8, 12, 16, 20, 24, 32, 40, 48, 64 px. Desktop content rail 1060 px within 1440 px shell; sidebar 232 px. Desktop target 1440 px; adapt at 1280, 768, and 390 px.
- Corners: 8 px controls, 10–12 px panels, full pill status. Borders 1 px. Avoid decorative elevation where a border is sufficient.
- Icon concept: 16/20 px line icons with consistent stroke. The present file uses native editable geometric/typographic marks; a complete Lucide icon audit is pending.
- Chart series: revenue teal, expenses amber, surplus slate/teal, incomplete gray hatch. Charts require a numeric table and completeness label.

## Financial formatting

Display original monetary amount and ISO code first, e.g. `EUR 100.00`; display `USD 110.00` equivalent with historical rate, date, direction and provenance. Do not derive financial sums in the UI from JavaScript floating-point numbers. Use server decimal strings and locale-aware formatting after parsing. Preserve transaction date and account timezone; reports use organization timezone boundaries. Missing historical FX produces `—` and an incomplete report, never a current-rate estimate. Keep native account currency distinct from organization base currency. Negative cash movements have a minus sign; red is supplemental.

## Components in Figma

The file contains **47 native editable component definitions**: button variants (primary/secondary/tertiary/destructive across five states), text/numeric input states, status badges, KPI, and 16 additional primitives for sidebar section, organization switcher, table row, dropzone, stepper, two alerts, account card, empty state, loading, permission denial, export state, currency field, date range, pagination, and chart legend. Component page is a reference library; the Sample data badge and Daily cash movement chart were added and instantiated in key screens. Full repeated-sidebar, table, button and dialog instance replacement remains design debt.

| Component | Behavior and states |
|---|---|
| Button | Default, hover, focus, disabled, loading; destructive requires confirmation. Focus ring visible. |
| Input | Label, hint, error, disabled; numeric input retains raw decimal string and currency code. |
| Table/row | Dense keyboard-accessible rows, clear headers, right-aligned tabular amounts, mobile card alternative. |
| Status | Complete, incomplete, unreconciled, missing FX, pending, failed; text plus tone. |
| Import stepper | Current/completed/blocked states, retained mapping and preview on recoverable error. |
| Alert | What happened, affected period/rows, correction CTA. |
| Export | Queued, ready, expired, denied; expired downloads require a new request. |

## Responsive rules

At 1280 px reduce outer gutters and preserve table columns through horizontal overflow. At 768 px use a drawer for navigation and stack KPI pairs. At 390 px use single-column cards, full-width primary action, grouped details, no compressed desktop table. Import duplicate review keeps separate imported/skipped/blocked counts. Eighteen mobile frames include import recovery and post-import review; fourteen 1280/768 breakpoint specimens cover seven critical route families. Full responsive state parity remains implementation QA.

## Accessibility and localization

Target WCAG 2.2 AA through labeled controls, semantic error copy, 44 px touch targets where practicable, visible keyboard focus, focus return after dialogs, chart data table, reduced motion, status text, and no color-only meaning. Russian and future languages require flexible button widths, 30–50% expansion room, localized numeric/date display and untranslated ISO currency codes where clarity requires it. Figma alone cannot certify accessibility; keyboard/screen-reader and implementation checks are release gates.

## Stage 03.1 verification

The file contains 46 variables, 47 components and 150 screen frames (118 desktop, 18 mobile, 14 responsive breakpoint specimens). The chart outflow alias uses amber. The A-fixture chart daily net movements are +200, −80, +300, 0, −55, −20, +10 USD for 2–8 January 2026. Use a numeric table alternative. The sample-data badge is an instance on key screens; not every repeated shell element is an instance. Contrast checks for brand on white 5.47:1, primary text 17.75:1, secondary 7.69:1, warning on soft warning 4.84:1, and error on soft error 5.89:1 were calculated at design-token level; final application contrast and assistive technology require implementation tests. See [24_Demo_Financial_Fixture.md](24_Demo_Financial_Fixture.md).
