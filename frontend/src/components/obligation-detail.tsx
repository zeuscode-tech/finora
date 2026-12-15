'use client';
import { useState } from 'react';
import Link from 'next/link';
import {ProviderSourceLink} from './banking/source-link';
import { api } from '@/lib/api';
import type { Currencies } from '@/lib/accounts';
import { href } from '@/lib/transactions';
import {
  human,
  type Obligation,
  type Settlement,
  type Review,
} from '@/lib/obligations';
import {
  useWorkspace,
  useCommand,
  Grid,
  obPath,
  obHref,
  ObBack,
  money,
  Denied,
} from './obligation-shared';
import { SelectPayment, ReleaseForm } from './obligation-settle';
import { AppShell } from './app-shell';
import { Cap, Busy, Msg } from './finance-shared';
import { Button, Field } from './ui';
import { useResource } from './txn-shared';
export function ObligationDetail({
  org,
  id,
  cutoff = '',
}: {
  org: string;
  id: string;
  cutoff?: string;
}) {
  const w = useWorkspace(org),
    url = obPath(org) + '/' + id,
    r = useResource<Obligation>(
      url + '?history_limit=15' + (cutoff ? '&' + cutoff : ''),
    ),
    [notice, setNotice] = useState('');
  const cmd = useCommand<
    Obligation | { obligation: Obligation; settlement: Settlement }
  >(
    w.access.data?.user_id,
    () => {
      setNotice('Change confirmed by the server. Cash was not changed.');
      r.reload();
    },
    () => {
      setNotice('');
      r.reload();
      w.access.reload();
    },
  );
  return (
    <AppShell orgId={org}>
      <main className="page finance ob-page">
        <Cap
          org={org}
          title="Obligation detail"
          sub="Original commitment, payment allocations and dated changes."
        />
        <ObBack org={org} />
        <Msg message={w.access.err || w.catalog.err || r.err || cmd.err} />
        {notice && (
          <p role="status" className="alert">
            {notice}
          </p>
        )}
        {cutoff && (
          <p role="status" className="alert">
            Historical view: actions are disabled.{' '}
            <Link href={obHref(org) + '/' + id}>Open current record</Link>
          </p>
        )}
        {w.access.data?.role === 'viewer' && <Denied />}
        {r.err ? (
          <Button onClick={r.reload}>Reload commitment</Button>
        ) : !r.data ? (
          <Busy />
        ) : (
          <Contents
            key={r.data.id + ':' + r.data.revision + ':' + r.data.known_at}
            org={org}
            x={r.data}
            live={w.write && !cutoff}
            catalog={w.units}
            review={cmd.open}
            cutoff={cutoff}
          />
        )}
        {cmd.dialog}
      </main>
    </AppShell>
  );
}
type P = {
  org: string;
  x: Obligation;
  live: boolean;
  catalog: Currencies;
  review: (r: Review) => void;
  cutoff: string;
};
function Contents({ org, x, live, catalog, review, cutoff }: P) {
  const [mode, show] = useState<'' | 'attach' | 'cancel' | 'due'>(''),
    [due, change] = useState(x.due_on || ''),
    [reason, why] = useState(''),
    [err, fail] = useState('');
  const isAllocated =
      x.status === 'partially_settled' || x.status === 'settled',
    active = x.status !== 'cancelled';
  const procedure = (m: typeof mode) => {
    why('');
    fail('');
    change(x.due_on || '');
    show(mode === m ? '' : m);
  };
  function correct(e: React.FormEvent) {
    e.preventDefault();
    fail('');
    if (!reason.trim()) {
      fail('Enter the reason.');
      return;
    }
    if (mode === 'due' && due && x.issued_on && due < x.issued_on) {
      fail('Due date cannot precede issue date.');
      return;
    }
    if (mode === 'due' && (due || null) === x.due_on) {
      fail('Choose a different due date or clear the existing one.');
      return;
    }
    const cancel = mode === 'cancel';
    review({
      title: cancel ? 'Review cancellation' : 'Review due-date change',
      method: 'PATCH',
      url: obPath(org) + '/' + x.id,
      revision: x.revision,
      body: cancel
        ? { status: 'cancelled', reason: reason.trim() }
        : { due_on: due || null, reason: reason.trim() },
      summary: [
        ['Counterparty', x.counterparty],
        ['Face', money(x.total_amount, x.currency, catalog)],
        [
          'Change',
          cancel
            ? 'Cancel unallocated commitment; it is not paid.'
            : (x.due_on || 'Not specified') + ' → ' + (due || 'Not specified'),
        ],
        ['Reason', reason.trim()],
      ],
    });
  }
  return (
    <>
      <section className="card">
        <span className="eyebrow">
          {x.direction} · {human(x.status)}
          {x.overdue ? ' · overdue' : ''}
        </span>
        <h2>{x.counterparty}</h2>
        {x.description && <p>{x.description}</p>}
        <Grid
          items={[
            ['Original face', money(x.total_amount, x.currency, catalog)],
            [
              'Settled by allocations',
              money(x.settled_amount, x.currency, catalog),
            ],
            ['Outstanding', money(x.outstanding_amount, x.currency, catalog)],
            ['Issued', x.issued_on || 'Not specified'],
            ['Due', x.due_on || 'Not specified'],
            ['Revision', String(x.revision)],
          ]}
        />
        {!active && (
          <p role="status">
            Cancelled, not paid. The original face remains inspectable and is
            excluded from active due totals.
          </p>
        )}
        {live && active && (
          <div className="actions">
            {x.status !== 'settled' && (
              <Button onClick={() => procedure('attach')}>
                Allocate existing payment
              </Button>
            )}
            <Button variant="secondary" onClick={() => procedure('due')}>
              Change due date
            </Button>
            {!isAllocated ? (
              <Button variant="secondary" onClick={() => procedure('cancel')}>
                Cancel commitment
              </Button>
            ) : (
              <p>
                To cancel,{' '}
                <a href="#settlements">release all active allocations</a> first.
              </p>
            )}
          </div>
        )}
      </section>
      {live && mode === 'attach' && (
        <SelectPayment org={org} x={x} catalog={catalog} review={review} />
      )}
      {live && (mode === 'due' || mode === 'cancel') && (
        <form className="card ob-form" onSubmit={correct}>
          <h2>{mode === 'due' ? 'Change due date' : 'Cancel commitment'}</h2>
          {mode === 'due' && (
            <Field
              id="ob-next-due"
              label="New due date (blank removes it)"
              type="date"
              min={x.issued_on || undefined}
              value={due}
              onChange={(e) => change(e.target.value)}
            />
          )}
          <Field
            id="ob-correction"
            label="Reason"
            maxLength={500}
            required
            value={reason}
            onChange={(e) => why(e.target.value)}
          />
          <Msg message={err} />
          <Button type="submit" disabled={!reason.trim()}>
            {mode === 'due' ? 'Review due-date change' : 'Review cancellation'}
          </Button>
        </form>
      )}
      <History
        org={org}
        x={x}
        live={live}
        catalog={catalog}
        review={review}
        cutoff={cutoff}
      />
    </>
  );
}
function History({ org, x, live, catalog, review, cutoff }: P) {
  const [links, setLinks] = useState(x.settlements),
    [events, setEvents] = useState(x.history),
    [next, setNext] = useState(x.history_meta?.next_cursor || ''),
    [pending, wait] = useState(false),
    [err, fail] = useState(''),
    [release, selectRelease] = useState('');
  async function older() {
    if (!next || pending) return;
    wait(true);
    fail('');
    try {
      const args = new URLSearchParams(cutoff);
      args.set('history_cursor', next);
      args.set('history_limit', '15');
      const p = await api<Obligation>(obPath(org) + '/' + x.id + '?' + args);
      if (
        p.known_at !== x.known_at ||
        p.as_of !== x.as_of ||
        p.revision !== x.revision
      )
        throw Error(
          'History changed. Reload this commitment before continuing.',
        );
      setLinks((before) =>
        Array.from(
          new Map([...before, ...p.settlements].map((l) => [l.id, l])).values(),
        ),
      );
      setEvents((before) =>
        Array.from(
          new Map(
            [...before, ...p.history].map((h) => [h.revision, h]),
          ).values(),
        ),
      );
      setNext(p.history_meta?.next_cursor || '');
    } catch (e) {
      fail((e as Error).message);
    } finally {
      wait(false);
    }
  }
  return (
    <>
      <section className="card" id="settlements">
        <h2>Settlement history</h2>
        {!links.length ? (
          <p>
            {next
              ? 'No allocations on this page. Check earlier history.'
              : 'No settlement allocations.'}
          </p>
        ) : (
          links.map((s) => (
            <article className="ob-event" key={s.id}>
              <h3>
                {s.state === 'released'
                  ? 'Released allocation'
                  : 'Active allocation'}{' '}
                ·{' '}
                {money(
                  s.amount_obligation_currency,
                  s.obligation_currency,
                  catalog,
                )}
              </h3>
              <p>
                <Link href={href(org) + '/transactions/' + s.transaction_id}>
                  Source transaction
                </Link>{' '}
                ·{' '}
                <Link href={href(org) + '/accounts/' + s.account_id}>
                  Source account
                </Link>
                {s.source?.provider_lineage&&<> · <ProviderSourceLink org={org} lineage={s.source.provider_lineage}/></>}
                {s.source?.import_lineage && (
                  <>
                    {' '}
                    ·{' '}
                    <Link
                      href={
                        href(org) +
                        '/imports/' +
                        s.source.import_lineage.batch_id
                      }
                    >
                      Statement source · {s.source.import_lineage.worksheet} row{' '}
                      {s.source.import_lineage.row}
                    </Link>
                  </>
                )}
              </p>
              <Grid
                items={[
                  [
                    'Native allocation',
                    money(s.amount_native, s.native_currency, catalog),
                  ],
                  [
                    'Component capacity at this view',
                    money(
                      s.component_available_native,
                      s.native_currency,
                      catalog,
                    ),
                  ],
                  [
                    'Payment business date',
                    s.business_date + ' · ' + s.business_timezone,
                  ],
                  [
                    'Classification',
                    'r' +
                      s.classification_revision +
                      ' · component ' +
                      s.classification_component_no +
                      ' · ' +
                      human(s.classification_kind),
                  ],
                  [
                    'Frozen reporting FX',
                    s.valuation.kind +
                      ' · r' +
                      s.valuation_revision +
                      (s.valuation.base_amount === null
                        ? ' · unavailable, not zero'
                        : ' · ' +
                          money(
                            s.valuation.base_amount,
                            s.valuation.base_currency,
                            catalog,
                          )),
                  ],
                  ['Recorded at', s.created_at],
                  ['Recorded by', s.author_id],
                  ...(s.actual_rate
                    ? ([
                        [
                          'Directed actual rate',
                          s.actual_rate +
                            ' ' +
                            s.obligation_currency +
                            ' per 1 ' +
                            s.native_currency,
                        ],
                        [
                          'Execution evidence',
                          [
                            s.execution_on,
                            s.execution_reference,
                            s.execution_reason,
                          ]
                            .filter(Boolean)
                            .join(' · '),
                        ],
                      ] as [string, string][])
                    : []),
                  ...(s.state === 'released'
                    ? ([
                        ['Released at', s.released_at || 'Not supplied'],
                        ['Released by', s.released_by || 'Not supplied'],
                        ['Release reason', s.release_reason || 'Not supplied'],
                      ] as [string, string][])
                    : []),
                ]}
              />
              {live && s.state === 'active' && (
                <>
                  {release === s.id ? (
                    <ReleaseForm
                      org={org}
                      x={x}
                      catalog={catalog}
                      review={review}
                      s={s}
                    />
                  ) : (
                    <Button
                      variant="secondary"
                      onClick={() => selectRelease(s.id)}
                    >
                      Release allocation
                    </Button>
                  )}
                </>
              )}
            </article>
          ))
        )}
      </section>
      <section className="card">
        <h2>Dated changes</h2>
        <p>
          Effective business date and recorded time are distinct. As of{' '}
          {x.as_of}, known at {x.known_at}.
        </p>
        {events.map((h) => (
          <article className="ob-event" key={h.revision}>
            <strong>
              {human(h.kind)} · revision {h.revision}
            </strong>
            <p>
              Effective {h.effective_on} · recorded {h.recorded_at} · actor{' '}
              {h.author_id}
            </p>
            {h.reason && <p>{h.reason}</p>}
            {h.reviewed_classification_revision != null && (
              <p>
                Reviewed source class r{h.reviewed_classification_revision} · FX{' '}
                {h.reviewed_valuation_revision ?? 'none'}
              </p>
            )}
          </article>
        ))}
        <Msg message={err} />
        {next && (
          <Button disabled={pending} variant="secondary" onClick={older}>
            {pending ? 'Loading history…' : 'Show earlier history'}
          </Button>
        )}
      </section>
    </>
  );
}
