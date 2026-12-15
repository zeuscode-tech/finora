'use client';
import { useState } from 'react';
import Link from 'next/link';
import { useRouter } from 'next/navigation';
import type { Account } from '@/lib/accounts';
import { endpoint, href } from '@/lib/transactions';
import {
  root,
  historyUrl,
  newCheckUrl,
  canReview,
  canWrite,
  statusName,
  isConfirmed,
  type Access,
  type Saved,
  type EvidencePage,
  type Evidence,
} from '@/lib/reconciliation';
import { AppShell } from './app-shell';
import { Busy, Cap, Msg, Selector } from './finance-shared';
import { Button, Field } from './ui';
import { useResource } from './txn-shared';
import {
  Badge,
  Codes,
  Facts,
  IssueLinks,
  Pager,
  ReadOnly,
  Retry,
  Totals,
  WindowLabel,
  money,
  useDecision,
} from './reconciliation-shared';
import {ProviderSourceLink} from './banking/source-link';
import { Gaps } from './reconciliation-coverage';

export function ReconciliationDetail({ org, id }: { org: string; id: string }) {
  const access = useResource<Access>(endpoint(org) + '/my-membership');
  const r = useResource<Saved>(root(org) + '/' + encodeURIComponent(id));
  const err = access.err || r.err;
  return (
    <AppShell orgId={org}>
      <main className="page finance rec-page">
        <Cap
          org={org}
          title="Reconciliation detail"
          sub="A saved comparison, not a bank certification."
        >
          <Link
            className="btn btn-secondary"
            href={historyUrl(org, r.data?.account_id)}
          >
            Check history
          </Link>
        </Cap>
        {err ? (
          <Retry
            error={err}
            retry={() => {
              access.reload();
              r.reload();
            }}
          />
        ) : !r.data || !access.data ? (
          <Busy />
        ) : (
          <SavedCheck org={org} access={access.data} row={r.data} />
        )}
      </main>
    </AppShell>
  );
}

