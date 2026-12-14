'use client';
import { useState } from 'react';
import { api } from '@/lib/api';
import { DependencyList } from './obligation-dependencies';
import Link from 'next/link';
import { Button, Field } from './ui';
import { Busy, Msg, Selector } from './finance-shared';
import { useResource } from './txn-shared';
import { Grid, money, obPath } from './obligation-shared';
import type { Account, Currencies } from '@/lib/accounts';
import { endpoint, href, type Page, type Tx } from '@/lib/transactions';
import type {
  Obligation,
  Review,
  Payment,
  Settlement,
  PaymentComponent,
} from '@/lib/obligations';
import { human, permitted } from '@/lib/obligations';
import { positiveMinor, withinCapacity } from '@/lib/obligation-money';
import { previewFx } from '@/lib/fx';
type Base = {
  org: string;
  x: Obligation;
  catalog: Currencies;
  review: (r: Review) => void;
};
export function SelectPayment({ org, x, catalog, review }: Base) {
  const [kind, setKind] = useState(
      x.direction === 'receivable' ? 'operating_revenue' : 'operating_expense',
    ),
    [cursor, next] = useState(''),
    [id, select] = useState('');
  const list = useResource<Page<Tx>>(
    endpoint(org) +
      '/transactions?' +
      new URLSearchParams({
        kind,
        status: 'posted',
        limit: '25',
        ...(cursor ? { cursor } : {}),
      }),
  );
  const accounts = useResource<Account[]>(endpoint(org) + '/accounts', true);
  return (
    <section className="card ob-form">
      <h2>Allocate existing payment</h2>
      <p>
        Choose a posted movement, then review its current component and unused
        capacity. No new payment will be created.
      </p>
      {x.direction === 'payable' && (
        <Selector
          label="Payment classification"
          value={kind}
          onChange={(v) => {
            setKind(v);
            next('');
            select('');
          }}
        >
          <option value="operating_expense">Operating expense</option>
          <option value="asset_purchase">Asset purchase</option>
        </Selector>
      )}
      <Msg message={list.err || accounts.err} />
      {list.err && (
        <Button variant="secondary" onClick={list.reload}>
          Reload payments
        </Button>
      )}
      {!list.data && !list.err ? (
        <Busy />
      ) : (
        list.data && (
          <>
            <Selector label="Existing payment" value={id} onChange={select}>
              <option value="">Choose a payment</option>
              {list.data.items.map((t) => (
                <option key={t.id} value={t.id}>
                  {t.description} · {money(t.amount, t.currency, catalog)} ·{' '}
                  {accounts.data?.find((a) => a.id === t.account_id)?.name ||
                    'Account'}{' '}
                  · {t.effective_at}
                </option>
              ))}
            </Selector>
            {!list.data.items.length && (
              <p role="status">No posted payments in this classification.</p>
            )}
            <div className="actions">
              {cursor && (
                <Button
                  variant="secondary"
                  onClick={() => {
                    select('');
                    next('');
                  }}
                >
                  First payments
                </Button>
              )}
              {list.data.meta.next_cursor && (
                <Button
                  variant="secondary"
                  onClick={() => {
                    select('');
                    next(list.data!.meta.next_cursor!);
                  }}
                >
                  More payments
                </Button>
              )}
            </div>
          </>
        )
      )}
      {id && (
        <PaymentPicker
          key={id}
          org={org}
          x={x}
          catalog={catalog}
          id={id}
          accounts={accounts.data || []}
          review={review}
        />
      )}
    </section>
  );
}
function PaymentPicker(p: Base & { id: string; accounts: Account[] }) {
  const r = useResource<Payment>(endpoint(p.org) + '/transactions/' + p.id);
  if (r.err)
    return (
      <div>
        <Msg message={r.err} />
        <Button onClick={r.reload}>Reload source evidence</Button>
      </div>
    );
  if (!r.data) return <Busy />;
  return <Compose key={r.data.id + ':' + r.data.revision} {...p} t={r.data} />;
}
function Compose({
  org,
  x,
  catalog,
  review,
  t,
  accounts,
}: Base & { t: Payment; accounts: Account[] }) {
  const [no, pick] = useState(''),
    [native, amount] = useState(''),
    [target, targetAmount] = useState(''),
    [rate, rateSet] = useState(''),
    [reason, why] = useState(''),
    [ref, source] = useState(''),
    [date, on] = useState(''),
    [err, fail] = useState('');
  const components = t.settlement_components || [],
    c = components.find((c) => String(c.component_no) === no);
  const fx = t.valuation.current,
    day = t.valuation.business_date,
    nu = catalog.find((c) => c.code === t.currency)?.minor_units,
    ou = catalog.find((c) => c.code === x.currency)?.minor_units,
    cross = t.currency !== x.currency;
  const a = accounts.find((a) => a.id === t.account_id);
  const evidence = fx
    ? fx.kind === 'missing'
      ? 'Missing reporting FX (frozen), not zero; native settlement can still be valid.'
      : human(fx.kind) +
        ' · reporting ' +
        money(fx.base_amount, t.valuation.base_currency, catalog)
    : 'No frozen snapshot. Initialize through the transaction before reviewing an allocation.';
  let preview = '';
  if (cross && native && rate && ou !== undefined) {
    try {
      preview = previewFx(native, rate, ou, null).amount;
    } catch {
      /* shown on review */
    }
  }
  function choose(e: React.FormEvent) {
    e.preventDefault();
    fail('');
    try {
      if (
        !c ||
        !permitted(x.direction, c) ||
        !fx ||
        nu === undefined ||
        ou === undefined ||
        x.outstanding_amount === null
      )
        throw Error(
          'The current source has no eligible component and valuation pin for this commitment.',
        );
      if (x.issued_on && day < x.issued_on)
        throw Error('The existing payment precedes the explicit issue date.');
      withinCapacity(native, c.available_native, nu);
      const owed = cross ? target : native;
      withinCapacity(owed, x.outstanding_amount, ou);
      const extra: Record<string, string> = {};
      if (cross) {
        if (!reason.trim() || !ref.trim() || date !== day)
          throw Error(
            'Provide the actual execution reason, reference and the frozen payment business date.',
          );
        if (
          positiveMinor(previewFx(native, rate, ou, null).amount, ou) !==
          positiveMinor(owed, ou)
        )
          throw Error(
            'The reviewed obligation amount does not match the directed actual rate (half-even).',
          );
        Object.assign(extra, {
          actual_rate: rate,
          execution_reason: reason.trim(),
          execution_reference: ref.trim(),
          execution_on: date,
        });
      }
      review({
        title: 'Review settlement allocation',
        method: 'POST',
        url: obPath(org) + '/' + x.id + '/settlements',
        revision: x.revision,
        body: {
          transaction_id: t.id,
          classification_revision: c.classification_revision,
          classification_component_no: c.component_no,
          valuation_revision: fx.revision,
          amount_native: native,
          amount_obligation_currency: owed,
          ...extra,
        },
        summary: [
          ['Counterparty', x.counterparty],
          ['Existing payment', t.description],
          ['Account / business date', (a?.name || t.account_id) + ' · ' + day],
          ['Source (signed)', money(t.amount, t.currency, catalog)],
          [
            'Component',
            c.component_no +
              ' · ' +
              human(c.kind) +
              ' · class r' +
              c.classification_revision,
          ],
          ['Available', money(c.available_native, t.currency, catalog)],
          ['Payment allocation', money(native, t.currency, catalog)],
          ['Commitment allocation', money(owed, x.currency, catalog)],
          [
            'Currently outstanding',
            money(x.outstanding_amount, x.currency, catalog),
          ],
          ['Reporting evidence', 'r' + fx.revision + ' · ' + evidence],
          ...(cross
            ? ([
                [
                  'Actual execution',
                  rate + ' ' + x.currency + ' per ' + t.currency + ' · ' + date,
                ],
                ['Execution evidence', ref.trim() + ' · ' + reason.trim()],
              ] as [string, string][])
            : []),
        ],
      });
    } catch (e) {
      fail((e as Error).message);
    }
  }
  return (
    <div>
      <h3>Source evidence</h3>
      <Link href={href(org) + '/transactions/' + t.id}>
        Open source transaction
      </Link>
      <Grid
        items={[
          ['Signed source', money(t.amount, t.currency, catalog)],
          ['Account', a?.name || t.account_id],
          ['Business date', day],
          ['Effective at', t.effective_at],
          ['Outstanding', money(x.outstanding_amount, x.currency, catalog)],
          ['Reporting FX', evidence],
        ]}
      />
      <Msg message={err} />
      {components.length === 0 && (
        <p role="status">No eligible classified component was returned.</p>
      )}
      {components.map((p) => (
        <div className="ob-source" key={p.component_no}>
          <strong>
            Component {p.component_no} · {human(p.kind)}
          </strong>
          <span>
            {money(p.amount, t.currency, catalog)} · allocated{' '}
            {money(p.allocated_native, t.currency, catalog)} · available{' '}
            {money(p.available_native, t.currency, catalog)}
          </span>
          {!permitted(x.direction, p) && (
            <small>
              {p.reason
                ? human(p.reason)
                : 'Not eligible for this direction or classification.'}
            </small>
          )}
        </div>
      ))}
      <form className="ob-form" onSubmit={choose}>
        <Selector label="Classification component" value={no} onChange={pick}>
          <option value="">Choose the exact component</option>
          {components
            .filter((c) => permitted(x.direction, c))
            .map((p) => (
              <option key={p.component_no} value={p.component_no}>
                Component {p.component_no} · {human(p.kind)} · available{' '}
                {money(p.available_native, t.currency, catalog)}
              </option>
            ))}
        </Selector>
        <Field
          id="ob-native"
          label={'Payment amount (' + t.currency + ')'}
          inputMode="decimal"
          value={native}
          required
          onChange={(e) => amount(e.target.value)}
        />
        {cross && (
          <fieldset className="ob-form">
            <legend>Explicit cross-currency execution</legend>
            <p>
              Use actual execution evidence only, not a provider quote or
              reporting rate.
            </p>
            <Field
              id="ob-target"
              label={'Commitment amount (' + x.currency + ')'}
              required
              inputMode="decimal"
              value={target}
              onChange={(e) => targetAmount(e.target.value)}
            />
            <Field
              id="ob-rate"
              label={
                'Actual rate (' + x.currency + ' per 1 ' + t.currency + ')'
              }
              inputMode="decimal"
              value={rate}
              required
              onChange={(e) => rateSet(e.target.value)}
            />
            <Field
              id="ob-proof"
              label="Execution reference"
              value={ref}
              required
              onChange={(e) => source(e.target.value)}
            />
            <Field
              id="ob-why"
              label="Execution reason"
              value={reason}
              required
              onChange={(e) => why(e.target.value)}
            />
            <Field
              id="ob-on"
              label="Execution date"
              type="date"
              min={day}
              max={day}
              value={date}
              required
              onChange={(e) => on(e.target.value)}
            />
            <p role="status">
              Exact half-even preview:{' '}
              {preview
                ? money(preview, x.currency, catalog)
                : 'Enter native amount and directed rate.'}
            </p>
          </fieldset>
        )}
        <Button type="submit" disabled={!c || !fx}>
          Review allocation
        </Button>
      </form>
    </div>
  );
}
export function ReleaseForm({
  org,
  x,
  s,
  catalog,
  review,
}: Base & { s: Settlement }) {
  const p = useResource<Payment>(
      endpoint(org) + '/transactions/' + s.transaction_id,
    ),
    [reason, why] = useState('');
  function submit(e: React.FormEvent) {
    e.preventDefault();
    if (!p.data || !reason.trim()) return;
    const cr = p.data.current_revision,
      vr = p.data.valuation.current?.revision ?? null;
    review({
      title: 'Review allocation release',
      url: obPath(org) + '/' + x.id + '/settlements/' + s.id + '/release',
      method: 'POST',
      revision: x.revision,
      body: {
        classification_revision: cr,
        valuation_revision: vr,
        reason: reason.trim(),
      },
      summary: [
        ['Counterparty', x.counterparty],
        [
          'Allocation being released',
          money(s.amount_obligation_currency, s.obligation_currency, catalog),
        ],
        [
          'Capacity returned',
          money(s.amount_native, s.native_currency, catalog),
        ],
        ['Current source revisions', 'Class ' + cr + ' · FX ' + (vr ?? 'none')],
        ['Reason', reason.trim()],
      ],
    });
  }
  return (
    <form onSubmit={submit} className="ob-form">
      <h4>Release active allocation</h4>
      <p>
        This returns the unused component capacity and can increase outstanding.
        It does not reverse the payment.
      </p>
      <Msg message={p.err} />
      {p.err && (
        <Button type="button" onClick={p.reload}>
          Reload release evidence
        </Button>
      )}
      <Field
        id={'release-' + s.id}
        label="Release reason"
        maxLength={500}
        required
        value={reason}
        onChange={(e) => why(e.target.value)}
      />
      <Button
        variant="secondary"
        type="submit"
        disabled={!reason.trim() || !p.data}
      >
        Review release
      </Button>
    </form>
  );
}
export function TxObligationLinks({
  org,
  t,
  reload,
}: {
  org: string;
  t: Payment;
  reload: () => void;
}) {
  if (!t.settlement_components || !t.obligation_links) return null;
  return (
    <section className="card">
      <h2>Obligation allocations</h2>
      {t.obligation_protected ? (
        <p>
          This posted payment is protected by active allocations. Release them
          from the linked commitments before incompatible corrections, refunds,
          voids or import rollback.
        </p>
      ) : (
        <p>No active obligation protects this transaction.</p>
      )}
      {t.settlement_components.map((c: PaymentComponent) => (
        <p key={c.component_no}>
          Component {c.component_no} · {human(c.kind)} · allocated{' '}
          {money(c.allocated_native, t.currency)} · available{' '}
          {money(c.available_native, t.currency)}
        </p>
      ))}
      <DependencyList
        key={t.revision + ':' + t.id}
        initial={t.obligation_links}
        meta={t.obligation_links_meta}
        more="Show more linked commitments"
        onReload={reload}
        fetchPage={async (cursor) => {
          const d = await api<Payment>(
            endpoint(org) +
              '/transactions/' +
              t.id +
              '?' +
              new URLSearchParams({ obligation_links_cursor: cursor }),
          );
          if (!d.obligation_links_meta)
            throw Error('This server did not return continuation metadata.');
          return { rows: d.obligation_links, meta: d.obligation_links_meta };
        }}
        render={(l) => (
          <>
            <Link href={obHrefFor(org, l.obligation_id) + '#settlements'}>
              Open linked commitment
            </Link>{' '}
            · component {l.component_no} · {money(l.amount_native, t.currency)}
          </>
        )}
      />
    </section>
  );
}
function obHrefFor(org: string, id: string) {
  return href(org) + '/obligations/' + id;
}
