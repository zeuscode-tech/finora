# Stage 07 implementation report: read-only bank data

Stage 07 builds an isolated integration foundation. CSV/XLSX and manual entry
remain the general 1.0 workflow, including workspaces without an eligible bank.
The deployment path does not enable banking. This report describes the change,
not consent to connect real accounts or start Stage 08.

## Accepted starting point

- Main: [05b8305d](https://github.com/zeuscode-tech/finora/commit/05b8305dc5e1fa5f0d7125749a404322ac0d9e0f),
  tree af6398aa900562409c6c0372d42a32223b6e1f3b, [PR #10](https://github.com/zeuscode-tech/finora/pull/10).
- Stage 06: [PR CI 13/13](https://github.com/zeuscode-tech/finora/actions/runs/49452044226)
  and distinct [main CI 13/13](https://github.com/zeuscode-tech/finora/actions/runs/49455642414).
  Read the [accepted handoff](64_Stage_07_Handoff.md) and retain its anchored reports.

## Integrated responsibilities

Six subagents worked on distinct scoped checkouts; the lead integrated their
changes, owned routes/configuration and reviewed joint behavior. A later single
published commit may have a different commit identity from a local lane
checkpoint: the actual reviewed tree, PR, and CI are the release authority.

| Lane | Code ownership | Dependencies |
|---|---|---|
| A: adapter | Backend integration providers, exact normalization, synthetic protocol, Sandbox transport, webhook verifier and separate credential vault | Official Plaid contracts; isolated opt-in mode and keyring |
| B: control plane | Connection and consent lifecycle, mapping, durable jobs and rounds, retry, session API and webhook routing | Adapter; organization-first authority; coherent event seal |
| C: financial boundary | Provider evidence and review, source linking to existing signed movements, correction and read projections | Control-plane account mapping; established financial/FX and report engine |
| D: deterministic automation | Versioned rules and suggestions, explicit acceptance and owner-bound polling schedule | Current classification service; durable sync queue |
| E: web application | Connections, account mapping, review, source detail, rules and safe links from financial evidence | Existing Next shell/design components; actual scope/role APIs |
| F: independent verification | Literal oracle, migration, performance, browser, CI and release evidence checker | Actual integrated code and baseline evidence, not mocks |
| Lead | Sensitive-write session authorization, wiring, API inventory, independent reconciliation and release gates | Exact combined branch and unchanged inherited behavior |

## Operator surfaces

Start at the Bank connections screen in an authorized organization. Disabled,
unavailable and unsupported flows continue to allow imports. An isolated
test Owner can grant read-only consent, map a compatible account with an
explicit existing or user-entered opening, and start a durable fetch. Safe
health, sync, and review states are separate. The inbox presents approved native
amounts and unresolved candidates separately; fetching is not posting.
The review source links back to permissible transaction, reconciliation,
account and report evidence. Rules can be previewed and accepted/rejected
independently of bank authorization, without moving money.

The integration screens are a derived extension of the existing Finora design,
not an approved Figma node or an assertion of pixel parity. See
[the runbook](70_Stage_07_Banking_Operations_Runbook.md) for setup and outage
handling and the [test report](66_Stage_07_Test_Report.md) for measured evidence.
