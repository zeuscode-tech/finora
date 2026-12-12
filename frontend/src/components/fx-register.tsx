'use client';
import Link from 'next/link';
import { useState } from 'react';
import { AppShell } from './app-shell';
import { Cap, Busy, Msg, Selector, useRole } from './finance-shared';
import { Button, Field } from './ui';
import { useResource } from './txn-shared';
import { endpoint, href, type Page } from '@/lib/transactions';
import type { ReferenceRate, QueueEntry, FlowSummary } from '@/lib/fx';
const codes = [
  'USD',
  'EUR',
  'GBP',
  'KGS',
  'RUB',
  'CNY',
  'KZT',
  'JPY',
  'CHF',
  'CAD',
  'AUD',
  'AED',
  'KWD',
];
export function FxRegister({ org }: { org: string }) {
  const [mode, setMode] = useState('reference'),
    [from, setFrom] = useState(''),
    [to, setTo] = useState(''),
    [date, setDate] = useState(''),
    [cursor, setCursor] = useState('');
  const role = useRole(org),
    q = new URLSearchParams({ view: mode, limit: '25' });
  if (cursor) q.set('cursor', cursor);
  if (from) q.set('from_currency', from);
  if (to) q.set('to_currency', to);
  if (date) q.set('effective_on', date);
  const { data, err, reload } = useResource<
    Page<ReferenceRate | QueueEntry> & { provider_status?: {code:string;checked_at:string}; summary?: FlowSummary }
  >(endpoint(org) + '/exchange-rates?' + q);
  const change = (fn: (v: string) => void, v: string) => {
    fn(v);
    setCursor('');
  };
  const options = (
    <>
      <option value="">All currencies</option>
      {codes.map((x) => (
        <option key={x}>{x}</option>
      ))}
    </>
  );
  return (
    <AppShell orgId={org}>
      <main className="page finance">
        <Cap
          org={org}
          title="Exchange rates"
          sub="Historical evidence for individual movements. Native ledger balances remain unchanged."
        />
        <section className="card fx-panel">
          <div className="actions" aria-label="Evidence type">
            {[
              ['reference', 'Reference rates'],
              ['missing', 'Missing FX'],
              ['valuations', 'Posting valuations'],
            ].map(([id, title]) => (
              <Button
                key={id}
                aria-pressed={mode === id}
                variant={mode === id ? 'primary' : 'secondary'}
                onClick={() => change(setMode, id)}
              >
                {title}
              </Button>
            ))}
          </div>
          <div className="fx-filters">
            <Selector
              label="Source currency"
              value={from}
              onChange={(v) => change(setFrom, v)}
            >
              {options}
            </Selector>
            <Selector
              label="Target currency"
              value={to}
              onChange={(v) => change(setTo, v)}
            >
              {options}
            </Selector>
            <Field
              label="Effective date"
              id="fx-date"
              type="date"
              value={date}
              onChange={(e) => change(setDate, e.target.value)}
            />
          </div>
          <Button
            variant="secondary"
            onClick={() => {
              setFrom('');
              setTo('');
              setDate('');
              setCursor('');
              reload();
            }}
          >
            Reset filters
          </Button>
        </section>
        <Msg message={role.error || err} />
        {err && <Button onClick={reload}>Retry</Button>}
        {!data && !err && <Busy />}
        {data?.provider_status && <p className="alert" role="status">Latest source check: {data.provider_status.code.replaceAll('_',' ')} at {data.provider_status.checked_at}. Already stored dated quotes remain valid.</p>}
        {data?.summary && (
          <section className="card">
            <h2>Known movement subtotal</h2>
            <strong>
              {data.summary.known_subtotal === null
                ? 'Unavailable'
                : data.summary.currency + ' ' + data.summary.known_subtotal}
            </strong>
            <p>
              All workspace movements: {data.summary.known_count} valued,{' '}
              {data.summary.missing_count} missing. This is not consolidated
              cash. Coverage and reconciliation are not assessed.
            </p>
          </section>
        )}
        <section className="card fx-panel">
          <h2>
            {mode === 'reference'
              ? 'Historical reference rates'
              : mode === 'missing'
                ? 'Movements missing a rate'
                : 'Frozen movement values'}
          </h2>
          {data && !data.items.length && (
            <p>
              {mode === 'missing'
                ? 'No missing movements match these filters.'
                : 'No matching evidence.'}
            </p>
          )}
          {data?.items.map((x) =>
            'source_revision' in x ? (
              <article className="tx-history" key={x.id}>
                <h3>
                  {x.from_currency} → {x.to_currency}
                </h3>
                <p>
                  1 {x.from_currency} = <strong>{x.rate}</strong>{' '}
                  {x.to_currency} · {x.effective_on}
                </p>
                <p>
                  {x.provider === 'DEMO'
                    ? 'Synthetic demo, not market data'
                    : x.provider + ' reference'}{' '}
                  · Published {x.published_at ?? 'not supplied'} · Retrieved{' '}
                  {x.recorded_at}
                </p>
                {x.provider==='ECB'&&<p>Source: European Central Bank. <a href="https://data.ecb.europa.eu/data/datasets/EXR">These reference data are available free of charge from the ECB.</a></p>}
                <details>
                  <summary>Source revision and digest</summary>
                  <code>{x.source_revision}</code>
                  <p>
                    <code>{x.digest}</code>
                  </p>
                </details>
              </article>
            ) : (
              <article className="tx-history" key={x.transaction_id}>
                <h3>
                  <Link href={href(org) + '/transactions/' + x.transaction_id}>
                    {x.description}
                  </Link>
                </h3>
                <p>
                  {x.from_currency} {x.original_amount} →{' '}
                  {x.valuation?.base_amount == null
                    ? 'Unavailable'
                    : x.to_currency + ' ' + x.valuation.base_amount}{' '}
                  · {x.business_date}
                </p>
                <p>
                  {(
                    x.reason_code ??
                    x.valuation?.kind ??
                    'backfill required'
                  ).replaceAll('_', ' ')}{' '}
                  ·{' '}
                  <Link href={href(org) + '/accounts/' + x.account_id}>
                    Account
                  </Link>{' '}
                  ·{' '}
                  <Link href={href(org) + '/transactions/' + x.transaction_id}>
                    {role.write ? 'Review evidence' : 'Inspect evidence'}
                  </Link>
                </p>
              </article>
            ),
          )}
          <div className="actions">
            {cursor && (
              <Button variant="secondary" onClick={() => setCursor('')}>
                First page
              </Button>
            )}
            {data?.meta.next_cursor && (
              <Button onClick={() => setCursor(data.meta.next_cursor!)}>
                Next page
              </Button>
            )}
          </div>
        </section>
      </main>
    </AppShell>
  );
}
