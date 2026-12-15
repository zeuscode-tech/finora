# Stage 10 integrated QA report

**Current verdict: STAGE 10 NOT COMPLETE — ENGINEERING ACCEPTANCE BLOCKED.**

The reviewed Stage 09 [baseline](78_Stage_09_Test_Report.md) is not evidence for
the new release. This draft adds dedicated browser, encrypted restore and
hardening jobs to the 19 inherited job families. The job output and original
artifacts on the exact draft head are the authoritative observed outcomes.
A successful narrow checkpoint does not complete the corresponding release
gate; the independent verifier requires 12 genuine cross-feature journeys,
at least 24 verified responsive states at four widths, full restore and
hardening records, and a separate identical reviewed main-tree run.

## What to run

- `python tests/release/test_stage_10_actions.py` and the unmodified Stage 09
  self-tests verify that incomplete or wrong-SHA evidence is not accepted.
- The focused PostgreSQL suites in `backend/tests/test_stage10_*.py` exercise
  literal finance expectations, preserved export bytes, privacy defaults,
  PostgreSQL/Redis-backed billing recovery and concurrent workspace reads.
  See the focused workflow logs for executed counts and failures.
- `tests/e2e/stage10_release.py` uses real browser sessions and services and
  fails closed on remaining journeys. The initial checkout does not certify
  keyboard/accessibility, fault recovery or restored browser workflow.
- `bash tests/release/restore/drill.sh` uses two disposable stacks and writes
  only a narrowly scoped sanitized checkpoint; full encrypted lineage,
  original export expiry and key custody gates remain separate.

See [implementation](84_Stage_10_Implementation_Report.md),
[security and privacy](86_Release_Security_And_Privacy_Assessment.md),
[restore](88_Backup_Restore_And_Disaster_Recovery_Report.md) and
[commercial gates](92_Final_Release_Readiness_And_Commercial_Gates.md).

Local focused evidence: one composed financial scenario and three operations tests passed on disposable PostgreSQL 16.2 and Redis 6.2.14. Three standalone privacy assertions passed; the contract validates 111 paths, 140 operations, 139 implemented. The hosted run is separate.

A separate report-export test also passed locally (13.134 s): PostgreSQL/Redis and two genuine prefork workers, a substitute S3 transport, a kill after upload, and two claims with exactly one publication. The hosted MinIO run remains required.

## First hosted checkpoint (2026-12-15)

[PR run 49553869700](https://github.com/zeuscode-tech/finora/actions/runs/49553869700)
tested exact revision `b6b790bf0f2d08e0886c8dbfc3c9c54adb818b54`.
Twenty-one of 22 jobs succeeded, including all 19 inherited jobs,
hardening and isolated restore. The new browser job failed: onboarding
and relationships timed out; import overlap and bank replay hit assertions.
Several other journeys were partial or did not run. The original
[checkpoint manifest](https://github.com/zeuscode-tech/finora/actions/runs/49553869700/artifacts/16886746413)
records 96 passing route/width checks and successful report-evidence keyboard checks
at 390 and 1440 pixels. It did not retain the original PNGs; their recorded hashes
alone do not establish exact visual acceptance.
