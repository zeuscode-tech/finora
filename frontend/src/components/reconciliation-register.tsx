'use client';
import { useState } from 'react';
import Link from 'next/link';
import { ArrowRight, ListChecks, Plus } from 'lucide-react';
import type { Organization } from '@/lib/api';
import type { Account } from '@/lib/accounts';
import { endpoint, href, type Page } from '@/lib/transactions';
import {
  root,
  canWrite,
  historyUrl,
  newCheckUrl,
  periodIssue,
  dayInZone,
  type Check,
  type Access,
  type Scope,
} from '@/lib/reconciliation';
import { AppShell } from './app-shell';
import { Busy, Cap, Msg, Selector } from './finance-shared';
import { Button, Field } from './ui';
import { useResource } from './txn-shared';
import { Badge, ReadOnly, Retry, Pager, money } from './reconciliation-shared';
import { CheckPeriod } from './reconciliation-check';

export function AccountChecks({
  org,
  account,
  write,
}: {
  org: string;
  account: Account;
  write: boolean;
}) {
  const recent = useResource<Page<Check>>(
    root(org) + '?account_id=' + account.id + '&limit=1',
  );
  const row = recent.data?.items[0];
  return (
    <div className="rec-account">
      {recent.err ? (
        <Retry error={recent.err} retry={recent.reload} />
      ) : !recent.data ? (
        <Busy />
      ) : row ? (
        <div className="rec-links">
          <Badge check={row} />
          <Link href={historyUrl(org) + '/' + row.id}>
            Latest saved check · {row.local_start} to before {row.local_end} (
            {row.timezone})
          </Link>
        </div>
      ) : (
        <p className="muted">
          No period checked yet. An observation alone does not reconcile the
          account.
        </p>
      )}
      <div className="actions">
        {write && account.state === 'active' && (
          <Link className="btn btn-primary" href={newCheckUrl(org, account.id)}>
            Reconcile account
          </Link>
        )}
        <Link className="btn btn-secondary" href={historyUrl(org, account.id)}>
          Reconciliation history
        </Link>
      </div>
    </div>
  );
}

export function Reconciliation({
  org,
  initial,
  create,
}: {
  org: string;
  initial: Scope;
  create: boolean;
}) {
  const access = useResource<Access>(endpoint(org) + '/my-membership');
  const workspace = useResource<Organization>(endpoint(org));
  const accounts = useResource<Account[]>(endpoint(org) + '/accounts', true);
  const err = access.err || workspace.err || accounts.err;
  const edit = canWrite(access.data);
  const selected = accounts.data?.find((a) => a.id === initial.account_id);
  const invalid = !!initial.account_id && !selected;
  const newMode = create && edit;
  return (
    <AppShell orgId={org}>
      <main className="page finance rec-page">
        <Cap
          org={org}
          title={newMode ? 'New reconciliation' : 'Reconciliation'}
          sub={
            newMode
              ? 'Compare one account with an independent closing balance.'
              : 'Review each period in its original currency. Checks never move cash.'
          }
        >
          {newMode ? (
            <Link
              className="btn btn-secondary"
              href={historyUrl(org, selected?.id)}
            >
              Check history
            </Link>
          ) : (
            edit &&
            accounts.data?.some((a) => a.state === 'active') && (
              <Link
                className="btn btn-primary"
                href={newCheckUrl(
                  org,
                  selected?.state === 'active' ? selected.id : '',
                )}
              >
                <Plus aria-hidden size={17} />
                New check
              </Link>
            )
          )}
        </Cap>
        {err ? (
          <Retry
            error={err}
            retry={() => {
              access.reload();
              workspace.reload();
              accounts.reload();
            }}
          />
        ) : !access.data || !workspace.data || !accounts.data ? (
          <Busy />
        ) : invalid ? (
          <section className="card stack">
            <Msg message="This account is unavailable in this workspace." />
            <Link href={historyUrl(org)}>Return to history</Link>
          </section>
        ) : (
          <>
            <ReadOnly role={access.data.role} />
            {!accounts.data.length ? (
              <section className="card empty-fin">
                <ListChecks size={28} aria-hidden />
                <h2>No accounts to check</h2>
                <Link href={href(org) + '/accounts'}>
                  Open financial accounts
                </Link>
              </section>
            ) : newMode ? (
              <Start
                org={org}
                accounts={accounts.data}
                access={access.data}
                initial={initial}
                zone={workspace.data.timezone}
              />
            ) : (
              <History
                org={org}
                accounts={accounts.data}
                selected={initial.account_id}
              />
            )}
          </>
        )}
      </main>
    </AppShell>
  );
}

