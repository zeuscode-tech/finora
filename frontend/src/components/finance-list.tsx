'use client';
import { useEffect, useState } from 'react';
import Link from 'next/link';
import { Landmark, Plus, Layers } from 'lucide-react';
import { api } from '@/lib/api';
import type { List } from '@/lib/accounts';
import { AppShell } from './app-shell';
import { Button, Field } from './ui';
import { Busy, Cap, display, hrefFor, Msg, pathFor, Selector, useRole } from './finance-shared';
export function FinanceList({ org }: { org: string }) {
  const { write, error: denied } = useRole(org),
    [q, setQ] = useState(''),
    [kind, setKind] = useState(''),
    [currency, setCurrency] = useState(''),
    [state, setState] = useState(''),
    [cursor, page] = useState(''),
    [list, set] = useState<List | null>(null),
    [error, fail] = useState(''),
    [retry, bump] = useState(0);
  useEffect(() => {
    let valid = true;
    const params = new URLSearchParams({ limit: '20' });
    for (const [k, v] of Object.entries({ q, type: kind, currency, state, cursor }))
      if (v) params.set(k, v);
    api<List>(pathFor(org) + '?' + params)
      .then((x) => {
        if (valid) {
          set(x);
          fail('');
        }
      })
      .catch((e) => {
        if (valid) {
          set(null);
          fail(e.message);
        }
      });
    return () => {
      valid = false;
    };
  }, [org, q, kind, currency, state, cursor, retry]);
  const change = (fn: (s: string) => void, v: string) => {
    page('');
    fn(v);
  };
  const filtered = !!(q || kind || currency || state);
  return (
    <AppShell orgId={org}>
      <main className="page finance">
        <Cap
          org={org}
          title="Financial accounts"
          sub="Accounts and coverage. Opening amounts and observations stay in their native currencies."
        >
          {write && (
            <Link className="btn btn-primary" href={hrefFor(org) + '/new'}>
              <Plus size={17} />
              Add account
            </Link>
          )}
        </Cap>
        <Msg message={denied || error} />
        {error && !denied && (
          <Button variant="secondary" onClick={() => bump((x) => x + 1)}>
            Try again
          </Button>
        )}
        <section className="card filter-grid" aria-label="Filter accounts">
          <Field
            id="account-search"
            label="Search accounts"
            placeholder="Account name"
            value={q}
            onChange={(e) => change(setQ, e.target.value)}
          />
          <Selector label="Account type" value={kind} onChange={(v) => change(setKind, v)}>
            <option value="">All types</option>
            {['bank', 'cash', 'processor'].map((s) => (
              <option key={s}>{s}</option>
            ))}
          </Selector>
          <Selector label="Currency" value={currency} onChange={(v) => change(setCurrency, v)}>
            <option value="">All currencies</option>
            {list?.meta.currencies.map((c) => (
              <option key={c.code}>{c.code}</option>
            ))}
          </Selector>
          <Selector label="Account state" value={state} onChange={(v) => change(setState, v)}>
            <option value="">All states</option>
            <option>active</option>
            <option>archived</option>
          </Selector>
        </section>
        {!error && !denied && !list && <Busy />}
        {list && (
          <>
            {list.meta.opening_totals.length > 0 && (
              <section aria-label="Opening totals">
                <h2>Opening totals by currency</h2>
                <div className="stock-grid">
                  {list.meta.opening_totals.map((m) => (
                    <div className="stock" key={m.currency}>
                      <Layers size={16} />
                      <strong>{display(m)}</strong>
                      <small>Opening stock · filtered accounts</small>
                    </div>
                  ))}
                </div>
              </section>
            )}
            {list.meta.ledger_totals.length > 0 && (
              <section aria-label="Recorded totals">
                <h2>Recorded ledger totals by currency</h2>
                <p>Filtered accounts only. Real-world coverage is not assessed.</p>
                <div className="stock-grid">
                  {list.meta.ledger_totals.map((m) => (
                    <div className="stock" key={m.currency}>
                      <small>{m.currency} · recorded ledger</small>
                      <strong>{display(m)}</strong>
                    </div>
                  ))}
                </div>
              </section>
            )}
            <section aria-label="Accounts">
              {list.items.length === 0 ? (
                <div className="card empty-fin">
                  <Landmark size={28} />
                  <h2>{filtered ? 'No matching accounts' : 'No financial accounts yet'}</h2>
                  <p>
                    {filtered
                      ? 'Try another name or filter.'
                      : 'Add an opening balance to start tracking an account. No bank connection is required.'}
                  </p>
                </div>
              ) : (
                <div className="acc-grid">
                  {list.items.map((a) => (
                    <article key={a.id} className="card acc">
                      <div className="between">
                        <Landmark size={20} />
                        <span className={'pill ' + a.state}>{a.state}</span>
                      </div>
                      <h2>
                        <Link href={hrefFor(org) + '/' + a.id}>{a.name}</Link>
                      </h2>
                      <p className="muted">
                        {a.type} · {a.currency} ·{' '}
                        {a.source_kind === 'manual' ? 'Manual' : 'Statement import planned'}
                      </p>
                      <div className="metric">
                        <small>Opening balance</small>
                        <strong>{display(a.opening_balance)}</strong>
                      </div>
                      <small>Opened {a.opening_on}</small>
                      <p>
                        Latest observed:{' '}
                        {a.observed_balance ? display(a.observed_balance) : 'Not recorded'}
                      </p>
                    </article>
                  ))}
                </div>
              )}
              <div className="actions">
                {cursor && (
                  <Button variant="secondary" onClick={() => page('')}>
                    First page
                  </Button>
                )}
                {list.meta.next_cursor && (
                  <Button variant="secondary" onClick={() => page(list.meta.next_cursor!)}>
                    Next page
                  </Button>
                )}
              </div>
            </section>
          </>
        )}
      </main>
    </AppShell>
  );
}
