# 12 — Roles and permissions
Fixed role matrix in policy code; no editable Role/Permission DB entities in 1.0. All rights conditioned on active membership, same-tenant object, active entitlement and server-side check at execution time.

| Action | Owner | Editor | Viewer |
|---|:---:|:---:|:---:|
| View accounts/transactions/classifications/obligations/reports | ✓ | ✓ | ✓ |
| Download financial report or transaction export | ✓ | ✓ | ✓ |
| Create/rename/archive accounts; set opening balance on creation | ✓ | ✓ | — |
| Upload, map, preview and confirm import | ✓ | ✓ | — |
| Import rollback (compensating; requires reason) | ✓ | — | — |
| Manual entry, classification, category, transfer/refund/loan link | ✓ | ✓ | — |
| Create/edit obligations and settlements | ✓ | ✓ | — |
| Reconcile balances; manual FX override with reason | ✓ | ✓ | — |
| Invite/revoke users or invitations; change role | ✓ | — | — |
| Read audit trail | ✓ | — | — |
| Change company settings, deletion request, ownership transfer | ✓ | — | — |
| View own settings/change own locale | ✓ | ✓ | ✓ |
| Change plan and billing | ✓ | — | — |
| View import batches and error summaries | ✓ | ✓ | ✓ |

Export is deliberately available to viewer for stakeholder review, with visible label, full audit and restricted download. If pilot customers need viewer without export, that is a research result requiring a new permission model, not undocumented role behavior. Editor can correct financial classifications; every change records reason and version. Financial source records cannot be edited by any role.

Owner creates an invitation for editor/viewer; token stored hashed, email exact match after verified login, one use, 72h expiry, revoke on request. No owner invitation in MVP. Ownership transfer is atomic to an existing active membership after reauthentication; target becomes owner, old owner remains owner until explicit downgrade, preventing zero-owner state. At least one owner enforced by locked organization row. Revoke membership marks inactive, increments tenant authorization revision and invalidates sessions/caches/jobs; shared exports no longer accessible and pending jobs revalidate. User belonging to multiple companies chooses active org; every request includes explicit orgId. Global user profile is distinct from tenant roles. No administrator bypass through public API.

### Stage 05.6 qualification

Within verified membership, Owner/Editor may create commitments, change due date, attach/release or cancel under the financial guards. Viewer may read scoped current or historical data only. No new export or payment authority. Owner-only statement compensation retains reauthentication, whole-batch and worker-time dependency checks. [Details and limits](../53_Obligations_And_Settlements_Specification.md); [ADR 0010](../adr/0010-obligations-settlements.md).

### Stage 05.7 reconciliation policy

Authorized Owner and Editor may record a scoped, independent observation and a reasoned coverage declaration, save a period check and confirm a fresh matched/attested decision. Viewer may read scoped checks and bounded historical evidence, including archived-account history, but may not mutate it. Access is checked on every operation including idempotent replay; the original decision never grants access. Reconciliation does not grant the right to post a balancing transaction, edit cash facts, upload/export report data or operate a bank account. See [reconciliation evidence](../57_Reconciliation_And_Coverage_Specification.md).

## Stage 06 role examples

- Verified active Owner, Editor and Viewer can read the organization's reporting views, capture their own reviewed scope, request CSV/PDF and read **their own** export history/status/download. There is no organization-wide shared-download or owner override. A request ID, cursor or old role is not evidence of current permission.
- Owner/Editor may navigate to existing in-scope financial correction workflows. Creating a report, acknowledging incomplete output, saving a snapshot and downloading do **not** post cash, change classifications, mark a reconciliation reviewed or mutate an obligation. Viewer obtains no write controls.
- On organization switch or loss of access, discard private view content and reauthorize; recheck the original requester at worker and delivery boundaries. Reactivating membership is not a blanket grant to an earlier capture. See [export lifecycle](../63_Report_Snapshot_And_Secure_Export_Specification.md).

## Banking development foundation (Stage 07)

Verified active organization membership is required for redacted reads.
A current Owner alone may start/complete consent, change mappings or fetch
schedules, or disconnect, using recent current-session Finora reauthentication.
Verify membership and the applicable organization revision at the change itself.
Editor write access covers deliberate review/posting/eligible rule management,
and an explicit Owner policy may also delegate manual fetch requests. A Viewer
cannot fetch, consent, configure, review or classify. Provider callbacks use a
separate verified-provider boundary, never a user session or a caller-supplied
tenant. Current role and object scope are verified even for retries and replay.

### Stage 08 read-only assistance

| Operation | Owner | Editor | Viewer |
|---|---|---|---|
| Ask, view sources and clear/cancel **own** private work, subject to current source/membership/policy/limits | Yes | Yes | Yes |
| Read a teammate's conversation, even in the same organization | No | No | No |
| Use chat to change money, accept a rule, connect a bank, issue an export or enable billing/model network | No | No | No |

The separate existing financial screens retain their established role checks; opening a link is never approval for a mutation. Safe capability/status readout is not an external-processing enable switch. [Authority and expiry](../71_Stage_08_Implementation_Report.md).