function Accounts({
  accounts,
  value,
  onChange,
  required = false,
}: {
  accounts: Account[];
  value: string;
  onChange: (id: string) => void;
  required?: boolean;
}) {
  return (
    <Selector label="Financial account" value={value} onChange={onChange}>
      <option value="">
        {required ? 'Choose an account' : 'All accounts'}
      </option>
      {accounts.map((a) => (
        <option key={a.id} value={a.id}>
          {a.name} · {a.currency}
          {a.state === 'archived' ? ' · Archived' : ''}
        </option>
      ))}
    </Selector>
  );
}

function Start({
  org,
  accounts,
  access,
  initial,
  zone,
}: {
  org: string;
  accounts: Account[];
  access: Access;
  initial: Scope;
  zone: string;
}) {
  const [scope, set] = useState(initial);
  const [preview, show] = useState<Scope | null>(null);
  const [revision, bump] = useState(0);
  const [err, fail] = useState('');
  const selected = accounts.find((a) => a.id === scope.account_id);
  const today = dayInZone(zone);
  function edit(fields: Partial<Scope>) {
    set({ ...scope, ...fields });
    fail('');
    show(null);
  }
  function submit(e: React.FormEvent) {
    e.preventDefault();
    if (!selected || selected.state !== 'active') {
      fail('Choose an active account. Archived accounts retain their history.');
      return;
    }
    const error = periodIssue(
      scope.period_start,
      scope.period_end,
      selected.opening_on,
      today,
    );
    if (error) {
      fail(error);
      return;
    }
    fail('');
    show({ ...scope });
    bump((v) => v + 1);
  }
  return (
    <>
      <section className="card rec-block">
        <div className="between">
          <h2>Account & period</h2>
          <span className="muted">Local midnight · {zone}</span>
        </div>
        <form onSubmit={submit} noValidate>
          <div className="rec-form-grid">
            <Accounts
              accounts={accounts}
              value={scope.account_id}
              required
              onChange={(account_id) => edit({ account_id })}
            />
            <Field
              type="date"
              label="Start (inclusive)"
              id="rec-start"
              required
              value={scope.period_start}
              min={selected?.opening_on}
              max={today}
              onChange={(e) => edit({ period_start: e.target.value })}
            />
            <Field
              type="date"
              label="End (exclusive)"
              id="rec-end"
              required
              value={scope.period_end}
              min={scope.period_start || selected?.opening_on}
              max={today}
              onChange={(e) => edit({ period_end: e.target.value })}
            />
          </div>
          <p className="muted">
            Choose the day after the last day you want to check.
            {selected && (
              <>
                {' '}
                <Link href={href(org) + '/accounts/' + selected.id}>
                  {selected.name}
                </Link>{' '}
                opened {selected.opening_on}.
              </>
            )}
          </p>
          <Msg message={err} />
          {selected?.state === 'archived' ? (
            <Link href={historyUrl(org, selected.id)}>
              Archived account · see saved checks
            </Link>
          ) : (
            <div>
              <Button>
                {preview ? 'Refresh figures' : 'Review period'}
                <ArrowRight size={16} aria-hidden />
              </Button>
            </div>
          )}
        </form>
      </section>
      {preview && selected && (
        <CheckPeriod
          key={revision}
          org={org}
          access={access}
          scope={preview}
          zone={zone}
          account={selected}
        />
      )}
    </>
  );
}

