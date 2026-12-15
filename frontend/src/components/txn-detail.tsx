'use client';
import { useState } from 'react';
import Link from 'next/link';
import { AppShell } from './app-shell';
import { Button, Field } from './ui';
import { Busy, Cap, display, Modal, Msg, useRole } from './finance-shared';
import { useResource, useMutation } from './txn-shared';
import {
  endpoint,
  href,
  label,
  mutate,
  type Detail,
  type Category,
} from '@/lib/transactions';
import type { Account } from '@/lib/accounts';
import {TxObligationLinks} from './obligation-settle';
import type {Payment} from '@/lib/obligations';
import { FxDetail } from './fx-detail';
import {sourceEffective} from '@/lib/banking';
import {ProviderSourceLink} from './banking/source-link';
import { TxClassify } from './txn-classification';
export function TxDetail({ org, id }: { org: string; id: string }) {
  const path = endpoint(org) + '/transactions/' + id,
    t = useResource<Detail>(path),
    cs = useResource<Category[]>(endpoint(org) + '/categories', true),
    as = useResource<Account[]>(endpoint(org) + '/accounts', true),
    role = useRole(org),
    m = useMutation();
  const [edit, editing] = useState(false),
    [open, show] = useState(false),
    [reason, why] = useState('');
  const x = t.data,
    a = as.data?.find((a) => a.id === x?.account_id),
    can =
      role.write &&
      a?.state === 'active' &&
      x?.status === 'posted' &&
      !x.reverses_id && !(x as Payment).obligation_protected;
  const done = () => {
    editing(false);
    t.reload();
    as.reload();
  };
  return (
    <AppShell orgId={org}>
      <main className="page finance">
        <Cap
          title="Transaction detail"
          sub="Original evidence, signed movement and classification changes."
          org={org}
        />
        <Link href={href(org) + '/transactions'}>← Transactions</Link>
        <Msg message={role.error || t.err || cs.err || as.err} />
        {t.err && (
          <Button variant="secondary" onClick={t.reload}>
            Reload transaction
          </Button>
        )}
        {!x && !t.err && <Busy />}
        {x && (
          <>
            <section className="card">
              <div className="between">
                <div>
                  <span className="eyebrow">
                    {x.status} · {x.classification_state}
                  </span>
                  <h2>{x.description}</h2>
                  {x.counterparty && <p>Counterparty: {x.counterparty}</p>}
                </div>
                <strong
                  className={
                    'tx-total ' + (x.amount.startsWith('-') ? 'tx-debit' : '')
                  }
                >
                  {display(x)}
                </strong>
              </div>
              <p>
                {x.source.provider_lineage?sourceEffective(x.effective_at,x.source.provider_lineage,x.source.type):new Date(x.effective_at).toLocaleString()} ·{' '}
                <Link href={href(org) + '/accounts/' + x.account_id}>
                  {a?.name || 'Financial account'}
                </Link>
              </p>
              {x.source.provider_lineage&&<p><ProviderSourceLink org={org} lineage={x.source.provider_lineage}/></p>}
              {x.source.import_lineage && <p><Link href={href(org)+'/imports/'+x.source.import_lineage.batch_id}>Statement source · {x.source.import_lineage.worksheet} row {x.source.import_lineage.row}</Link></p>}
              {x.unresolved_kinds.length > 0 && (
                <p>
                  Unverified relationships:{' '}
                  {x.unresolved_kinds.map(label).join(', ')}. Classification
                  alone is not verified.
                </p>
              )}
              {x.relationships.map((r) => (
                <p key={r.id}>
                  <Link href={href(org) + '/' + r.type + '#r-' + r.id}>
                    {label(r.type)} · {r.state} · revision {r.revision}
                  </Link>
                </p>
              ))}
              {x.history
                .at(-1)
                ?.allocations.filter((p) => p.loan_id)
                .map((p) => (
                  <p key={p.component_no}>
                    <Link href={href(org) + '/loans/' + p.loan_id}>
                      Verified loan · component {p.component_no}
                    </Link>
                  </p>
                ))}
              {x.reverses_id && (
                <p>
                  Compensates:{' '}
                  <Link href={href(org) + '/transactions/' + x.reverses_id}>
                    Original movement
                  </Link>
                </p>
              )}
              {x.compensation_id && (
                <p>
                  Reversed at {new Date(x.voided_at!).toLocaleString()}.{' '}
                  <Link href={href(org) + '/transactions/' + x.compensation_id}>
                    Compensating movement
                  </Link>
                </p>
              )}
              {a && (
                <p>
                  Recorded ledger: <strong>{display(a.ledger_balance)}</strong>.
                  Coverage not assessed.
                </p>
              )}
              {can && (
                <div className="actions">
                  <Button onClick={() => editing(true)}>
                    Edit classification
                  </Button>
                  {x.source.type==='manual' && <Button variant="secondary" onClick={() => show(true)}>
                    Void movement
                  </Button>}
                </div>
              )}
              {role.role === 'viewer' && <p>Read-only access</p>}
            </section>
            <TxObligationLinks org={org} t={x as Payment} reload={t.reload}/>
            <FxDetail org={org} t={x} write={role.write} reload={done}/>
            {edit && can && (
              <TxClassify
                org={org}
                t={x}
                categories={cs.data || []}
                done={done}
              />
            )}
            <section className="card">
              <h2>Source evidence</h2>
              <dl className="tx-evidence">
                <dt>Source</dt>
                <dd>
                  {x.source.type==='manual'?'Manual':x.source.type==='statement'?'Statement':x.source.type==='import_reversal'?'Statement reversal':x.source.type==='provider'?'Reviewed bank evidence':x.source.type==='provider_reversal'?'Reviewed bank correction':'Recorded source'} ·{' '}
                  {display({
                    amount: x.source.original_amount,
                    currency: x.source.currency,
                  })}
                </dd>
                <dt>First seen</dt>
                <dd>{new Date(x.source.first_seen_at).toLocaleString()}</dd>
                <dt>Permanent event ID</dt>
                <dd>
                  <code>{x.source.event_id}</code>
                </dd>
                <dt>Fingerprint</dt>
                <dd>
                  <code>{x.source.fingerprint}</code>
                </dd>
                <dt>Recorded by (user ID)</dt>
                <dd>{x.source.author_id}</dd>
              </dl>
            </section>
            <section className="card">
              <h2>Classification history</h2>
              {x.history
                .slice()
                .reverse()
                .map((h) => (
                  <article key={h.revision} className="tx-history">
                    <h3>Revision {h.revision}</h3>
                    <span>
                      {new Date(h.at).toLocaleString()} · {h.reason}
                    </span>
                    <ul>
                      {h.allocations.map((p) => (
                        <li key={p.component_no}>
                          {display({ amount: p.amount, currency: x.currency })}{' '}
                          · {label(p.kind)}
                          {p.loan_id && (
                            <>
                              {' '}
                              ·{' '}
                              <Link href={href(org) + '/loans/' + p.loan_id}>
                                Loan register
                              </Link>
                            </>
                          )}
                          {p.category_id
                            ? ' · ' +
                              (cs.data?.find((c) => c.id === p.category_id)
                                ?.name || p.category_id)
                            : ''}
                        </li>
                      ))}
                    </ul>
                  </article>
                ))}
            </section>
            {open && can && (
              <Modal title="Void this movement?" onClose={() => show(false)}>
                <p>
                  A new opposite movement will be posted now. The original stays
                  visible in historical balances.
                </p>
                <form
                  onSubmit={(e) => {
                    e.preventDefault();
                    void m.run({ reason }, async (key) => {
                      await mutate(
                        path + '/void',
                        { reason: reason.trim() },
                        'POST',
                        key,
                        x.revision,
                      );
                      show(false);
                      done();
                    });
                  }}
                >
                  <Field
                    label="Void reason"
                    id="void-reason"
                    required
                    maxLength={500}
                    value={reason}
                    onChange={(e) => why(e.target.value)}
                  />
                  <Msg message={m.err} />
                  <Button variant="danger" disabled={m.busy}>
                    Confirm compensation
                  </Button>
                </form>
              </Modal>
            )}
          </>
        )}
      </main>
    </AppShell>
  );
}
