'use client';
import Link from 'next/link';
import {sourceEffective} from '@/lib/banking';
import { useState } from 'react';
import { AppShell } from './app-shell';
import { Button, Field } from './ui';
import { Busy, Cap, display, Msg, Selector, useRole } from './finance-shared';
import { endpoint, href, kinds, label, type Tx, type Page } from '@/lib/transactions';
import type { Account } from '@/lib/accounts';
import { useResource } from './txn-shared';
export function TxList({org,accountId}:{org:string;accountId?:string}) {
  const role = useRole(org),
    [q, filter] = useState<Record<string, string>>(accountId?{account_id:accountId}:{}),
    [cursor, page] = useState('');
  const accounts = useResource<Account[]>(endpoint(org) + '/accounts', true);
  const params = new URLSearchParams({
    limit: '20',
    ...Object.fromEntries(Object.entries({ ...q, cursor }).filter(([, v]) => v)),
  });
  const rows = useResource<Page<Tx>>(endpoint(org) + '/transactions?' + params);
  const change = (k: string, v: string) => {
    page('');
    filter({ ...q, [k]: v });
  };
  return (
    <AppShell orgId={org}>
      <main className="page finance">
        <Cap
          org={org}
          title="Transactions"
          sub="Signed movements in each account’s native currency. Classifying a movement never changes its amount."
        >
          <Link className="btn btn-secondary" href={href(org) + '/categories'}>
            Categories
          </Link>
          {role.write && (
            <Link className="btn btn-primary" href={href(org) + '/transactions/new'}>
              Add transaction
            </Link>
          )}
        </Cap>
        <Msg message={role.error || rows.err || accounts.err} />
        {rows.err && <Button onClick={rows.reload}>Try again</Button>}
        <section className="card">
          <div className="between">
            <h2>Movement history</h2>
            <Button
              variant="secondary"
              aria-pressed={q.needs_classification === 'true'}
              onClick={() => {
                page('');
                filter({
                  ...q,
                  kind: '',
                  status: '',
                  needs_classification: q.needs_classification === 'true' ? '' : 'true',
                });
              }}
            >
              Needs classification
            </Button>
          </div>
          <div className="tx-filters">
            <Selector
              label="Account"
              value={q.account_id || ''}
              onChange={(v) => change('account_id', v)}
            >
              <option value="">All accounts</option>
              {accounts.data?.map((a) => (
                <option key={a.id} value={a.id}>
                  {a.name} · {a.currency}
                </option>
              ))}
            </Selector>
            <Selector label="Status" value={q.status || ''} onChange={(v) => change('status', v)}>
              <option value="">Any status</option>
              {['posted', 'pending', 'voided'].map((k) => (
                <option key={k}>{k}</option>
              ))}
            </Selector>
            <Selector
              label="Classification"
              value={q.kind || ''}
              onChange={(v) => change('kind', v)}
            >
              <option value="">All kinds</option>
              {kinds.map((k) => (
                <option value={k} key={k}>
                  {label(k)}
                </option>
              ))}
            </Selector>
            <Field
              id="tx-from"
              label="From"
              type="date"
              value={q.from || ''}
              onChange={(e) => change('from', e.target.value)}
            />
            <Field
              id="tx-to"
              label="Before"
              type="date"
              value={q.to_exclusive || ''}
              onChange={(e) => change('to_exclusive', e.target.value)}
            />
          </div>
        </section>
        {!rows.data && !rows.err && <Busy />}
        {rows.data && (
          <section aria-label="Transactions" className="card">
            {!rows.data.items.length ? (
              <>
                <h2>No matching movements</h2>
                <p>Record a manual inflow or outflow, or clear the filters to see other entries.</p>
              </>
            ) : (
              rows.data.items.map((t) => (
                <Link className="tx-row" key={t.id} href={href(org) + '/transactions/' + t.id}>
                  <span>
                    <strong>{t.description}</strong>
                    <small>
                      {accounts.data?.find((a) => a.id === t.account_id)?.name || 'Account'} ·{' '}
                      {t.source_type?.startsWith('provider')||t.provider_lineage?sourceEffective(t.effective_at,t.provider_lineage,t.source_type):new Date(t.effective_at).toLocaleString()}
                    </small>
                  </span>
                  <span>
                    {t.status} · {t.classification_state}
                  </span>
                  <b className={t.amount.startsWith('-') ? 'tx-debit' : ''}>{display(t)}</b>
                </Link>
              ))
            )}
            <div className="actions">
              {cursor && (
                <Button variant="secondary" onClick={() => page('')}>
                  First page
                </Button>
              )}
              {rows.data.meta.next_cursor && (
                <Button variant="secondary" onClick={() => page(rows.data!.meta.next_cursor!)}>
                  Next page
                </Button>
              )}
            </div>
          </section>
        )}
      </main>
    </AppShell>
  );
}
