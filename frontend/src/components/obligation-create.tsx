'use client';
import { useState } from 'react';
import { useRouter } from 'next/navigation';
import { AppShell } from './app-shell';
import { Button, Field } from './ui';
import { Busy, Cap, Selector, Msg } from './finance-shared';
import {
  useWorkspace,
  obHref,
  obPath,
  ObBack,
  money,
  Denied,
  useCommand,
} from './obligation-shared';
import { positiveMinor } from '@/lib/obligation-money';
import type { Obligation } from '@/lib/obligations';
export function ObligationCreate({ org }: { org: string }) {
  const w = useWorkspace(org),
    router = useRouter(),
    [v, set] = useState({
      direction: 'receivable',
      currency: '',
      counterparty: '',
      total_amount: '',
      due_on: '',
      issued_on: '',
      description: '',
    }),
    [err, fail] = useState('');
  const currency =
    v.currency ||
    (w.units.some((c) => c.code === 'USD') ? 'USD' : w.units[0]?.code || '');
  const put = (k: keyof typeof v, val: string) => set({ ...v, [k]: val });
  const cmd = useCommand<Obligation>(
    w.access.data?.user_id,
    (created) => router.push(obHref(org) + '/' + created.id),
    () => w.catalog.reload(),
  );
  function submit(e: React.FormEvent) {
    e.preventDefault();
    fail('');
    try {
      const c = w.units.find((c) => c.code === currency);
      if (!c) throw Error('Choose an enabled currency.');
      positiveMinor(v.total_amount, c.minor_units);
      if (!v.counterparty.trim()) throw Error('Enter a counterparty.');
      if (v.issued_on && v.due_on && v.due_on < v.issued_on)
        throw Error('Due date cannot precede issue date.');
      cmd.open({
        title: 'Review commitment',
        method: 'POST',
        url: obPath(org),
        body: {
          direction: v.direction,
          currency,
          counterparty: v.counterparty.trim(),
          total_amount: v.total_amount,
          issued_on: v.issued_on || null,
          due_on: v.due_on || null,
          description: v.description.trim(),
        },
        summary: [
          ['Direction', v.direction],
          ['Counterparty', v.counterparty.trim()],
          ['Original face', money(v.total_amount, currency, w.units)],
          ['Issued', v.issued_on || 'Not specified'],
          ['Due', v.due_on || 'Not specified'],
          ['Description', v.description.trim() || 'None'],
        ],
      });
    } catch (e) {
      fail((e as Error).message);
    }
  }
  return (
    <AppShell orgId={org}>
      <main className="page finance ob-page">
        <Cap
          org={org}
          title="Record commitment"
          sub="A receivable is owed to you. A payable is owed by you. Neither moves cash."
        />
        <ObBack org={org} />
        <Msg message={w.access.err || w.catalog.err || err || cmd.err} />
        {!w.access.data && !w.access.err ? (
          <Busy />
        ) : w.access.data && !w.write ? (
          <Denied />
        ) : (
          w.write && (
            <form className="card ob-form" onSubmit={submit}>
              <h2>Commitment details</h2>
              <div className="fin-two">
                <Selector
                  label="Direction"
                  value={v.direction}
                  onChange={(x) => put('direction', x)}
                >
                  <option value="receivable">Receivable</option>
                  <option value="payable">Payable</option>
                </Selector>
                <Selector
                  label="Currency"
                  value={currency}
                  onChange={(x) => put('currency', x)}
                >
                  {w.units.map((c) => (
                    <option key={c.code}>{c.code}</option>
                  ))}
                </Selector>
              </div>
              <Field
                id="ob-name"
                label="Counterparty"
                value={v.counterparty}
                required
                maxLength={160}
                onChange={(e) => put('counterparty', e.target.value)}
              />
              <Field
                id="ob-face"
                label="Face amount"
                inputMode="decimal"
                value={v.total_amount}
                required
                onChange={(e) => put('total_amount', e.target.value)}
              />
              <div className="fin-two">
                <Field
                  id="ob-issued"
                  type="date"
                  label="Issue date (optional)"
                  value={v.issued_on}
                  onChange={(e) => put('issued_on', e.target.value)}
                />
                <Field
                  id="ob-due"
                  type="date"
                  label="Due date (optional)"
                  value={v.due_on}
                  min={v.issued_on || undefined}
                  onChange={(e) => put('due_on', e.target.value)}
                />
              </div>
              <Field
                id="ob-description"
                label="Description (optional)"
                maxLength={500}
                value={v.description}
                onChange={(e) => put('description', e.target.value)}
              />
              <p>
                Face, currency and direction are permanent. Correct an
                unallocated mistake by cancellation and a new commitment.
              </p>
              <Button type="submit" disabled={cmd.busy || !currency}>
                Review commitment
              </Button>
            </form>
          )
        )}
        {cmd.dialog}
      </main>
    </AppShell>
  );
}
