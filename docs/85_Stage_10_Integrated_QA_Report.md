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

## Second hosted checkpoint (2026-12-15)

[PR run 49559726441](https://github.com/zeuscode-tech/finora/actions/runs/49559726441)
checked exact revision `a4f08df1371d38b0f5315a106ea2e2f29ef4d342`.
All 19 inherited jobs, release hardening and expanded restore passed;
the release browser job remained incomplete. Bank and assistant failed at
synthetic workspace guards, not verified product failures. Onboarding,
import overlap and the transfer probe reached their partial assertions.
A separate disabled stack passed six browser fallback checks; it did not
cover actual backend outages, an expired private report or the
production-shaped profile.

The [original 96-image archive](https://github.com/zeuscode-tech/finora/actions/runs/49559726441/artifacts/16893075202)
matched GitHub's ZIP size and SHA-256. All PNGs decoded and their contents
matched the exact-SHA manifest. Visual review of all 24 routes across four
widths found transient loading screens, including dashboard at all four
widths. These are diagnostics, not responsive acceptance. The next
capture must wait for settled content, and it still needs explicit
critical negative-state coverage and accessibility review.

## Third hosted checkpoint (2026-12-15)

[PR run 49566034217](https://github.com/zeuscode-tech/finora/actions/runs/49566034217)
tested exact revision `3c79bcdd71f1b0e95905e00e50ec4be708742726`. All 19
inherited jobs and release restore/hardening passed. Nine integrated
browser probes reached their partial assertions without an unexpected
exception, but the integrated browser job correctly remained incomplete.
The disabled-mode check still covered six distinct browser behaviors,
not a fully production-shaped fault exercise.

The [96 original PNGs](https://github.com/zeuscode-tech/finora/actions/runs/49566034217/artifacts/16893481875)
matched GitHub's ZIP size and SHA-256, and all image bytes, dimensions
and SHA-256 values matched the exact-checkout manifest. Visual review of
the contact sheets found the dashboard and other principal surfaces in
settled states at all four widths; this is still the nominal route matrix,
not evidence for all required negative states or a conformance assessment.

Real PostgreSQL, private MinIO and Redis/Celery confirmed statement
archive recovery and target-side retention under the fixture clock.
Real prefork workers recovered the deterministic assistant and report
jobs with two claims and one publication each; the assistant test
recorded no external calls.

## Fourth hosted checkpoint (2026-12-15)

[PR run 49571642426](https://github.com/zeuscode-tech/finora/actions/runs/49571642426)
checked `4f3a53ea4c63d487a316f45d260534ecb8b3fcd1`. The new full
onboarding/import/reconciliation/captured-export scenario passed,
including an exact USD 1,200 closing balance and real CSV and PDF.
The delayed authentic account response test passed its partial scope;
it does not cover invoices, chat and private snapshot state during
navigation. The focused hardening job passed. The restored stack
test stopped before starting Chromium: Playwright's bundled Node
required `libatomic.so.1` in the slim test image. It was a test-image
bootstrap failure, not a failed product sign-in. The next candidate
installs `libatomic1` before invoking Playwright.

Full-sized review at 390 px also showed the audit Subject column cut
off in the horizontal table. The follow-up uses labeled cards at
390 and 768 px and keeps the desktop table at 1280 and 1440 px; its
actual hosted visual recheck is still required.

## Fifth hosted checkpoint (2026-12-15)

[PR run 49578930058](https://github.com/zeuscode-tech/finora/actions/runs/49578930058)
tested `997a99272a9fa0a27ae2098dbc806422ff3cc13f`. The Chromium bootstrap
fix unblocked and verified fresh browser login on the restored copy, source
inspection and the byte-identical CSV. The previous onboarding journey
remained passed. All 96 nominal screenshots were captured and the new
four-width mobile audit assertions executed. The integrated release job
still reports partial or missing cross-feature gates; the successful
restore checkpoint is not general release acceptance.

## Sixth hosted checkpoint (2026-12-15)

[PR run 49582266978](https://github.com/zeuscode-tech/finora/actions/runs/49582266978)
tested `49fa9f850785582af359bed3c0a3427001dac70c`. Twenty-one of 22
jobs passed, including release hardening and isolated restore. The
[original browser checkpoint](https://github.com/zeuscode-tech/finora/actions/runs/49582266978/artifacts/16902476916)
records one complete journey (onboarding through captured exports), 96
passing nominal route/width checks, and both scoped report-evidence keyboard
checks. It records three new assertion failures: live member-row visibility
after role demotion, the pre-adjustment net in the historical FX
fixture, and the export worker checkpoint before the kill. None of
these three journeys qualifies as a pass. The exact-SHA release gate
remains blocked. No merge or production deployment followed this run.

## Seventh hosted checkpoint (2026-12-15)

[PR run 49590404776](https://github.com/zeuscode-tech/finora/actions/runs/49590404776)
tested `a1a0fc5dc0c983384039de82e1f4abed1737fac8`. The original
[browser checkpoint](https://github.com/zeuscode-tech/finora/actions/runs/49590404776/artifacts/16905293268)
was independently downloaded and its archive digest matched GitHub's.
Onboarding and historical FX passed; eight journeys were partial and
two did not execute in the integrated manifest. The role probe reached
revocation while jobs were queued but does not assert terminal outcomes.
The export recovery probe reached a real worker kill, recovered on the
second attempt, and downloaded the correct CSV. It is evidence for
export only, not all worker domains. The 96 nominal screenshots were
retained; they do not cover every required negative state.

The original [restore checkpoint](https://github.com/zeuscode-tech/finora/actions/runs/49590404776/artifacts/16906215210)
also matched the published digest and exact checkout. It confirms fresh
Chromium login, denial of an old session, preserved statement lineage,
and source inspection and byte-identical CSV on the restored workspace.
It remains a separately scoped drill. In total 21 of 22 jobs passed;
the integrated browser gate correctly refused acceptance.
