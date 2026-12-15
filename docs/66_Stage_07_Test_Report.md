# Stage 07 test report and evidence gates

This report intentionally records test methods and separates executed checks
from release acceptance. Use the PR and distinct main CI for the exact tested
repository SHA, reviewed tree, passing jobs, artifacts and final decision.

## Reproduce

- Backend: use real PostgreSQL and Redis with the CI settings and a disposable
  database; run Django checks, migration-drift checks, the previous test suites,
  and new integration tests. Validate OpenAPI and the implementation matrix.
- Hosted synthetic integration: use the banking-browser workflow's exact
  Docker Compose command and opt-in override. It uses the real PostgreSQL,
  Redis, worker, non-root writable Beat schedule, Mailpit and private MinIO.
  Match authenticated encrypted readback and anonymous HTTP 403; S3 emulation
  is not a substitute.
- Migration: use the pinned accepted Stage 06 tree and real pre-upgrade data in a
  disposable instance; compare historical scope/amounts/relationships, audit,
  pinned report evidence and permissions across upgrade. Verify the empty
  reverse/reapply and populated reverse refusal.
- Compare observed facts with the independently authored
  [banking oracle](../tests/fixtures/stage-07-banking-oracle.json), never with
  expectations emitted by the implementation being tested.
- Check performance on the accepted 20,000-posting report workload and a
  separate 20,000-event provider workload. Preserve exact durable identities
  and measure scale without claiming a platform SLA.
- Run the inherited frontend unit and E2E checks, named banking journeys and
  width evidence at 1440, 1280, 768 and 390 px. Check the original GitHub ZIP
  bytes and digest against supervisor evidence; the manifest must bind exact
  run, attempt, head, checkout and tree. There is no Figma parity claim.

## Release gates

Retain every one of the 13 Stage 06 job families. Require banking-browser and
banking-migration in addition. Do not use an earlier successful SHA, missing
or skipped required steps, emulated storage, hashless screenshots or a local
test as an exact PR/main acceptance result. Actual counts and benchmark
outputs belong to the externally anchored release record.

Optional live Plaid Sandbox is a separate check. Do not invoke it unless an
authorized isolated Sandbox runtime already contains the required secret
files. A green deterministic fixture suite is never a live provider pass.

The inherited 05.2–05.7 migration programs run from the exact accepted Stage 06
Git tree. They intentionally query historical schemas during reversal; loading
a Stage 07 ORM at that point falsely queries the as-yet-nonexistent
provider-event column. This does not remove any step or assertion. The new
banking-migration job independently upgrades the resulting populated accepted
schema using the actual Stage 07 candidate, and the main backend suite still
runs the candidate ORM and tests against the complete candidate schema.