function SavedCheck({
  org,
  access,
  row,
}: {
  org: string;
  access: Access;
  row: Saved;
}) {
  const account = useResource<Account>(
    endpoint(org) + '/accounts/' + row.account_id,
  );
  const router = useRouter();
  const [reason, note] = useState('');
  const [err, fail] = useState('');
  const cmd = useDecision(access.user_id, (id) =>
    router.push(historyUrl(org) + '/' + id),
  );
  const edit = canWrite(access) && account.data?.state === 'active';
  const canConfirm = edit && canReview(row);
  const period = historyUrl(org) + '/' + row.previous_id;
  const review = (e: React.FormEvent) => {
    e.preventDefault();
    if (!canConfirm) return;
    if (reason.trim().length < 5) {
      fail('Describe your review in at least five characters.');
      return;
    }
    fail('');
    cmd.open({
      title: 'Confirm native reconciliation?',
      url: root(org) + '/' + row.id + '/review',
      body: { reason: reason.trim() },
      fingerprint: row.fingerprint,
      facts: [
        ['Account', account.data?.name],
        ['Period', <WindowLabel key="period" row={row} />],
        ['Balance', money(row, row.expected_closing)],
        ['Variance', money(row, row.variance, true)],
        ['Coverage', 'Operator-attested'],
        ['Review reason', reason.trim()],
      ],
      notice:
        'You are confirming this account and period only. This does not certify reporting or bank data.',
    });
  };
  if (account.err) return <Retry error={account.err} retry={account.reload} />;
  if (!account.data) return <Busy />;
  return (
    <>
      <ReadOnly role={access.role} />
      {account.data.state === 'archived' && (
        <p role="status" className="alert">
          Archived account · Historical evidence only.
        </p>
      )}
      {row.stale && (
        <p role="status" className="alert">
          Historical check. The evidence changed or a later decision superseded
          it. The original result below is not a current reconciliation.
        </p>
      )}
      <section className="card rec-block">
        <div className="between">
          <h2>
            <Link href={href(org) + '/accounts/' + row.account_id}>
              {account.data.name}
            </Link>{' '}
            · {row.currency}
          </h2>
          <Badge check={row} exact />
        </div>
        <WindowLabel row={row} />
        <Totals row={row} check={row} />
        {row.arithmetic === 'variance' && (
          <div role="status" className="rec-caution">
            <strong>Investigate the difference</strong>
            <p>
              Variance is observed minus expected. Check the closing source,
              dates, missing entries and duplicates. Investigate the pinned
              movements below. No adjustment was posted.
            </p>
          </div>
        )}
        {row.arithmetic === 'unknown' && (
          <p className="alert">
            An independent closing observation is missing. No variance can be
            calculated.
          </p>
        )}
        {row.arithmetic === 'matched' && row.coverage !== 'attested' && (
          <p className="alert">
            Balance matched, but coverage is incomplete. The match alone cannot
            establish that all entries were recorded.
          </p>
        )}
        {row.reviewed && (
          <p className={isConfirmed(row) ? 'rec-verified' : 'rec-info'}>
            Reviewed for this native account and period only. The evidence is
            operator-attested, not bank-verified.
          </p>
        )}
        <Gaps summary={row.coverage_summary} />
        {row.reason_codes.length > 0 && (
          <p>
            Recorded reasons: <Codes items={row.reason_codes} />
          </p>
        )}
        {edit && (
          <div>
            <Link
              className="btn btn-secondary"
              href={newCheckUrl(
                org,
                row.account_id,
                row.local_start,
                row.local_end,
              )}
            >
              Start fresh check
            </Link>
          </div>
        )}
        {canConfirm && (
          <form onSubmit={review} noValidate className="rec-inset">
            <h3>Review the matched balance</h3>
            <p>
              Inspect the pinned evidence before confirming. Only the native
              account and this period are in scope.
            </p>
            <Field
              label="Review reason"
              id="rec-approval"
              value={reason}
              required
              autoComplete="off"
              minLength={5}
              maxLength={300}
              onChange={(e) => note(e.target.value)}
            />
            <Msg message={err} />
            {cmd.message}
            <div>
              <Button disabled={cmd.busy}>Review reconciliation</Button>
            </div>
          </form>
        )}
        {cmd.dialog}
      </section>
      <section className="card rec-block">
        <h2>Reporting evidence</h2>
        {row.report_stale && (
          <p role="status" className="alert">
            Reporting evidence changed. These are the saved values, not today’s
            classifications or rates.
          </p>
        )}
        {row.report_reasons.length > 0 ? (
          <p>
            Recorded gaps: <Codes items={row.report_reasons} />
          </p>
        ) : (
          <p className="muted">
            This check does not certify a consolidated report.
          </p>
        )}
        <IssueLinks org={org} account={row.account_id} />
      </section>
      <EvidenceList org={org} row={row} />
      <section className="card rec-block">
        <div className="between">
          <h2>Decision record</h2>
          <span className="rec-neutral">Revision {row.revision}</span>
        </div>
        <Facts
          items={[
            ['Saved result', statusName[row.status]],
            ['Known at', row.known_at],
            ['Recorded at', row.created_at],
            ['Operator', row.actor_id],
            ['Reason', row.reason || 'No observation recorded'],
            ['Opening stock', row.opening_id],
            ['Observation', row.snapshot_id ?? 'None'],
            ['Policy', row.policy_version],
            [
              'Data / account revision',
              row.data_revision + ' / ' + row.account_revision,
            ],
            ['Fingerprint', <code key="digest">{row.fingerprint}</code>],
          ]}
        />
        {row.previous_id && <Link href={period}>View previous check</Link>}
      </section>
    </>
  );
}

