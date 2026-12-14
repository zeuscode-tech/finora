# Stage 05.7 implementation report

## Verified starting point

Repository: [zeuscode-tech/finora](https://github.com/zeuscode-tech/finora), public, default branch `main`. The remote baseline is `ecacfc1d0583a6597f54201d6e57f15d157f131a`. The target feature branch did not exist at the start; development uses an isolated branch/workspace.

[Previous PR #8](https://github.com/zeuscode-tech/finora/pull/8) merged head `d033ac2bdbcd6f93f4b1bd84fd99af4854472ded`. GitHub reports completed success on the independent [PR workflow](https://github.com/zeuscode-tech/finora/actions/runs/49220418394) and [main push workflow](https://github.com/zeuscode-tech/finora/actions/runs/49221332953). Both have ten successful named jobs. The 05.6 test evidence records 229 backend tests, 20 frontend unit tests and 74 distinct browser journeys. Those figures are inherited gates, not a claim about 05.7.

At that revision `AccountBalanceSnapshot` is a manual observation with an inclusive as-of timestamp for ordinary account use. The ordinary account ledger includes eligible movements at that timestamp and returns `coverage: not_assessed`. Neither contract proves completeness, nor can it be reinterpreted as an exclusive reconciliation boundary. Reconciliation is a new scoped financial read and human evidence workflow, not another ledger or a change to the earlier account-as-of contract.

## Scope

Native reconciliation, explicit source-coverage assessment, immutable check history and an internal engine boundary are in scope. Customer data, live bank sync, commercial approval, AI, billing, production rollout and Stage 06 report UI/exports are not.

## Acceptance

Acceptance is tied to the exact final Git revision and its separate PR and main runs. A candidate or a passing isolated suite does not establish readiness. See the [test record](56_Stage_05_7_Test_Report.md) and [whole-core acceptance matrix](58_Stage_05_Financial_Core_Final_QA.md).

## Developer walkthrough (synthetic only)

1. Use a fresh Compose project, start with the example environment, run migrations and seed currencies as described in README. Never run acceptance fixtures against a working account or production database.
2. In a synthetic organization, add a USD bank account with opening USD 1,000 and post a +USD 20 actual fixture receipt. In **Reconciliation**, choose that account and a finished period containing the receipt. The end date is excluded.
3. Use **Record a manual observation** with USD 1,020 and a named independent synthetic reference/reason; **Review check** and confirm. Observe zero variance and the **Incomplete** status if no source coverage has been reviewed.
4. Add separately documented manual coverage for the exact period with **Review coverage** and confirm. Make a fresh check so its evidence includes the new coverage. In detail, use **Review reconciliation** with a reason; the resulting record carries a new immutable review identity. A Viewer may inspect history but cannot do those writes.
5. Add a later-recorded, earlier-effective movement in this disposable fixture. History retains the previous numbers; the active view requests a fresh check. A variance is investigated through its linked posting, import, classification, FX and relationship evidence, not a cash adjustment.

Use `python backend/manage.py test tests` with a disposable PostgreSQL/Redis test configuration, `python tests/contracts/validate_contract.py`, and `npm run lint && npm run typecheck && npm run test && npm run build` in `frontend`. The populated migration test requires the guarded disposable environment and the exact 05.6 source Git object. The 20k benchmark and real Compose/MinIO/browser tests are separate gates. See [PR #9](https://github.com/zeuscode-tech/finora/pull/9) for linked exact CI revisions as they complete.
