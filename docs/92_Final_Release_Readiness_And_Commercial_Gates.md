# Finora Stage 10 release decision register

**STAGE 10 NOT COMPLETE — ENGINEERING ACCEPTANCE BLOCKED** until the reviewed feature candidate and the resulting merge commit independently pass every engineering gate. This checked-in register is not certification of its own revision; publish the final verified commit, tree, Actions ID/attempt and original evidence digests in the PR release record after execution. No commercial authorization follows from the synthetic trial.

| Decision | Required evidence | Decision owner role (individuals not assigned) | Status and next step |
|---|---|---|---|
| Engineering acceptance | Independent financial and permissions oracles, real upgrade and fenced recovery, 12 integrated journeys, 96 responsive captures, measured concurrent workloads and successful hosted restore | Release lead and independent reviewers | Open until exact runs and original artifacts are checked |
| Commercial market and contracting | Legal entity and jurisdiction, approved terms/DPA, retention and deletion policy, taxes, customer cancellation/refunds and support scope | Legal, privacy and commercial leads | Blocked pending written review; do not run destructive production deletion |
| Accounting methodology and customer acceptance | Signed pilot scope and limitations, independent qualified review, customer feedback and willingness to pay | Finance reviewer, product lead and pilot owner | Open; synthetic management cash metrics are not statutory profit and prices are hypotheses |
| Live payments | Merchant eligibility, fees, contractual terms, settlement/refund policy and separately authorized Sandbox | Finance and payment provider owners | Blocked; no charges or provider access |
| Live banking | Institution and account eligibility, consent rights, commercial terms and separately authorized Sandbox | Bank integration and privacy owners | Blocked; no real bank connection or sync |
| External AI | Approved DPA, region, exact endpoint/model, cost cap and separately authorized evaluation | Privacy, AI and budget owners | Blocked; deterministic test evidence does not cover live providers |
| Production operations | Budget and region, TLS/email, private network, KMS/rotation, managed PITR proof and named incident/on-call owners | Infrastructure, security and customer support owners | Blocked; isolated restore is not production RPO/RTO |
| Independent assurance | Scoped security and assistive technology review with findings remediated or explicitly evaluated | Independent assessors and release lead | Open; scans and automated accessibility do not certify compliance |

## Exact evidence review

For both `pr/` and `main/`, obtain the original run, jobs, artifacts, head and checkout JSON plus the original billing archive (`archive.zip`), and `evidence.zip`, `restore.zip`, `hardening.zip`. Keep the merged PR response as `pull.json`. Run:

```sh
python tests/release/check_stage_10_actions.py PRIVATE_EVIDENCE --pr-sha EXACT_FEATURE_SHA --main-sha EXACT_MERGE_SHA
```

The checker requires the original Stage 09 billing evidence and all inherited named jobs and steps, plus three separately named Stage 10 jobs. Every new ZIP is bound to the exact source run, attempt, checkout and tree and matched to GitHub's published hash. The verifier is not an oracle for the truth of a manifest: independently inspect executed steps/logs, source assertions, output measurements, original workload artifacts and screenshots. A check that was skipped, deferred or not witnessed must not be emitted as successful.

Expected manifests: `stage10-release.json`, `stage10-restore.json`, `stage10-hardening.json`. Use `head_sha`, `tested_checkout_sha`, `tree_sha`, `event`, integer `run_id` and integer `attempt` in each. The exact release check IDs and responsive screenshot naming contract are defined in the verifier. Restore includes measured backup/restore/verification seconds, bytes, rows, objects, key versions, watermark and lost interval. Hardening includes actual focused test count and separately observed unresolved critical/high totals. Only publish those results when the matching release jobs really executed and passed. No archives may contain fixtures with secrets or encrypted/raw customer payloads.
