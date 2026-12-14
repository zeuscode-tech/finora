# Stage 05.7 test record

Local probes, initial draft evidence and baseline Actions runs below are distinct from final PR and main runs. Check [PR #9](https://github.com/zeuscode-tech/finora/pull/9) for the exact final revisions and acceptance links.

| Check | Observed result | Scope |
|---|---|---|
| Prior 05.6 PR and main | 10/10 + 10/10 | Exact original revisions cited in [55](55_Stage_05_7_Implementation_Report.md) |
| Inherited account and posting tests | 55 passed; system and migration drift checks clean | PostgreSQL 16.16 + Redis 7.4.7 on the preliminary branch, before the new combined domain was ready |
| Shared engine initial oracle tests | 14 passed | Same local PostgreSQL and Redis; before new coverage/pinned acceptance was combined |
| Reconciliation history probe | 3 passed | Real session API on a disposable integration snapshot: 23-hour DST, explicit null, audit rollback, archived account, durable replay and revocation |
| Combined local candidate | 52 targeted backend tests passed, 166.075 s; OpenAPI 3.1.0 / 1.0.8, 66 paths / 88 declared operations (81 implemented) | Exact local candidate `77944cfbccc2521ddf4f12720418bb23870e341f`; before last source and relationship changes |
| Draft CI rehearsal | [11/11 initial PR jobs](https://github.com/zeuscode-tech/finora/actions/runs/49228875687); 283 backend tests, 26 frontend units, 12 new browser journeys, 32 captured screenshots, actual Compose and MinIO | Exact initial feature head `b4ae03c6aa9c3689f167a6e0f492db0bdf0456be`, checkout tree `4eb0507ffe65e72776a44c0a1243a88c37c58558`; not the final tree |
| Final exact PR / distinct main | See [PR #9 release evidence](https://github.com/zeuscode-tech/finora/pull/9) | Required; separate run identities, all named jobs, actual logs/artifacts |

Results above may overlap the later test command; do not add them to its test count. Fixture data is synthetic. A local service that returns an unsigned storage denial other than MinIO's expected 403 does not satisfy the hosted object storage gate.

## Visual access limitation

The Finora Figma file resolved to its title and the requested reconciliation node `7:2`; the canvas showed that WebGL was unavailable in the cloud browser, so no pixel comparison was performed. The screen inventory also identifies `7:90`, `15:158` and `8:122`; they were not independently inspected in this run. Test real application rendering at 1440, 1280, 768 and 390 CSS px against the established Finora design system. Screenshots are not WCAG certification.

## Independent numeric fixtures (local candidate)

The canonical import persisted 7 posted rows, one duplicate reference and one invalid exclusion. The separately posted transfer cash leg was linked. Independent literal results, compared to service outputs:

- USD bank: opening 1,000; gross inflow 510; gross outflow 255; net 255; expected close 1,255. USD cash: 0 + 100 = 100. Group: gross in/out 610/255, net 355 and closing 1,355; external known in/out 510/155 with the same net, excluding the two matched internal legs. Loan principal 250.
- A zero difference before explicit source disposition and authorized review stayed incomplete. Reviewed exact scope produced revenue 180, expense 75, operating surplus 105 and displayed margin 58.33%. The independently corrected observation 1,254 produced variance −1 without any new movement, and earlier evidence stayed reproducible after relationship changes.
- EUR native 120: frozen USD 110 known and one missing. Resolving the EUR 20 quote produced current base flow 134 while the earlier evidence still reproduced 110; neither is a base-currency closing stock.
- Processor fixture: processor closing 0, separate bank closing 1,097 after the 97 payout, revenue 100, expense 3, surplus 97. A net receipt alone does not establish gross/fee/payout.
- Commitment fixture: two already-recorded 40 and 50 receipts take cash to 1,090 independent of allocation or release; later independent 30 makes it 1,120. Commitments, transfers, observation and coverage actions contributed no extra posting.

These are PostgreSQL-backed local acceptance results from dedicated service tests on synthetic inputs, not yet the exact final combined GitHub run or a commercial methodology approval.