function History({
  org,
  accounts,
  selected,
}: {
  org: string;
  accounts: Account[];
  selected: string;
}) {
  const [account, setAccount] = useState(selected);
  const [start, from] = useState(''),
    [end, to] = useState('');
  const [filters, apply] = useState({ from: '', to_exclusive: '' });
  const [cursor, go] = useState('');
  const [err, fail] = useState('');
  const q = new URLSearchParams({ limit: '20' });
  if (account) q.set('account_id', account);
  if (cursor) q.set('cursor', cursor);
  if (filters.from) q.set('from', filters.from);
  if (filters.to_exclusive) q.set('to_exclusive', filters.to_exclusive);
  const history = useResource<Page<Check>>(root(org) + '?' + q);
  function filter(e: React.FormEvent) {
    e.preventDefault();
    if (start && end && end <= start) {
      fail('Choose an exclusive end after the start.');
      return;
    }
    fail('');
    apply({ from: start, to_exclusive: end });
    go('');
    history.reload();
  }
  return (
    <section className="card rec-block">
      <div className="between">
        <h2>Check history</h2>
        <span className="muted">Newest first · Includes earlier decisions</span>
      </div>
      <form onSubmit={filter}>
        <div className="rec-form-grid rec-history-filter">
          <Accounts
            accounts={accounts}
            value={account}
            onChange={(id) => {
              setAccount(id);
              go('');
            }}
          />
          <Field
            type="date"
            label="Period starts from"
            id="rec-from"
            value={start}
            onChange={(e) => from(e.target.value)}
          />
          <Field
            type="date"
            label="Starts before"
            id="rec-before"
            value={end}
            onChange={(e) => to(e.target.value)}
          />
          <Button variant="secondary">Filter</Button>
        </div>
        <Msg message={err} />
      </form>
      {history.err ? (
        <Retry
          error={history.err}
          label="Refresh history"
          retry={() => {
            go('');
            history.reload();
          }}
        />
      ) : !history.data ? (
        <Busy />
      ) : !history.data.items.length ? (
        <div className="empty-fin">
          <ListChecks aria-hidden size={28} />
          <h2>
            {filters.from || filters.to_exclusive
              ? 'No periods match these dates'
              : 'No checks yet'}
          </h2>
          <p>
            Saved checks show what was known at the time, even after later
            corrections.
          </p>
        </div>
      ) : (
        <>
          <div className="rec-row rec-columns" aria-hidden="true">
            <span>Account & period</span>
            <span>Expected</span>
            <span>Variance</span>
            <span>Status</span>
          </div>
          <ul className="rec-list">
            {history.data.items.map((row) => (
              <li key={row.id}>
                <Link className="rec-row" href={historyUrl(org) + '/' + row.id}>
                  <div>
                    <strong>
                      {accounts.find((a) => a.id === row.account_id)?.name ??
                        row.currency}
                    </strong>
                    <small>
                      {row.local_start} to before {row.local_end} ·{' '}
                      {row.timezone}
                    </small>
                    <small>
                      Revision {row.revision} ·{' '}
                      {new Date(row.created_at).toLocaleString()}
                    </small>
                  </div>
                  <div className="rec-number">
                    <span className="rec-mobile">Expected</span>
                    <strong>{money(row, row.expected_closing)}</strong>
                  </div>
                  <div className="rec-number">
                    <span className="rec-mobile">Variance</span>
                    <strong>
                      {row.variance === null
                        ? 'Unknown'
                        : money(row, row.variance, true)}
                    </strong>
                  </div>
                  <div>
                    <Badge check={row} />
                    {row.report_stale && (
                      <small>Reporting evidence changed</small>
                    )}
                  </div>
                </Link>
              </li>
            ))}
          </ul>
          <Pager
            cursor={cursor}
            next={history.data.meta.next_cursor}
            go={go}
            label="checks"
          />
        </>
      )}
    </section>
  );
}
