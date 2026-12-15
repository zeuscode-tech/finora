# 61. Stage 06 test and release evidence

**At the time this candidate test record was written, Stage 06 acceptance was pending.** Results must be attributed to a commit, environment and method. The historical baseline, independent expected values and target CI jobs below must not be mistaken for completed Stage 06 runs.

## Accepted baseline

The [Stage 05.7 PR run](https://github.com/zeuscode-tech/finora/actions/runs/49230533828) and [separate main run](https://github.com/zeuscode-tech/finora/actions/runs/49231375347) both completed 11/11 jobs; main SHA [`e50ec282`](https://github.com/zeuscode-tech/finora/commit/e50ec282c76513e3081a5f4eb22b9e3b18c036f5). Counts were **296 backend tests, 26 frontend unit tests and 86 distinct browser journeys**. The [05.7 PNGs](https://github.com/zeuscode-tech/finora/actions/runs/49231375347/artifacts/16726185149) are not proof of new reporting screens. Its ~5.06 s save on 20,000 postings is a historical reconciliation measure, not a Stage 06 query/export measurement or a production SLA.

## Independent fixture walkthrough

Use synthetic organizations only. Do not reuse ordinary workspaces for the fixture or concatenate these separate scenarios to get a new “company total.”

1. **Cash and operating:** USD bank opens at 1,000 and cash at zero. Post +200 sale, −80 supplier, +300 loan drawdown, −100 transfer to cash, −55 split into 50 principal and 5 interest, −20 linked customer refund, +10 linked supplier refund. Record the matching +100 in cash. Independently cover the precise account/period, record observed native closings and review the match. Expected bank gross 510/255, net 255, close 1,255; cash +100, close 100; group gross 610/255, net 355, close 1,355. Verified external gross 510/155; revenue 180, expense 75, cash-basis surplus 105, margin 58.33%. Outstanding principal is separately 250. An actual bank observation 1,254 gives −1 difference, **not** a 1-unit expense. Without source coverage, a matching observation still does not earn a green status.
2. **Incomplete operating case:** in a distinct fixture leave the −55 unresolved. Known revenue 180, expense 70, surplus 110. Final margin must be null. This larger known subtotal is not improved financial performance.
3. **FX:** EUR +100 at frozen 1.10 and +20 missing. Native EUR 120, known base USD 110 plus one missing. Capture and export. Resolve the second at 1.20: refreshed base USD 134, earlier captured output still USD 110 plus missing flag. Override the first to 1.12: current USD 136. None of these figures is a USD closing stock. All missing differs from a valid value rounded to zero. Check JPY/KWD precision separately.
4. **Processor/transfer:** independent +100 receipt, −3 fee, −97 processor payout and +97 bank leg. Processor closes zero; bank rises 97, revenue 100, expense 3. A single net receipt cannot infer gross/fee. A −120/+118 verified translation across two base-valued legs gives −2 translation, not an operating expense. Exercise one-legged selected scopes.
5. **Commitments:** face 120; actual +40 and +50 post cash. Outstanding 30, cash 1,090 from 1,000 opening; a subsequent +30 makes it 0 / 1,120. Attachment/release changes outstanding, not cash. Verify shared payable 60/40 against one −100; cancelled face distinct from paid. Check due today, 1/30/31/60/61/90/91 days late and no due date by native group.
6. **Time and scope:** two adjacent dates, at-start/at-end postings; 23/25-hour days, archive, pre-opening, stock introduced during period, pending, original and later compensation, partial current day, observed zero vs missing, prior/comparison zero denominator, incompatible historical pins and evidence beyond page one.

## Preliminary engineering results (not hosted acceptance)

These are separately attributed local runs. They are **not additive counts**, and some worktree overlays did not correspond to a single published commit. [Draft PR #10](https://github.com/zeuscode-tech/finora/pull/10) initially integrated at [`aa3ab0db`](https://github.com/zeuscode-tech/finora/commit/aa3ab0db43033ed55459c6d000075227c3c6b17e); it is not necessarily the final PR revision.

| Local check | Observed result | Limit of evidence |
|---|---|---|
| Root regression/migration | 296/296 inherited backend tests; populated 05.7 fixture upgraded and destructive reverse refused; integrated focused PostgreSQL group 34/34. | Baseline count and focused group are separate. Fresh CI counts and migration logs are still required. |
| Combined frontend | 42/42 unit tests plus lint, typecheck and Next production webpack build at the integration checkpoint. | Not a four-width browser or a later head's build. |
| Independent A–E financial tests | First 12/12 passed, 0 skipped, 13.638 s, PostgreSQL 16.16. Expanded to 18/18 in 23.682 s, including parsing both historical and current CSV/PDF after an FX correction and verifying pinned replay bytes/digests. Literal fixture/test source [`d1820064`](https://github.com/zeuscode-tech/finora/commit/d1820064d0bfec5d784f6aa8cea57199fe3858d6). | Engine, API and exports were an isolated local overlay, not a single attested CI checkout. |
| Dashboard browser/design | Synthetic owner scenarios reached real API with authenticated Chromium. Eight lane checks; eight viewport PNGs covering empty and missing-FX at all four widths. Local dashboard head [`28cfc834`](https://github.com/zeuscode-tech/finora/commit/28cfc83498c2ac306fa6b598ce0c1300fc3b30d5) with shared report components. EUR 32 and USD 1,020 recorded closing were **separate** groups. | Local smoke, not 18 final Stage 06 journeys, final PR artifacts or Figma pixel comparison. No private fixture files published. |
| Report screens and exports (C) | [`2790aa6e`](https://github.com/zeuscode-tech/finora/commit/2790aa6ef84a94bedc792f568d5ac774fff47d8d): 11/11 real browser scenarios and 20 synthetic PNGs at the four widths covering incomplete cash, second evidence page, ready CSV, Viewer operating result and due-today obligations. The targeted rendered-accessibility probe checked 724 text samples, no unnamed sampled controls or visible hidden tab stops; the source modal returned focus on Escape. | Real PostgreSQL/Redis/Celery with **rclone S3-compatible storage**, not genuine Compose MinIO and not exact final CI. Overlapping workflows are not summed with B or E. |
| Local reporting acceptance (E) | 18/18 browser journeys; 60 synthetic reporting screenshots (15 states × 4 widths). | Local integrated workspace with S3-compatible test storage, not the final hosted reporting/Compose job, signed artifact, or independent Figma pixels. |
| Secure export worker (D) | [`e2a44e01`](https://github.com/zeuscode-tech/finora/commit/e2a44e01617cc6d8b7324339feaf48e6add54d7a): 14/14 targeted PostgreSQL 16.16 tests including authenticated cipher handling and parsed PDF/CSV. Multiple PDF pages retained amounts, native/base labels and repeated headers. | Confirmed on [D's final workstream candidate](https://github.com/zeuscode-tech/finora/commit/7761035efd4b8eb82e4ff03a793b3f849cd49702): 19/19 in 15.893 s, including simultaneous financial posting/audit-only download during capture, intact audit chain and a storable 256 KiB evidence row. These focused checks used a test storage transport. Only genuine private Compose MinIO can satisfy the required final storage gate. |
| Accessibility fixes | The decorative Recharts SVG had a keyboard stop inside an `aria-hidden` subtree. [C2](https://github.com/zeuscode-tech/finora/commit/1650e6ca05bedb3e44755609008350b106e48949) suppresses that stop and retains the exact table. Dashboard secondary actions were moved below the first native cash figure; at 390×844 its first amount ends at y=745 in the revised local render. | Targeted observations, not full WCAG/assistive-technology coverage. |

### Independent inspection of local screenshots

The first local reporting run supplied **60 distinct PNGs, 12,123,930 total bytes** plus an 18-journey manifest. An independent reader decoded every image and verified reported widths, heights, byte sizes and SHA-256. It visually inspected at least one example from each of the 15 named states. The canonical dashboard showed USD 1,355 native closing, 180/75/105 operating and 58.33% margin; the variance screen suppressed margin, retained USD 1,355 and separately showed signed −USD 1.00. The EUR fixture showed native EUR 120 alongside USD 110 known base flows and one missing input. These are **local synthetic** observations.

Importantly, hashes did not detect two semantic evidence gaps: the first “denied” image showed the ordinary company picker after access was revoked, and the initial obligations capture left the aging table collapsed. Both assertions were strengthened. In separate focused reruns at all four widths, an active member viewing a different actor's private job got a stable denial with no report details/download; an expanded 31–60-days aging row showed one receivable and USD 80 outstanding. The revoked-workspace redirect remained a separate check. These focused files are **not** spliced into an exact CI artifact. Independent review also found mobile table currency wrapping and a hard-to-dismiss long evidence modal; [the subsequent UI correction](https://github.com/zeuscode-tech/finora/commit/5193757d686f689c7740932c30ace334bda5330c) keeps the ISO column legible and adds a touch-accessible close control. The final hosted run must capture everything afresh.

### Local scale measurements

Disposable PostgreSQL **16.16**, Python **3.12.16**. Exactly **20,000** synthetic postings, **21,000** allocations, **20,033** pinned evidence positions; **401** pages at size 50. Cold read ~9.86 s; warmed read p50 **9.687 s**, observed max **9.773 s**. Snapshot capture **17.716 s** end to end; measured organization lock acknowledgement-to-return interval **412 ms** (distinct from full capture and not proof of all lock wait under contention). Keyset pages of size 1, 20 and 50 used **13 SQL statements** each and did not rescan financial-source tables. Generation from the same preserved scope: parsed CSV **27,649,286 bytes / 3.116 s** and parsed summary PDF **50,710 bytes / 155 ms**. These observed local runner measurements are not a production SLA; a roughly 10-second uncached report is material for interactive use. Do not hide that latency behind a fabricated loading percentage or silently omit evidence. Final exact CI, its PostgreSQL/runtime versions, memory/size metrics and any cold/warm differences remain separate.

Additional figures from the same disposable run:

| Operation | Result | Statements / measured size |
|---|---|---|
| Current report / dashboard | Cold after seeding **without OS cache flush**: 9,860 ms; dashboard 9,272 ms; warm n=3. | Report 459 SQL / 61,638 response bytes; dashboard 462 / 66,460. The 264 financial-table statements are for the whole query, not one per evidence page. |
| Account/commitment fixture | 3 included accounts, 64 postings in a separate tenant; 1,000 transfer pairs, 48 commitments, 24 attachments and 12 releases. | Aging 37.69 ms, 12 SQL / 6,320 bytes. |
| Capture / pages | Capture 634 SQL / 61,487 response bytes. All 401 pages: p50 **28.90 ms**, max **224.27 ms**; largest response **65,816 bytes**. | All pages 13 SQL each. Render from pinned rows: CSV 1 statement, no financial-table reread; summary PDF 0. |
| Resource bounds as observed | Process peak RSS ~107.44 MiB at cold read, 112.07 at capture, 127.07 after paging, 153.57 after CSV, and **311.70 MiB** after PDF. | These are cumulative process high-water values, not per-call allocation. Database 166,371,855 bytes; report relations with indexes 54,484,992 bytes; database cumulative temp bytes 200,151,412 (not a single query's spill). |

Measurements are not independent throughput or simultaneous-tenant load tests. Repeat on the exact accepted SHA and intended deployment profile before capacity planning.

## Release evidence checklist

| Gate | Evidence required on combined tree |
|---|---|
| Backend/API and migrations | All inherited + new tests; exact expected vs actual A–E; status/JSON schemas, tenant permissions, atomic snapshot, preserved 05.7 populated data, empty reverse/reapply and populated downgrade refusal. |
| Frontend | Typecheck, lint, all unit tests and production build. Distinguish browser workflows from unit tests and do not multiply unique workflows by viewport count. |
| Real integration | PostgreSQL/Redis/Celery, session/CSRF, Mailpit and real private MinIO. Check CSV/PDF contents, rendered bytes vs snapshot, unsigned object denial, worker recovery, expiry and membership revocation. |
| UI/visual | All 86 old named journeys + ≥18 new real workflows, state/width matrix 1440/1280/768/390, per-image dimensions and SHA-256, explicit Figma/assistive-tech limits. |
| 20k | Guarded empty disposable DB; compare screen, saved evidence/all pages and export to literal expected totals, capture window, independent warm/cold timings, sizes, bounded retries and query counts. No unmeasured production SLA. |
| Exact release | Final feature SHA and its PR run, actual tested checkout/tree, separate merged main SHA and main push run, same reviewed tree, inspected named job steps and independent downloaded artifact verification. No release on missing, skipped or indeterminate gates. |

Tests, diagnostics, downloadable screenshots and public workflow artifacts must contain **only** the allowed synthetic evidence. Do not include raw reports, original statements, report or signed auth tokens, HTML dumps, browser traces, customer files or SQL/bind values. Source coverage, release evidence and production professional review remain distinct obligations.

## Independently verify the CI evidence

The [offline gate](../tests/release/check_stage_06_actions.py) checks GitHub run, attempt, commit and artifact metadata **and the original ZIP bytes**. It expects 13 named jobs: the 11 baseline jobs plus `reporting-browser` and `reporting-migration`. Inspect logs separately for actual test counts, genuine MinIO and unsigned 403, populated upgrade, scale/oracle results and skipped tests. Visual meaning, accessibility and accounting correctness are not established by checksum verification.

For a candidate PR and then its distinct actual main push, retain evidence **privately** in this layout (do not add the downloads to Git):

```text
proof/pull.json
proof/pr/{run.json,jobs.json,artifacts.json,head.json,checkout.json,archive.zip}
proof/main/{run.json,jobs.json,artifacts.json,head.json,checkout.json,archive.zip}
```

Download from the GitHub API for `repos/zeuscode-tech/finora` with your usual authorized client. Keep the archive unmodified; do not unzip and re-zip it.

| Local name | Source relative to the repository API path |
|---|---|
| `pull.json` | `pulls/{number}`; refresh after the authorized merge. Confirm branch, expected feature head and merged SHA independently. |
| `run.json`, `jobs.json` | `actions/runs/{run_id}` and `actions/runs/{run_id}/attempts/{attempt}/jobs?per_page=100`. A rerun of only selected jobs is not a full fresh attempt. |
| `artifacts.json`, `archive.zip` | `actions/runs/{run_id}/artifacts?per_page=100` and original binary `actions/artifacts/{id}/zip` for **finora-reporting-evidence**. If expired or unavailable, do not substitute a local archive. |
| `head.json`, `checkout.json` | Git Database `git/commits/{sha}` for the known head and for the checkout SHA reported in the ZIP's `reporting-ci-status.json`. Do not manufacture commit metadata from the manifest. Save the PR test-merge object while reachable. |

```sh
python -m unittest discover -s tests/release -p test_stage_06_actions.py -v
python tests/release/check_stage_06_actions.py proof --pr-sha "$FINAL_PR_SHA"
# Only after merge AND the separate completed main push run:
python tests/release/check_stage_06_actions.py proof --pr-sha "$FINAL_PR_SHA" --main-sha "$MERGED_MAIN_SHA"
```

A PR's Actions checkout may be a synthetic merge. The script checks that it is either the reviewed feature head or its test merge, its **tree** equals the reviewed head's tree, and the final main tree matches both. Never count the synthetic merge as the actual merged main SHA. The verifier expects the merge-commit workflow; a different merge strategy needs explicit provenance review, not a relaxed hash check. An expired/absent artifact remains unverified.

The offline gate also rejects skipped acceptance steps (only the three pinned GitHub post-action housekeeping hooks may be conditionally skipped, and such skips are reported), missing named benchmark/MinIO/upgrade stages, and checks the successful manifest, all named journeys, the four widths and genuine distinct PNG files (size, decoded dimensions, checksums). Unexpected manifest fields, text/EXIF chunks or failure diagnostics are not accepted in the success artifact. Its own synthetic unit fixtures are not Finora product screenshots. **Local verifier self-check: 13/13 tests passed** on this workstream; no final Stage 06 run or archive is asserted by that result.
