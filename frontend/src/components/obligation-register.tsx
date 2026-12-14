'use client';
import { useState } from 'react';
import Link from 'next/link';
import { AppShell } from './app-shell';
import { Cap, Busy, Msg, Selector } from './finance-shared';
import { Field, Button } from './ui';
import { useResource } from './txn-shared';
import {
  useWorkspace,
  obPath,
  obHref,
  money,
  Denied,
} from './obligation-shared';
import { human, statuses, type Register } from '@/lib/obligations';
export function ObligationRegister({ org }: { org: string }) {
  const w = useWorkspace(org),
    [draft, change] = useState<Record<string, string>>({}),
    [filters, apply] = useState<Record<string, string>>({}),
    [cursor, page] = useState(''),
    [err, fail] = useState('');
  const set = (k: string, v: string) => change({ ...draft, [k]: v });
  const params = new URLSearchParams({
      ...filters,
      limit: '25',
      ...(cursor ? { cursor } : {}),
    }),
    r = useResource<Register>(obPath(org) + '?' + params);
  const cutoff = new URLSearchParams(
    Object.entries(filters).filter(([k]) => k === 'known_at' || k === 'as_of'),
  ).toString();
  function submit(e: React.FormEvent) {
    e.preventDefault();
    if (draft.from && draft.to_exclusive && draft.from >= draft.to_exclusive) {
      fail('The exclusive end must be after the start.');
      return;
    }
    const f = Object.fromEntries(
      Object.entries(draft)
        .map(([k, v]) => [k, v.trim()])
        .filter(([, v]) => v),
    );
    if (f.known_at) f.known_at = new Date(f.known_at).toISOString();
    fail('');
    apply(f);
    page('');
    r.reload();
  }
  return (
    <AppShell orgId={org}>
      <main className="page finance ob-page">
        <Cap
          org={org}
          title="Obligations"
          sub="Track commitments separately from cash. Only allocations to existing payments count as settled."
        >
          {w.write && (
            <Link className="btn btn-primary" href={obHref(org) + '/new'}>
              Record commitment
            </Link>
          )}
        </Cap>
        <Msg message={w.access.err || w.catalog.err || err} />
        {w.access.data?.role === 'viewer' && <Denied />}
        <section className="card">
          <h2>Find commitments</h2>
          <form onSubmit={submit}>
            <div className="ob-fields">
              <Selector
                label="Direction"
                value={draft.direction || ''}
                onChange={(v) => set('direction', v)}
              >
                <option value="">Both directions</option>
                <option value="receivable">Receivables</option>
                <option value="payable">Payables</option>
              </Selector>
              <Selector
                label="Currency"
                value={draft.currency || ''}
                onChange={(v) => set('currency', v)}
              >
                <option value="">All currencies</option>
                {w.units.map((c) => (
                  <option key={c.code}>{c.code}</option>
                ))}
              </Selector>
              <Selector
                label="Status"
                value={draft.status || ''}
                onChange={(v) => set('status', v)}
              >
                <option value="">All statuses</option>
                {statuses.map((s) => (
                  <option key={s} value={s}>
                    {human(s)}
                  </option>
                ))}
              </Selector>
              <Selector
                label="Overdue"
                value={draft.overdue || ''}
                onChange={(v) => set('overdue', v)}
              >
                <option value="">Any</option>
                <option value="true">Overdue only</option>
                <option value="false">Not overdue</option>
              </Selector>
              <Field
                label="Counterparty search"
                id="ob-search"
                maxLength={160}
                value={draft.search || ''}
                onChange={(e) => set('search', e.target.value)}
              />
              <Field
                label="Due from (inclusive)"
                type="date"
                id="ob-from"
                value={draft.from || ''}
                onChange={(e) => set('from', e.target.value)}
              />
              <Field
                label="Due before (exclusive)"
                type="date"
                id="ob-to"
                value={draft.to_exclusive || ''}
                onChange={(e) => set('to_exclusive', e.target.value)}
              />
            </div>
            <details>
              <summary>Historical cutoffs</summary>
              <div className="ob-fields">
                <Field
                  id="ob-as"
                  type="date"
                  label="As of business date"
                  value={draft.as_of || ''}
                  onChange={(e) => set('as_of', e.target.value)}
                />
                <Field
                  id="ob-known"
                  type="datetime-local"
                  label="Known at (your local time)"
                  value={draft.known_at || ''}
                  onChange={(e) => set('known_at', e.target.value)}
                />
              </div>
            </details>
            <div className="actions">
              <Button type="submit">Apply filters</Button>
              <Button
                type="button"
                variant="secondary"
                onClick={() => {
                  change({});
                  apply({});
                  page('');
                  fail('');
                  r.reload();
                }}
              >
                Reset filters
              </Button>
            </div>
          </form>
        </section>
        {r.err ? (
          <div>
            <Msg message={r.err} />
            <Button onClick={r.reload}>Reload register</Button>
          </div>
        ) : !r.data ? (
          <Busy />
        ) : (
          <>
            <section className="card">
              <h2>Native totals</h2>
              <p>
                All matching active commitments before pagination. Receivables
                and payables are never added together.
              </p>
              <div className="ob-totals">
                {r.data.totals.map((g) => (
                  <article key={g.direction + g.currency}>
                    <h3>
                      {g.direction === 'receivable' ? 'Receivable' : 'Payable'}{' '}
                      · {g.currency}
                    </h3>
                    <dl>
                      <dt>Face</dt>
                      <dd>{money(g.face_amount, g.currency, w.units)}</dd>
                      <dt>Settled</dt>
                      <dd>{money(g.settled_amount, g.currency, w.units)}</dd>
                      <dt>Outstanding</dt>
                      <dd>
                        {money(g.outstanding_amount, g.currency, w.units)}
                      </dd>
                    </dl>
                  </article>
                ))}
              </div>
              {!r.data.totals.length && <p>No active totals.</p>}
            </section>
            <section className="card" aria-label="Commitment register">
              <h2>Commitment register</h2>
              {cutoff && (
                <p role="status">
                  Historical view. Open the current record to make changes.
                </p>
              )}
              {!r.data.items.length ? (
                <p role="status">
                  No matching commitments. Clear the filters or record your
                  first commitment.
                </p>
              ) : (
                <ul className="ob-register">
                  {r.data.items.map((x) => (
                    <li key={x.id}>
                      <div>
                        <Link
                          href={
                            obHref(org) +
                            '/' +
                            x.id +
                            (cutoff ? '?' + cutoff : '')
                          }
                        >
                          {x.counterparty}
                        </Link>
                        <small>
                          {x.direction} · {human(x.status)}
                          {x.overdue ? ' · overdue' : ''}
                        </small>
                      </div>
                      <div>
                        <small>Due</small>
                        {x.due_on || 'Not specified'}
                      </div>
                      <div>
                        <small>Face</small>
                        {money(x.total_amount, x.currency, w.units)}
                      </div>
                      <div>
                        <small>Settled</small>
                        {money(x.settled_amount, x.currency, w.units)}
                      </div>
                      <div>
                        <small>Outstanding</small>
                        {money(x.outstanding_amount, x.currency, w.units)}
                      </div>
                    </li>
                  ))}
                </ul>
              )}
              <div className="actions">
                {cursor && (
                  <Button variant="secondary" onClick={() => page('')}>
                    First page
                  </Button>
                )}
                {r.data.meta.next_cursor && (
                  <Button
                    variant="secondary"
                    onClick={() => page(r.data!.meta.next_cursor!)}
                  >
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
