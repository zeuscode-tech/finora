# Stage 10: backup and restore drill

The executable drill uses two isolated PostgreSQL/Redis/MinIO stacks with distinct project names, database/storage credentials and Django session secrets. It creates two synthetic tenants, owners, USD cash accounts via the account-service boundary, and one independently checked encrypted object via the actual statement storage implementation. No service other than the fixture writes on the source between commit and collection.

PostgreSQL custom-format dump and ciphertext object bytes are packed and authenticated with AES-256-GCM. The separate random archive key and version-one object key are not stored in the archive, repository or evidence JSON. Only the disposable process supplies them out-of-band; this does not prove recoverability from a separate managed key custodian. The drill refuses wrong archive/object keys, modified archive bytes and a missing archive.

The target receives a new PostgreSQL and MinIO database/bucket. The verifier applies migrations, compares the ciphertext digest and decoded bytes, checks the fixed USD 1000.00 opening and current ledger amount through Django's routed HTTP test client, authenticates both owners with CSRF, checks cross-tenant denial and rejects the old session. It runs the target API/frontend/worker/Beat after restoring. The only persistently exported report is sanitized timing, counts, cryptographic digests and booleans. Private fixture archives, persisted account identifiers, session cookies and recovery secrets are never uploaded.

**Local result:** Python compilation and archive roundtrip tests can run without Docker; invoking the full command in the current coding environment stopped at `docker compose version` because Docker was absent. Only a successful dedicated hosted run and its original exact-revision artifact can establish a performed drill. This narrow drill does not establish the all-domain financial/report/export/assistant/bank/billing recovery gate, expiry/tombstone semantics, immutable key custody, user-facing browser recovery, PITR, backups at realistic scale or production RPO/RTO. Do not use it as the full Stage 10 acceptance.

The expanded fixture also captures an encrypted historical cash-flow report via the authenticated/CSRF API, lets the actual Redis-backed worker render a CSV into MinIO, and compares its downloaded bytes, snapshot fingerprint and original deadlines after restore. It tests snapshot access denial at the original expiry using a report-service-only clock in the disposable verifier; PostgreSQL retains the exact 24-hour capture invariant. Actual elapsed 24-hour expiry and physical purge are not proved. The drill also checks access denial after editor membership revocation. With the source worker stopped, a PDF job is queued and backed up before execution. The target uses a fresh Redis, invokes outbox recovery and verifies a single attempt/artifact with a downloaded PDF. This distinguishes durable recovery of a queued report from a crash-after-claim replay; the latter and other domains are not proved by this drill.

**First hosted result:** the isolated PostgreSQL/Redis/MinIO/Celery job
[passed](https://github.com/zeuscode-tech/finora/actions/runs/49553869700/job/152575272566)
on `b6b790bf0f2d08e0886c8dbfc3c9c54adb818b54`. The original
[checkpoint](https://github.com/zeuscode-tech/finora/actions/runs/49553869700/artifacts/16886608578)
verified the historical snapshot and original expiry fields, byte-identical
CSV, and one worker attempt for a 50,694-byte PDF after restore. Two synthetic
tenants were restored; no fixture writes were missing. Backup, restore and
verification took 2.101 s, 12.105 s and 12.435 s respectively for this
122,339-byte encrypted fixture. This is not an all-domain result or a
production recovery commitment.

**Second hosted result:** [expanded restore artifact](https://github.com/zeuscode-tech/finora/actions/runs/49559726441/artifacts/16892970030)
at `a4f08df1371d38b0f5315a106ea2e2f29ef4d342` verified the immutable
transfer and source lineage, six historical allocations, and the preserved
simulated billing invoice. No fixture writes were absent. Backup, restore
and verification took 1.580 s, 8.708 s and 11.933 s for this 158,683-byte
encrypted fixture; the queued PDF appeared once. Scope remains limited
to the named fixture, not live billing, all-domain restore or production
recovery guarantees.

The next checkpoint additionally runs a synthetic statement through upload,
inspection, mapping, confirmation and posting before backup. On restore
it compares encrypted object bytes and database-row lineage and verifies
the original deadlines. On the disposable target it runs the retention
sweeper twice, at a controlled service clock, to ensure the original and
raw row are purged without altering the posted ledger. This does not
establish elapsed-time scheduling, key escrow, or real customer deletion.

**Third hosted result:** [restore checkpoint](https://github.com/zeuscode-tech/finora/actions/runs/49566034217/artifacts/16892919735)
at `3c79bcdd71f1b0e95905e00e50ec4be708742726` verifies statement import
lineage, ciphertext, and repeatable retention with the fixture clock
on the restored target with actual PostgreSQL/MinIO/Celery. The
test still does not assert that a full retention interval elapsed.

The next candidate adds a private restored-browser proof to the target
only. Its headless browser uses a temporary per-run TLS trust root;
the reverse proxy publishes no host port. It rejects a stale session,
signs in through the product UI, checks the retained account and captured
cash-flow report, opens the report evidence and downloads the original
CSV with unchanged bytes. A green hosted result is required before that
browser proof can be reported as verified.

**Fourth hosted result:** the [original restore archive](https://github.com/zeuscode-tech/finora/actions/runs/49578930058/artifacts/16899484468)
at `997a99272a9fa0a27ae2098dbc806422ff3cc13f` authenticated two clean
isolated stacks and verified actual Chromium 159 over the temporary
pinned TLS root. The stale session was rejected, fresh sign-in succeeded,
the retained account balance was USD 940.00, and the old snapshot's
source was inspected in the UI. The frozen snapshot fingerprint and the
browser-downloaded CSV digest matched the originals. Backup took 1.821 s,
restore 8.795 s and verification with browser 120.197 s on this synthetic
fixture. This proves the scoped retained-account/report/CSV workflow,
not banking/assistant data recovery, all-domain key lifecycle,
production recovery objectives or actual elapsed retention.
