'use client';
import Link from 'next/link';
import { useCallback, useEffect, useRef, useState } from 'react';
import { api } from '@/lib/api';
import {
  amountError,
  localInputNow,
  sendFinancial,
  type Account,
  type History,
  type Observation,
} from '@/lib/accounts';
import {bankInbox,uuid} from '@/lib/banking';
import { AccountChecks } from './reconciliation-register';
import { AppShell } from './app-shell';
import { Button, Field } from './ui';
import { Busy, Cap, display, Modal, Msg, pathFor, useRole } from './finance-shared';
export function FinanceDetail({ org, id }: { org: string; id: string }) {
  const url = pathFor(org) + '/' + id,
    { role, write, error: denied } = useRole(org),
    [acc, set] = useState<Account | null>(null),
    [history, h] = useState<History | null>(null),
    [cursor, cp] = useState(''),
    [version, refresh] = useState(0),
    [error, fail] = useState(''),
    [modal, open] = useState<'' | 'edit' | 'archive' | 'observe'>(''),
    [formErr, fe] = useState(''),
    [name, n] = useState(''),
    [amount, m] = useState(''),
    [when, t] = useState(''),
    [busy, b] = useState(false);
  const key = useRef(''),
    requestSig = useRef('');
  const reload = useCallback(() => refresh((v) => v + 1), []);
  useEffect(() => {
    let alive = true;
    Promise.all([
      api<Account>(url),
      api<History>(
        url +
          '/balance-snapshots?limit=20' +
          (cursor ? '&cursor=' + encodeURIComponent(cursor) : ''),
      ),
    ])
      .then(([a, s]) => {
        if (alive) {
          set(a);
          h(s);
          fail('');
        }
      })
      .catch((e) => {
        if (alive) {
          fail(e.message);
          set(null);
          h(null);
        }
      });
    return () => {
      alive = false;
    };
  }, [url, version, cursor]);
  function begin(action: 'edit' | 'archive' | 'observe') {
    if (!acc) return;
    n(acc.name);
    m('');
    t(localInputNow());
    key.current = '';
    requestSig.current = '';
    fe('');
    open(action);
  }
  async function save(e: React.FormEvent) {
    e.preventDefault();
    if (!acc || busy) return;
    fe('');
    b(true);
    try {
      if (modal === 'observe') {
        const units = acc.opening_balance.amount.split('.')[1]?.length ?? 0,
          problem = amountError(amount, units, acc.type !== 'cash');
        if (problem) throw Error(problem);
        const payload = { source_kind: 'manual', amount, as_of: new Date(when).toISOString() },
          sig = JSON.stringify(payload);
        if (sig !== requestSig.current) {
          requestSig.current = sig;
          key.current = crypto.randomUUID();
        }
        await sendFinancial(url + '/balance-snapshots', payload, 'POST', key.current);
        cp('');
      } else
        await sendFinancial<Account>(
          url,
          modal === 'archive' ? { state: 'archived' } : { name: name.trim() },
          'PATCH',
          String(acc.revision),
        );
      open('');
      reload();
    } catch (e) {
      fe((e as Error).message);
    } finally {
      b(false);
    }
  }
  const observed = (row: Observation) => (
    <li key={row.id}>
      <strong>{display(row)}</strong>
      <time dateTime={row.as_of}>{row.as_of}</time>
      <span>Manual observation{row.version ? ' · version ' + row.version : ''}</span>
    </li>
  );
  return (
    <AppShell orgId={org}>
      <main className="page finance">
        <Cap
          org={org}
          back
          title={acc?.name ?? 'Account details'}
          sub={
            acc
              ? acc.type +
                ' · ' +
                acc.currency +
                ' · ' +
                (acc.source_kind === 'statement'
                  ? (acc.provider_mapping ? 'Statement file import and mapped bank evidence' : 'Statement file import (no bank connection)')
                  : 'Manual entry')
              : 'Account information and recorded evidence'
          }
        >
          {acc && <><span className={'pill ' + acc.state}>{acc.state}</span><Link href={'/o/'+org+'/transactions?account_id='+acc.id}>Recorded account movements</Link></>}
        </Cap>
        <Msg message={denied || error} />
        {acc?.provider_mapping&&uuid.test(acc.provider_mapping.connection_id)&&<p><Link href={bankInbox(org,acc.provider_mapping.connection_id)+'?account_id='+encodeURIComponent(id)}>Review mapped bank evidence</Link></p>}
        {error && (
          <Button variant="secondary" onClick={reload}>
            Reload account
          </Button>
        )}
        {!error && !denied && !acc && <Busy />}
        {write && acc?.state === "active" && <p><Link href={"/o/"+org+"/imports/new?account_id="+id}>Import a statement</Link></p>}
        {acc && (
          <>
            <div className="stock-grid">
              <div className="stock">
                <small>Opening balance</small>
                <strong>{display(acc.opening_balance)}</strong>
                <span>Effective {acc.opening_on}</span>
              </div>
              <div className="stock">
                <small>Latest observed balance</small>
                <strong>
                  {acc.observed_balance ? display(acc.observed_balance) : 'Not recorded'}
                </strong>
                <span>
                  {acc.observed_balance
                    ? new Date(acc.observed_balance.as_of).toLocaleString()
                    : 'Independent evidence'}
                </span>
              </div>
              <div className="stock">
                <small>Calculated ledger balance</small>
                <strong data-testid="recorded-ledger">{display(acc.ledger_balance)}</strong>
                <span>Recorded movements only · coverage not assessed</span>
                <small>
                  Inflows {acc.ledger_balance.inflows} · Outflows {acc.ledger_balance.outflows} ·
                  Net {acc.ledger_balance.net}
                </small>
              </div>
            </div>
            <section className="card">
              <h2>Reconciliation</h2>
              <AccountChecks org={org} account={acc} write={write} />
              {role === 'viewer' && <span className="pill">Read-only access</span>}
              {acc.state === 'archived' && (
                <p>Archived accounts keep their history and cannot be modified.</p>
              )}
              {write && acc.state === 'active' && (
                <div className="actions">
                  <Button variant="secondary" onClick={() => begin('edit')}>
                    Edit account
                  </Button>
                  <Button variant="danger" onClick={() => begin('archive')}>
                    Archive account
                  </Button>
                </div>
              )}
            </section>
            <section className="card">
              <div className="between">
                <h2>Balance observations</h2>
                {write && acc.state === 'active' && (
                  <Button onClick={() => begin('observe')}>Record observation</Button>
                )}
              </div>
              {history?.items.length ? (
                <ul className="observations">{history.items.map(observed)}</ul>
              ) : (
                <p className="muted">No observations recorded yet.</p>
              )}
              <div className="actions">
                {cursor && (
                  <Button variant="secondary" onClick={() => cp('')}>
                    Latest observations
                  </Button>
                )}
                {history?.meta.next_cursor && (
                  <Button variant="secondary" onClick={() => cp(history.meta.next_cursor!)}>
                    Older observations
                  </Button>
                )}
              </div>
            </section>
          </>
        )}
        {modal && acc && (
          <Modal
            title={
              modal === 'archive'
                ? 'Archive this account?'
                : modal === 'edit'
                  ? 'Edit account name'
                  : 'Record observed balance'
            }
            onClose={() => {
              if (!busy) open('');
            }}
          >
            <form className="stack" onSubmit={save}>
              {modal === 'edit' ? (
                <Field
                  id="newname"
                  label="Account name"
                  required
                  maxLength={160}
                  value={name}
                  onChange={(e) => n(e.target.value)}
                />
              ) : modal === 'archive' ? (
                <p>
                  The account and its financial evidence are retained. New observations will be
                  blocked.
                </p>
              ) : (
                <>
                  <Field
                    id="obs"
                    label={'Observed amount (' + acc.currency + ')'}
                    required
                    inputMode="decimal"
                    value={amount}
                    onChange={(e) => m(e.target.value)}
                  />
                  <Field
                    id="time"
                    label="Observed at (your local time)"
                    required
                    type="datetime-local"
                    max={localInputNow()}
                    value={when}
                    onChange={(e) => t(e.target.value)}
                  />
                  <p className="muted">
                    Record what you observed, not an adjustment to the ledger.
                  </p>
                </>
              )}
              <Msg message={formErr} />
              <Button variant={modal === 'archive' ? 'danger' : 'primary'} disabled={busy}>
                {modal === 'archive'
                  ? 'Confirm archive'
                  : modal === 'edit'
                    ? 'Save name'
                    : 'Save observation'}
              </Button>
            </form>
          </Modal>
        )}
      </main>
    </AppShell>
  );
}
