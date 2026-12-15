# Stage 07 banking operations runbook (isolated test)

Finora's generally usable paths remain CSV/XLSX and manual entry. Production
settings reject any attempt to enable banking. Do not copy an isolated
installation's environment or keys into a shared or production installation.

## Synthetic proof before a demo

1. Use a fresh, disposable Compose project with its own volumes. Combine
   compose.yaml and infrastructure/docker/banking-ci.compose.yaml from the
   repository root, using the same unique project name for all commands.
2. Start the Compose services, migrate the disposable database and load only
   the versioned synthetic fixture required by the acceptance harness.
   The initializer creates a runtime-generated bank keyring in a private volume;
   worker, Beat and API read the same keyring. Never print or export it.
3. In the browser sign in as a synthetic Owner. Visit Bank connections, read the
   consent disclosure, and reauthenticate in Finora. Authorize the synthetic
   source, map a supported native account to an explicit existing opening,
   and queue a fetch. Inspect its job, inbox and prior current report. Confirm
   pending events have created no signed cash. Approve only the explicitly
   intended original rows, then use authorized evidence links to check the
   new amounts. Reauthorization uses a Finora password only, never a bank password.
4. Compare the immutable prior report to the refreshed report; inspect
   unclassified currency and unknown coverage explicitly. Disconnect and verify
   historical evidence remains inspectable while new provider access is unavailable.
5. Use the exact named test commands in the Stage 07 test report for acceptance.
   This walkthrough does not substitute for the worker, migration, and release
   checks. Tear down only the named synthetic project and its volumes.

## Failure handling

| Signal | Response | Do not do |
|---|---|---|
| Queued jobs after broker loss | Confirm database outbox, worker and recovery Beat; check worker permissions on the existing writable Beat schedule; wait for bounded recovery. | Do not advance a cursor or recreate a posting based on the queue. |
| Rate limited or unavailable | Keep the last committed cursor and distinguish last attempt from success. Inspect safe error categories, wait for the bounded retry window, or disable polling. | Do not increase polling frequency or call the provider's refresh endpoint. |
| Pagination changed | Use the recovery flow from the original round cursor; require successful seal of all coherent pages. | Do not apply partial page totals or start from the failing page. |
| Stale generation, authorization, expired consent | Suspend fetches; have a currently authorized Owner review mappings and reconnect only through the consent workflow. | Never copy the old cursor to a different item. |
| New item identity or unsupported account | Require a deliberate mapping or fall back to authorized statement import. Keep old lineage and missing coverage visible. | Do not join by label, last four or observed balance. |
| Backlog, duplicate or correction | Review explicit source versions and related financial links. Resolve applicable relationship dependencies first, then deliberately approve a correction if allowed. | Do not delete original sources, force a compensation or resurrect a skipped reference. |
| Unconfirmed remote revoke | Keep local use blocked. Check bounded cleanup state and safe operational counters. Escalate to the authorized Sandbox account owner if cleanup remains unconfirmed. | Do not recover usable credentials from the cleanup queue or claim remote revocation worked. |
| Missing key version | Disable new work and restore the correct readable keyring only in the approved environment. Preserve old key IDs during authorized rotation. Confirm isolated readback with disposable keys first. | Never log keys, silently replace a missing wrapping key, or re-encrypt historical facts in place. |
| Loss of storage/database | Stop affected jobs and isolate the environment. Restore only from a verified approved backup using a separate restore environment; account for mode, authorization and generation before re-enabling. | Never advertise production RPO/RTO until measured in an approved restore drill. |

Use safe identifiers, aggregate counters and UTC timestamps only when reporting.
Never attach raw provider responses, access keys, session state, broker dumps,
bank account IDs, private export bytes or browser traces to a public issue.

## Optional external check

Only an explicitly authorized, isolated Sandbox runtime with already-installed
secret files may execute the network smoke, and only with synthetic Sandbox
items. Do not create a new account or request keys in chat. If no such files
exist, record live Sandbox as NOT RUN and keep the deterministic contract
fixture evidence separate. Never infer production eligibility from a Sandbox pass.
