'use client';
import { useEffect, useRef, useState } from 'react';
import { useRouter } from 'next/navigation';
import {bankConnection,uuid} from '@/lib/banking';
import { api, type Organization } from '@/lib/api';
import {
  amountError,
  sendFinancial,
  type Account,
  type List,
  type Currencies,
} from '@/lib/accounts';
import { AppShell } from './app-shell';
import { Alert, Button, Field } from './ui';
import { Cap, display, hrefFor, Msg, pathFor, Selector, Busy, useRole } from './finance-shared';
export function FinanceCreate({ org, fromConnection }: { org: string; fromConnection?:string }) {
  const router = useRouter(),
    { role, error: denied, write } = useRole(org),
    [currencies, catalog] = useState<Currencies>([]),
    [name, n] = useState(''),
    [kind, k] = useState('bank'),
    [currency, c] = useState('USD'),
    [source, s] = useState('manual'),
    [day, d] = useState(''),
    [amount, a] = useState(''),
    [review, r] = useState(false),
    [busy, b] = useState(false),
    [err, fail] = useState('');
  const key = useRef(''),
    signature = useRef('');
  const [lastOpening, latestDay] = useState('');
  useEffect(() => {
    let alive = true;
    Promise.all([api<List>(pathFor(org) + '?limit=1'), api<Organization>('/organizations/' + org)])
      .then(([x, workspace]) => {
        if (alive) {
          latestDay(
            new Intl.DateTimeFormat('sv-SE', {
              timeZone: workspace.timezone,
              year: 'numeric',
              month: '2-digit',
              day: '2-digit',
            }).format(new Date()),
          );
          catalog(x.meta.currencies);
          if (!x.meta.currencies.some((v) => v.code === 'USD')) c(x.meta.currencies[0]?.code ?? '');
        }
      })
      .catch((e) => {
        if (alive) fail(e.message);
      });
    return () => {
      alive = false;
    };
  }, [org]);
  const units = currencies.find((x) => x.code === currency)?.minor_units;
  async function submit(e: React.FormEvent) {
    e.preventDefault();
    if (busy) return;
    fail('');
    const problem =
      units === undefined
        ? 'Choose an enabled currency.'
        : amountError(amount, units, kind !== 'cash');
    if (problem) {
      fail(problem);
      return;
    }
    const payload = {
      name: name.trim(),
      type: kind,
      currency,
      source_kind: source,
      opening_on: day,
      opening_balance: amount,
    };
    if (!review) {
      const next = JSON.stringify(payload);
      if (next !== signature.current) {
        signature.current = next;
        key.current = crypto.randomUUID();
      }
      r(true);
      return;
    }
    b(true);
    try {
      const x = await sendFinancial<Account>(pathFor(org), payload, 'POST', key.current);
      router.push(fromConnection&&uuid.test(fromConnection)?bankConnection(org,fromConnection):hrefFor(org) + '/' + x.id);
    } catch (e) {
      fail((e as Error).message);
      b(false);
    }
  }
  return (
    <AppShell orgId={org}>
      <main className="page finance">
        <Cap
          org={org}
          back
          title={review ? 'Review account' : 'Add financial account'}
          sub="Record where money is held. The opening balance is not revenue."
        />
        <Msg message={denied || err} />
        {fromConnection&&<p className="alert">Record the opening from your reviewed historical evidence. A returned bank balance is not an opening. Creating an account does not map it; choose the account explicitly when you return.</p>}
        {!role && !denied ? (
          <Busy />
        ) : role && !write ? (
          <Alert>Read-only access. Only an Owner or Editor can create accounts.</Alert>
        ) : (
          write && (
            <form className="card fin-form stack" onSubmit={submit}>
              {review ? (
                <>
                  <h2>{name}</h2>
                  <dl className="facts">
                    <dt>Type / source</dt>
                    <dd>
                      {kind} / {source}
                    </dd>
                    <dt>Opening date</dt>
                    <dd>{day}</dd>
                    <dt>Opening balance</dt>
                    <dd>{display({ currency, amount })}</dd>
                  </dl>
                  <p>Currency and opening evidence cannot be changed after creation.</p>
                  <div className="actions">
                    <Button
                      type="button"
                      variant="secondary"
                      disabled={busy}
                      onClick={() => r(false)}
                    >
                      Back to edit
                    </Button>
                    <Button disabled={busy}>Create account</Button>
                  </div>
                </>
              ) : (
                <>
                  <Field
                    label="Account name"
                    id="fname"
                    required
                    maxLength={160}
                    value={name}
                    onChange={(e) => n(e.target.value)}
                  />
                  <div className="fin-two">
                    <Selector label="Account type" value={kind} onChange={k}>
                      <option value="bank">Bank</option>
                      <option value="cash">Cash</option>
                      <option value="processor">Payment processor</option>
                    </Selector>
                    <Selector label="Account currency" value={currency} onChange={c}>
                      {currencies.map((v) => (
                        <option key={v.code}>{v.code}</option>
                      ))}
                    </Selector>
                  </div>
                  <div className="fin-two">
                    <Field
                      label="Opening date"
                      id="fday"
                      required
                      type="date"
                      value={day}
                      max={lastOpening || undefined}
                      onChange={(e) => d(e.target.value)}
                    />
                    <Field
                      label="Opening balance"
                      id="famount"
                      required
                      inputMode="decimal"
                      autoComplete="off"
                      value={amount}
                      onChange={(e) => a(e.target.value)}
                    />
                  </div>
                  <Selector label="Data source" value={source} onChange={s}>
                    <option value="manual">Manual entry</option>
                    <option value="statement">Statement file import</option>
                  </Selector>
                  {source === 'statement' && (
                    <Alert>
                      This saves the account only. Upload a file from the account after creation. No bank is
                      connected.
                    </Alert>
                  )}
                  <Button disabled={units === undefined}>Review account</Button>
                </>
              )}
            </form>
          )
        )}
      </main>
    </AppShell>
  );
}
