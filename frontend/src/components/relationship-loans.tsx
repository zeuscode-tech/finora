'use client';
import { useState } from 'react';
import Link from 'next/link';
import { useRouter } from 'next/navigation';
import { AppShell } from './app-shell';
import { Busy, Cap, Selector, Modal, Msg, useRole } from './finance-shared';
import { Button, Field } from './ui';
import { useResource, useMutation } from './txn-shared';
import { endpoint, href, mutate } from '@/lib/transactions';
import type { Loan } from '@/lib/relationships';
import type { List } from '@/lib/accounts';
import { minor } from '@/lib/transaction-money';

export function LoanRegister({ org }: { org: string }) {
  const role = useRole(org),
    m = useMutation(),
    router = useRouter(),
    [direction, filter] = useState('all'),
    [create, show] = useState(false),
    [name, n] = useState(''),
    [kind, k] = useState('borrowed'),
    [ccy, c] = useState('USD'),
    [value, v] = useState('0'),
    [date, d] = useState(''),
    [party, who] = useState('');
  const x = useResource<Loan[]>(
      endpoint(org) +
        '/loans' +
        (direction === 'all' ? '' : '?direction=' + direction),
      true,
    ),
    catalog = useResource<List>(endpoint(org) + '/accounts?limit=1');
  const units = catalog.data?.meta.currencies.find(
    (p) => p.code === ccy,
  )?.minor_units;
  let valid = true;
  try {
    valid = units !== undefined && minor(value, units) >= 0n;
  } catch {
    valid = false;
  }
  return (
    <AppShell orgId={org}>
      <main className="page finance">
        <Cap
          org={org}
          title="Loans"
          sub="Track borrowed principal and money lent. Opening principal is a debt stock, not a cash posting."
        >
          {role.write && (
            <Button onClick={() => show(true)}>Create loan</Button>
          )}
        </Cap>
        <Msg message={role.error || x.err || catalog.err} />
        {x.err && <Button onClick={x.reload}>Retry register</Button>}
        {role.role === 'viewer' && <p>Read-only workspace access</p>}
        <section className="card">
          <h2>Loan register</h2>
          <Selector
            label="Filter loan direction"
            value={direction}
            onChange={filter}
          >
            <option value="all">All directions</option>
            <option value="borrowed">Borrowed</option>
            <option value="lent">Lent</option>
          </Selector>
          {!x.data && !x.err && <Busy />}
          {x.data?.length === 0 && <p>No loans match this view.</p>}
          {x.data?.map((l) => (
            <article className="rel-entry" key={l.id}>
              <Link href={href(org) + '/loans/' + l.id}>{l.name}</Link>
              <p>
                {l.direction} · {l.status} · Outstanding:{' '}
                <strong>
                  {l.principal_outstanding} {l.currency}
                </strong>
              </p>
            </article>
          ))}
        </section>
        {create && (
          <Modal title="New loan register" onClose={() => show(false)}>
            <form
              className="fin-form"
              onSubmit={(e) => {
                e.preventDefault();
                const body = {
                  name,
                  direction: kind,
                  currency: ccy,
                  opening_principal: value,
                  opening_date: date,
                  ...(party ? { counterparty: party } : {}),
                };
                void m.run(body, async (key) => {
                  const r = await mutate<Loan>(
                    endpoint(org) + '/loans',
                    body,
                    'POST',
                    key,
                  );
                  router.push(href(org) + '/loans/' + r.id);
                });
              }}
            >
              <Field
                id="loan-name"
                label="Loan name"
                required
                maxLength={160}
                value={name}
                onChange={(e) => n(e.target.value)}
              />
              <Selector label="Direction" value={kind} onChange={k}>
                <option value="borrowed">Borrowed</option>
                <option value="lent">Lent</option>
              </Selector>
              <Selector label="Loan currency" value={ccy} onChange={c}>
                {catalog.data?.meta.currencies.map((x) => (
                  <option key={x.code}>{x.code}</option>
                ))}
              </Selector>
              <Field
                id="loan-stock"
                label="Opening principal"
                value={value}
                inputMode="decimal"
                required
                onChange={(e) => v(e.target.value)}
              />
              <Field
                id="loan-date"
                label="Opening date"
                type="date"
                required
                value={date}
                onChange={(e) => d(e.target.value)}
              />
              <Field
                id="loan-party"
                label="Counterparty (optional)"
                maxLength={160}
                value={party}
                onChange={(e) => who(e.target.value)}
              />
              <p>
                Existing debt at the beginning of this date in the workspace
                timezone. No cash movement is created.
              </p>
              <Msg
                message={
                  m.err ||
                  (!valid
                    ? 'Enter nonnegative principal with valid currency precision.'
                    : '')
                }
              />
              <Button disabled={!valid || !name.trim() || !date || m.busy}>
                Save loan
              </Button>
            </form>
          </Modal>
        )}
      </main>
    </AppShell>
  );
}
export function LoanView({ org, id }: { org: string; id: string }) {
  const role = useRole(org),
    m = useMutation(),
    r = useResource<Loan>(endpoint(org) + '/loans/' + id),
    l = r.data,
    [op, edit] = useState(''),
    [name, n] = useState(''),
    [reason, why] = useState('');
  return (
    <AppShell orgId={org}>
      <main className="page finance">
        <Cap
          title={l?.name || 'Loan detail'}
          sub="Recorded principal, separate from interest and account cash."
          org={org}
        >
          <Link href={href(org) + '/loans'}>Loan register</Link>
        </Cap>
        <Msg message={role.error || r.err} />
        {r.err && <Button onClick={r.reload}>Retry loan</Button>}
        {!l && !r.err && <Busy />}
        {l && (
          <>
            <section className="card">
              <span className="eyebrow">
                {l.direction} · {l.status}
              </span>
              <h2>Outstanding principal</h2>
              <strong className="tx-total">
                {l.principal_outstanding} {l.currency}
              </strong>
              <p>
                Opening principal: {l.opening_principal} {l.currency} ·{' '}
                {l.opening_date} ({l.opening_timezone})
              </p>
              {l.counterparty && <p>Counterparty: {l.counterparty}</p>}
              {role.write && l.status === 'open' && (
                <div className="actions">
                  <Button
                    variant="secondary"
                    onClick={() => {
                      n(l.name);
                      why('');
                      edit('rename');
                    }}
                  >
                    Rename loan
                  </Button>
                  <Button
                    variant="secondary"
                    disabled={!/^0(?:\.0+)?$/.test(l.principal_outstanding)}
                    onClick={() => {
                      why('');
                      edit('close');
                    }}
                  >
                    Close loan
                  </Button>
                  <Link href={href(org) + '/transactions'}>
                    Associate principal on a movement
                  </Link>
                </div>
              )}
            </section>
            <section className="card">
              <h2>Principal movement history</h2>
              <p>
                Only currently linked principal components affect this total.
                Open a movement to inspect prior immutable revisions.
              </p>
              {!l.principal_history?.length && (
                <p>No verified principal events.</p>
              )}
              {l.principal_history?.map((e) => (
                <article
                  className="rel-entry"
                  key={e.transaction_id + ':' + e.component_no}
                >
                  <strong>
                    {e.amount} {l.currency}
                  </strong>{' '}
                  · {new Date(e.effective_at).toLocaleString()}
                  <p>
                    Principal after this instant: {e.principal_after_instant}{' '}
                    {l.currency}
                  </p>
                  <Link href={href(org) + '/transactions/' + e.transaction_id}>
                    Movement · revision {e.classification_revision}, component{' '}
                    {e.component_no}
                  </Link>
                </article>
              ))}
            </section>
            {op && (
              <Modal
                title={op === 'close' ? 'Confirm loan closure' : 'Rename loan'}
                onClose={() => edit('')}
              >
                {op === 'rename' && (
                  <Field
                    id="new-name"
                    label="New loan name"
                    value={name}
                    onChange={(e) => n(e.target.value)}
                  />
                )}
                <Field
                  id="loan-why"
                  label="Change reason"
                  value={reason}
                  onChange={(e) => why(e.target.value)}
                />
                <Msg message={m.err} />
                <Button
                  disabled={!reason.trim() || m.busy}
                  onClick={() => {
                    const body =
                      op === 'close'
                        ? { status: 'closed', reason }
                        : { name, reason };
                    void m.run(body, async (key) => {
                      await mutate(
                        endpoint(org) + '/loans/' + id,
                        body,
                        'PATCH',
                        key,
                        l.revision,
                      );
                      edit('');
                      r.reload();
                    });
                  }}
                >
                  Save change
                </Button>
              </Modal>
            )}
          </>
        )}
      </main>
    </AppShell>
  );
}
