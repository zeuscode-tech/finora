# 60. Stage 06 implementation report

**Status at the time this candidate report was prepared: implementation under review; final release not verified here.** This record deliberately distinguishes the accepted ledger from the new reporting implementation. The current implementation candidate, its exact CI result and any exceptions belong in [the test report](61_Stage_06_Test_Report.md). A link to a design frame, public HTTP schema, private draft or successful 05.7 job is not a Stage 06 acceptance result.

## Starting point

- Repository: [zeuscode-tech/finora](https://github.com/zeuscode-tech/finora). Public, default branch `main`. Starting commit: [`e50ec282c76513e3081a5f4eb22b9e3b18c036f5`](https://github.com/zeuscode-tech/finora/commit/e50ec282c76513e3081a5f4eb22b9e3b18c036f5).
- [Stage 05.7 PR #9](https://github.com/zeuscode-tech/finora/pull/9) and [its separate main run](https://github.com/zeuscode-tech/finora/actions/runs/49231375347) established the [accepted core](58_Stage_05_Financial_Core_Final_QA.md). They did not test Stage 06.
- Six new user-facing capabilities: workspace dashboard, cash-flow report, cash-basis operating-result report, obligations report, report export request and export status. All share current organization authorization. Snapshots support drilldown/export; authenticated download is intentionally separate from export status.
- No production deployment, external provider or banking connection is part of this stage. Full regulatory compliance, professional accounting sign-off, paid product eligibility and production operational readiness are not supplied by the test suite.

## Integrated candidate, not a release

[Draft PR #10](https://github.com/zeuscode-tech/finora/pull/10) first combined the reporting lanes at [`aa3ab0db`](https://github.com/zeuscode-tech/finora/commit/aa3ab0db43033ed55459c6d000075227c3c6b17e). The local results are useful engineering evidence, not an exact final PR/main check or deployment. The overview calls the shared financial projection; the three report routes, stable snapshot/evidence endpoints and private export worker form one workflow. At that revision the [API implementation matrix](28_API_Implementation_Matrix.md) has **70 paths, 93 declared operations, 92 marked implemented** (OpenAPI 3.1.0, application 1.0.9). The only deferred operation is the unrelated account deletion request. That count describes the candidate contract, not proof that all operations have passed hosted verification.

### How to try it in the isolated development environment

1. Start the [repository's private Compose stack](../README.md#development), migrate the database, then sign in to a **synthetic** verified workspace. With no accounts, Overview offers setup and shows no invented balances. Add account facts through the normal account/transaction/import workflows; do not load test financial fixtures in an existing organization.
2. Open **Overview**. Check the local date range and completeness issue **before** interpreting the figures. Follow a report: native stock and cash movement for Cash flow, classified paid movements for Cash-basis operating result, or organization-wide as-of stock for Obligations. Do not combine a receivable face with cash.
3. Use **Report filters** and explicitly apply. Open **Inspect evidence**, capture that reviewed scope, page through the source, then follow an original posting or commitment. A changed view prompts fresh review; an earlier saved snapshot stays pinned while authorized and unexpired.
4. Choose **Export CSV** (complete allowed detail) or **Export PDF** (summary). Acknowledge incomplete data when asked, queue, then view the persisted job and download only when it is Ready. The successful browser demo must use actual bytes; a private worker/storage error is not a successful export. A Viewer can navigate/read and export their own permitted scope but cannot repair a source posting.
5. End the session normally. Do not expose the local store, publish report data or apply a fixture/downgrade to a live database. Production KMS, restores and retention/legal policy are separate.

The 11 dashboard/report operations are four current reads, three snapshot operations (capture, read, filtered evidence), and four export operations (own list, queue, own status, authorized binary download). Their exact paths and schema are in the matrix, not a second API contract.

For final acceptance, the [release record in PR #10](https://github.com/zeuscode-tech/finora/pull/10) must name the exact reviewed head, tested tree, actual merged main commit and two independent Actions runs. These identities arise during and after release: a source commit cannot contain its own Git SHA. A PR link whose checks are still queued is not confirmation. The [offline procedure](61_Stage_06_Test_Report.md#independently-verify-the-ci-evidence) verifies each pair against the original archives.

## Where to look

| Question | Primary record |
|---|---|
| What does each figure mean, and how can I reach its source? | [62: Dashboard and reporting](62_Dashboard_And_Reporting_Specification.md) |
| Can I reproduce the report I reviewed, and who can download it? | [63: Snapshot and export](63_Report_Snapshot_And_Secure_Export_Specification.md) |
| Which financial bridge does the old core guarantee? | [57: Reconciliation and coverage](57_Reconciliation_And_Coverage_Specification.md), [59: private read boundary](59_Stage_06_Handoff.md) |
| Why is there no converted cash-on-hand headline? Why no pre-signed download? | [ADR 0012](adr/0012-reporting-stocks-and-capture.md) |
| What was actually tested? | [61: Verification and limitations](61_Stage_06_Test_Report.md); [contract](architecture/10_API_Specification.yaml) and [implementation matrix](28_API_Implementation_Matrix.md) |
| What, if anything, may Stage 07 assume? | [64: Handoff](64_Stage_07_Handoff.md) |

The accepted source is a signed posting (or original opening stock for the native balance). Reports, snapshots, reconciliation discrepancies, commitments, export requests and downloads do not post money. A fresh report and an old snapshot can both be correct while displaying different knowledge of the same economic period.