function EvidenceList({ org, row }: { org: string; row: Saved }) {
  const [cursor, go] = useState(''),
    [kind, filter] = useState('');
  const q = new URLSearchParams({ limit: '5' });
  if (cursor) q.set('cursor', cursor);
  if (kind) q.set('kind', kind);
  const r = useResource<EvidencePage>(
    root(org) + '/' + row.id + '/evidence?' + q,
  );
  const data = r.data;
  const error =
    r.err ||
    (data && data.meta.fingerprint !== row.fingerprint
      ? 'This evidence belongs to a different revision.'
      : '');
  return (
    <section className="card rec-block">
      <div className="between">
        <h2>Pinned evidence ({row.evidence_count})</h2>
        <Selector
          label="Evidence type"
          value={kind}
          onChange={(v) => {
            go('');
            filter(v);
          }}
        >
          <option value="">All evidence</option>
          <option value="posting">Posted movements</option>
          <option value="coverage">Coverage sources</option>
          <option value="relationship">Relationship history</option>
        </Selector>
      </div>
      <p className="muted">
        Rows reflect this decision. Links open current records. A page does not
        limit the totals above.
      </p>
      {error ? (
        <Retry
          error={error}
          label="Reload evidence from start"
          retry={() => {
            go('');
            r.reload();
          }}
        />
      ) : !data ? (
        <Busy />
      ) : (
        <>
          <p role="status">
            {data.items.length} shown · {data.meta.total} matching records
          </p>
          {data.items.length ? (
            <ul className="rec-list">
              {data.items.map((item) => (
                <EvidenceRow
                  key={item.position}
                  org={org}
                  row={row}
                  item={item}
                />
              ))}
            </ul>
          ) : (
            <p>No matching evidence.</p>
          )}
          <Pager
            label="evidence"
            next={data.meta.next_cursor}
            cursor={cursor}
            go={go}
          />
        </>
      )}
    </section>
  );
}
function EvidenceRow({
  org,
  row,
  item,
}: {
  org: string;
  row: Saved;
  item: Evidence;
}) {
  const d = item.details;
  const source = d.import_batch_id ?? d.batch_id;
  const title =
    item.kind === 'posting'
      ? d.phase === 'opening'
        ? 'Before the period'
        : 'Period movement'
      : item.kind === 'relationship'
        ? 'Relationship history'
        : 'Coverage evidence';
  return (
    <li>
      <div className="between">
        <h3>
          {title} · {item.position}
        </h3>
        {item.amount !== null && (
          <strong className="rec-money">{money(row, item.amount, true)}</strong>
        )}
      </div>
      {item.kind === 'posting' && (
        <p className="muted">
          {item.effective_at} · {String(d.source_type ?? 'Recorded source')} ·
          Classification v{item.classification_revision ?? '—'} ·{' '}
          {d.precision === 'date_only'
            ? 'Date only, no proven intraday order'
            : String(d.precision ?? '')}
        </p>
      )}
      {item.kind === 'relationship' && Array.isArray(d.events) && (
        <ul aria-label="Recorded links">
          {d.events.map((event, i) => (
            <li key={i}>
              <strong>
                {String(event.kind)} · {String(event.state)}
              </strong>
              {' · Revision '}
              {String(event.revision)}
              <small>{String(event.id)}</small>
            </li>
          ))}
        </ul>
      )}
      {typeof d.source_reference === 'string' && <p>{d.source_reference}</p>}
      <nav
        className="rec-links"
        aria-label={'Evidence ' + item.position + ' sources'}
      >
        {item.transaction_id && (
          <Link href={href(org) + '/transactions/' + item.transaction_id}>
            Source transaction
          </Link>
        )}
        <ProviderSourceLink org={org} lineage={d.provider_lineage}/>
        {typeof source === 'string' && (
          <Link href={href(org) + '/imports/' + source}>Statement batch</Link>
        )}
        {item.fx_snapshot_id && item.transaction_id && (
          <Link href={href(org) + '/transactions/' + item.transaction_id}>
            Classification & FX
          </Link>
        )}
      </nav>
      <details>
        <summary>Saved evidence details</summary>
        {item.source_id && <p>Source: {item.source_id}</p>}
        {item.fx_snapshot_id && <p>FX snapshot: {item.fx_snapshot_id}</p>}
        <div
          className="rec-proof"
          tabIndex={0}
          aria-label="Recorded evidence values"
        >
          <Facts
            items={Object.entries(d)
              .filter(
                ([key]) => item.kind !== 'relationship' || key !== 'events',
              )
              .map(([key, value]) => [
                key.replaceAll('_', ' '),
                value === null
                  ? '—'
                  : typeof value === 'object'
                    ? JSON.stringify(value, null, 2)
                    : String(value),
              ])}
          />
        </div>
      </details>
    </li>
  );
}
