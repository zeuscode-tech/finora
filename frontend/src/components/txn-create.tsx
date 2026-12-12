'use client';
import { useState } from 'react';
import Link from 'next/link';
import { useRouter } from 'next/navigation';
import { AppShell } from './app-shell';
import { Button, Field } from './ui';
import { Busy, Cap, display, Msg, Selector, useRole } from './finance-shared';
import type { Account } from '@/lib/accounts';
import { localInputNow } from '@/lib/accounts';
import { endpoint, href, mutate, type Detail } from '@/lib/transactions';
import { minor } from '@/lib/transaction-money';
import { useResource, useMutation } from './txn-shared';
export function TxCreate({ org }: { org: string }) {
  const role = useRole(org),
    router = useRouter(),
    res = useResource<Account[]>(endpoint(org) + '/accounts?state=active', true),
    m = useMutation();
  const [id, pick] = useState(''),
    [dir, direction] = useState('inflow'),
    [value, amount] = useState(''),
    [when, date] = useState(localInputNow),
    [desc, describe] = useState(''),
    [party, setParty] = useState(''),
    [err, fail] = useState(''),
    [review, check] = useState(false);
  const a = res.data?.find((x) => x.id === id),
    signed = (dir === 'outflow' ? '-' : '') + value;
  const validate = () => {
    try {
      if (!a || !desc.trim() || !when) throw Error('Select an account, date and description.');
      if (
        value.startsWith('-') ||
        minor(value, a.opening_balance.amount.split('.')[1]?.length || 0) <= 0n
      )
        throw Error('Enter a positive magnitude and choose the direction.');
      fail('');
      return true;
    } catch (e) {
      fail((e as Error).message);
      return false;
    }
  };
  const send = () => {
    if (!validate() || !a) return;
    const body = {
      account_id: a.id,
      amount: signed,
      currency: a.currency,
      effective_at: new Date(when).toISOString(),
      description: desc.trim(),
      ...(party.trim() ? { counterparty: party.trim() } : {}),
    };
    void m.run(body, async (key) => {
      const t = await mutate<Detail>(
        endpoint(org) + '/transactions',
        { ...body, event_id: key },
        'POST',
        key,
      );
      router.push(href(org) + '/transactions/' + t.id);
    });
  };
  return (
    <AppShell orgId={org}>
      <main className="page finance">
        <Cap
          title="Add transaction"
          sub="Record a manual movement. Inflow does not automatically mean revenue."
          org={org}
        />
        <Link href={href(org) + '/transactions'}>← Transactions</Link>
        <Msg message={role.error || res.err || m.err || err} />
        {role.error || res.err ? null : !role.role || !res.data ? (
          <Busy />
        ) : !role.write ? (
          <p className="card">Read-only access. An Owner or Editor can add a movement.</p>
        ) : !res.data.length ? (
          <section className="card">
            <h2>No active accounts</h2>
            <Link href={href(org) + '/accounts'}>Open financial accounts</Link>
          </section>
        ) : (
          <form
            className="card fin-form"
            onSubmit={(e) => {
              e.preventDefault();
              if (review) send();
              else if (validate()) check(true);
            }}
          >
            {!review ? (
              <>
                <Selector label="Financial account" value={id} onChange={pick}>
                  <option value="">Choose an account</option>
                  {res.data.map((a) => (
                    <option key={a.id} value={a.id}>
                      {a.name} · {a.currency}
                    </option>
                  ))}
                </Selector>
                <Selector label="Direction" value={dir} onChange={direction}>
                  <option value="inflow">Inflow (+)</option>
                  <option value="outflow">Outflow (−)</option>
                </Selector>
                <Field
                  label={'Amount' + (a ? ' (' + a.currency + ')' : '')}
                  id="tx-amount"
                  inputMode="decimal"
                  required
                  value={value}
                  onChange={(e) => amount(e.target.value)}
                />
                <Field
                  label="Effective local time"
                  id="tx-time"
                  type="datetime-local"
                  required
                  value={when}
                  onChange={(e) => date(e.target.value)}
                />
                <Field
                  id="tx-description"
                  label="Description"
                  maxLength={500}
                  required
                  value={desc}
                  onChange={(e) => describe(e.target.value)}
                />
                <Field
                  id="tx-counterparty"
                  label="Counterparty (optional)"
                  maxLength={160}
                  value={party}
                  onChange={(e) => setParty(e.target.value)}
                />
                <Button>Review movement</Button>
              </>
            ) : (
              <>
                <h2>Review signed movement</h2>
                <strong className="metric">
                  {a && display({ amount: signed, currency: a.currency })}
                </strong>
                <p>
                  {desc}
                  {party.trim() ? ' · ' + party.trim() : ''} · {a?.name} ·{' '}
                  {new Date(when).toLocaleString()}
                </p>
                <p>Recorded immediately as posted and unclassified.</p>
                <div className="actions">
                  <Button
                    type="button"
                    variant="secondary"
                    disabled={m.busy}
                    onClick={() => check(false)}
                  >
                    Back to editing
                  </Button>
                  <Button disabled={m.busy}>Post movement</Button>
                </div>
              </>
            )}
          </form>
        )}
      </main>
    </AppShell>
  );
}
