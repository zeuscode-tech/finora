# 71. Stage 08 implementation and acceptance map

The optional workspace assistant explains recorded Finora evidence. It does not change the broadly available CSV/XLSX/manual workflow, approve bank data, change classifications, move money, issue an export, or enable a paid feature. **Local evidence mode is not live AI.** Use the [test record](72_Stage_08_Test_Report.md) and the immutable PR/main release record for the tested revision and outcome; this architecture report is not a merge or launch certificate.

## Starting point and integration plan

Accepted Stage 07 main [c515b335](https://github.com/zeuscode-tech/finora/commit/c515b33565b6fe6643eee91e8cb3f396d7c4c443), tree `f26ffec1b646a6bc8ca6d43a2af2095feb95af21`; [PR #11](https://github.com/zeuscode-tech/finora/pull/11) reviewed head `df0ed06339ed11263c642b591c50ff2b0c5976da`. PR and main were separate 15/15 runs: [PR](https://github.com/zeuscode-tech/finora/actions/runs/49465511518), [main](https://github.com/zeuscode-tech/finora/actions/runs/49467916135). The new work belongs on `feature/stage-08-ai-financial-assistant`; no other repo, visibility change, live bank/model integration or production rollout is involved.

| Workstream | Implementation boundary and interface |
|---|---|
| A · evidence | `backend/apps/assistant/evidence*.py`: normalize the explicit request; use existing financial projections, current/captured source permissions, safe banking aggregates and deterministic suggestions. Build turn-local typed facts and signed internal source references. Never recompute ledger money from a page. |
| B · language/provider | `apps/assistant/{intents,engine,claim_plan,provider}.py`: eleven bounded guided intents; preserve local disposition when unsupported/ambiguous. Render only trusted templates, verify the selected facts/relations, and label fallback. External transport is restricted and off. |
| C · private lifecycle | `apps/assistant/{models,migrations,lifecycle,jobs,tasks,privacy}`: actor-owned conversations, generation-fenced authorization, encrypted payloads, durable commands/jobs, limited admission, expiration and cleanup. Redis delivers IDs, not financial content. |
| D · user interface | The Next workspace route `/o/[orgId]/assistant`, existing shell and same-origin API client. Scope, provider, completeness, known periods and citations belong with the answer. No credentials or financial state in browser persistence. |
| E · independent acceptance | Literal finance and routing fixtures; Django/PG and real Chromium flow, historical upgrade, Compose/MinIO, release-manifest and original-archive verification. Finora previously accepted 20k workloads remain part of CI. |
| F · product/governance and scale | [ADR 0014](adr/0014-evidence-grounded-assistant.md), [evidence](73_AI_Assistant_And_Evidence_Specification.md), [provider/privacy](74_AI_Provider_Privacy_And_Evaluation_Specification.md), [operations](75_Stage_08_Assistant_Operations_Runbook.md), [handoff](76_Stage_09_Handoff.md); actual read-only assistant load harness `tests/performance/stage_08_assistant.py` reuses the prior fixtures. |
| Integration | `backend/apps/assistant/{api,urls}.py`; Django settings, Compose/secret bootstrap, root URL wiring, [OpenAPI](architecture/10_API_Specification.yaml) and [implementation matrix](28_API_Implementation_Matrix.md). Validate the combined tree; individual commits are not release evidence. |

**Integrated workstream checkpoints.** These are individual changes on the feature branch, not tested release SHAs: A evidence `62831ea`, `dadbf4e`; B wording/provider `156de8b`, `a918225`; C private lifecycle `c378b9f`, `a496750`; D interface `c3139ce`, `33a3cf8`, `963c34b`; E frozen finance + language oracles `f3a1585`, `5aa36b9`, browser/HTTP gates `20be1e0`, `e094085`, exact checkout verifier `b39f024`; F scale + governance `014ae4b`, `78789cf`. Integration boundary and HTTP/session checks: `87c3678`, `cc4900c`, `60893c8`. Later fixes and the exact accepted tree must be obtained from the PR.

**Concrete inherited boundaries.** `apps.finance.report_period.normalize` and `Window` enforce period/other constraints, `apps.finance.reporting.project` obtains a coherent authorized read, and `project_in_scope` requires a preauthorized repeatable/serializable transaction. `apps.reporting.services.owned_snapshot` enforces actor, membership continuity and expiry; `apps.reporting.evidence.page` reads bounded sealed evidence. The Stage 06 report cap is 4 MiB summary / 100,000 evidence rows / 96 MiB source manifest, not a model context allowance. `apps.finance.report_commitments.project` separates native organization-wide commitments from cash. `apps.integration.rules.get_suggestion` and existing suggestion/version/outcome models establish semantics; do not call `preview` or `decide` to explain a rule. `apps.integration.common.current_role`, `apps.organizations.services.membership` and the existing audit conventions establish authority; counters and cursors are not credentials. Stages 05–07 remain valid without an assistant provider.

## HTTP contract and authority

Relative to `/api/v1/organizations/{orgId}/assistant`. The OpenAPI and implementation matrix above are normative for exact schema and statuses.

| Path | Methods | Purpose |
|---|---|---|
| `/capabilities` | GET | Report mode/limits and supported guided questions; no account secret. |
| `/threads` | GET, POST | List only the current actor's threads, or create one. |
| `/threads/{id}` | GET, DELETE | Current private metadata, or logical deletion of this actor's thread. |
| `/threads/{id}/turns` | GET, POST | Private keyset history or reviewed question. Newly queued: 202, not a completed answer. |
| `/threads/{id}/turns/{turnId}` | GET | Actual state and permitted answer; expired or stale references are not refreshed implicitly. |
| `/threads/{id}/turns/{turnId}/cancel` | POST | Cancel eligible work and fence publication. |
| `/threads/{id}/turns/{turnId}/evidence` | GET | Re-authorize a single handle or a bounded collection. No bearer URL. |
| `/attention` | GET | Current deterministic evidence indicators, not advice or risk scores. |

OpenAPI 3.1 / API 1.0.11: eight new paths, eleven operations, for **104** paths and **133** declared / **132** implemented operations across the project. The inherited account-deletion request remains deferred. Mutating requests use session + CSRF and a canonical UUID `Idempotency-Key`; cancel/delete also require the quoted numeric `If-Match` revision. Replay cannot resurrect expired, canceled or revoked private content. No feedback, external-policy enable, URL fetch, upload, finance-decision or billing endpoint is introduced. Stage 08 exposes the effective server policy, not an Owner switch that can turn on spend. See [provider controls](74_AI_Provider_Privacy_And_Evaluation_Specification.md).

## Requirements-to-proof map

This maps the approved task sections to falsifiable proof. “Required” is **not** a passed status. Candidate, inherited baseline and hosted acceptance are recorded separately in [72](72_Stage_08_Test_Report.md).

| Task sections | Required behavior | Acceptance evidence; block if absent |
|---|---|---|
| 1–4, 19–20 | Same public repository, exact baseline, combined work and reviewed release | Actual PR, feature commit/tree, accepted job steps, matching merge tree and independently successful main push. |
| 5–7 | Report-supported intent, pinned scope, exact values, citations, bounded history | Literal fixture A–G against real PG/API; known subtotal versus unknown; nonpositive margin/comparison; linked financial rows unchanged. |
| 8 | Deterministic attention, existing suggestions only | Versioned issue/variance/aging/comparison thresholds and exact permitted source. No financial write, ranking across currency or inferred category. |
| 9–10 | Honest local/synthetic/external split; no unapproved egress or customer payload | Offline transport inspection and rejected-invalid/fallback paths; live smoke status separate; zero external reservation on local load. |
| 11–13 | Privacy, durable workers, RBAC continuity, quota, purge and cost fences | Composite FK/terminal guards, real worker loss/lease recovery; independent actors and organization quotas; deny canceled, revoked and expired sources at publication/read. |
| 14, 18 | Working responsive assistant with empty, quality, refusal, state, accessibility and protected history | Actual Chromium journeys and four-width output; [design QA and limitations](design/20_Screen_Inventory.md); no artificial data, reflow or pixel-parity claim. |
| 15–17 | Financial oracle, evaluation, inherited regressions and real load | Immutable test expectations, exact score by mode, safe negative outcomes; 20k ledger, separate 20k bank events, ten concurrent callers and measured costs; genuine encrypted MinIO readback/unsigned 403 and populated upgrade. |
| 19–21 | Operator directions, original screenshot ZIP, honest handoff | Documents 71–76, release checker and independent GitHub metadata; [commercial gates](76_Stage_09_Handoff.md) explicitly open. |

**Run and inspect:** use the [isolated operator walkthrough](75_Stage_08_Assistant_Operations_Runbook.md). The [test record](72_Stage_08_Test_Report.md) lists repeatable commands, independent fixtures, evidence hierarchy and limits. Existing reporting, banking, export access, email verification and membership rules do not depend on model availability.
