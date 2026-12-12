'use client';
import { useState } from 'react';
import Link from 'next/link';
import { AppShell } from './app-shell';
import { Button, Field } from './ui';
import { Busy, Cap, Selector, Msg, Modal, useRole } from './finance-shared';
import { useResource, useMutation } from './txn-shared';
import { endpoint, href, mutate, type Tx } from '@/lib/transactions';
import {
  legLabel,
  difference,
  minor,
  type LinkRecord,
  type RelatedDetail,
  type Refundable,
} from '@/lib/relationships';

type Scope = 'transfers' | 'refunds';
function Choices({
  title,
  rows,
  value,
  change,
}: {
  title: string;
  rows: Tx[];
  value: string;
  change: (id: string) => void;
}) {
  return (
    <Selector label={title} value={value} onChange={change}>
      <option value="">Choose a movement…</option>
      {rows.map((x) => (
        <option key={x.id} value={x.id}>
          {legLabel(x)}
        </option>
      ))}
    </Selector>
  );
}
function AllocationPicker({
  org,
  original,
  value,
  set,
}: {
  org: string;
  original: string;
  value: Refundable | null;
  set: (v: Refundable | null) => void;
}) {
  const x = useResource<RelatedDetail>(
    endpoint(org) + '/transactions/' + original,
  );
  return (
    <>
      <Msg message={x.err} />
      {!x.data && !x.err ? (
        <Busy />
      ) : (
        <Selector
          label="Original allocation"
          value={value ? String(value.component_no) : ''}
          onChange={(v) =>
            set(
              x.data?.refundable_components.find(
                (p) => String(p.component_no) === v,
              ) || null,
            )
          }
        >
          <option value="">Choose the eligible component…</option>
          {x.data?.refundable_components.map((p) => (
            <option key={p.component_no} value={p.component_no}>
              #{p.component_no} · {p.kind} · {p.remaining} {x.data?.currency}{' '}
              remaining
            </option>
          ))}
        </Selector>
      )}
      {value && (
        <p className="stock">
          Original eligible: {value.amount.replace(/^-/, '')} · Previously
          refunded: {difference(value.amount, value.remaining)} · Remaining:{' '}
          {value.remaining} {x.data?.currency}
        </p>
      )}
    </>
  );
}
function Match({
  org,
  scope,
  done,
}: {
  org: string;
  scope: Scope;
  done: () => void;
}) {
  const transfer = scope === 'transfers',
    root = endpoint(org),
    m = useMutation();
  const [kind, kindSet] = useState('customer'),
    [out, first] = useState(''),
    [inc, second] = useState(''),
    [rate, rateSet] = useState(''),
    [part, pick] = useState<Refundable | null>(null),
    [confirm, show] = useState(false);
  const a = useResource<Tx[]>(
      root +
        '/transactions?candidate=' +
        (transfer ? 'transfer_out' : kind + '_original'),
      true,
    ),
    b = useResource<Tx[]>(
      root +
        '/transactions?candidate=' +
        (transfer ? 'transfer_in' : kind + '_refund'),
      true,
    );
  const left = a.data?.find((x) => x.id === out),
    right = b.data?.find((x) => x.id === inc),
    cross = left && right && left.currency !== right.currency;
  const v = right?.amount.replace(/^-/, '');
  let problem = '';
  if (left && right) {
    if (transfer && left.account_id === right.account_id)
      problem = 'Choose movements from two different accounts.';
    if (transfer && !cross && left.amount.slice(1) !== right.amount)
      problem =
        'Principal amounts must match exactly. Record any fee separately.';
    if (!transfer && cross)
      problem = 'Cross-currency refunds are not supported.';
    if (!transfer && right.effective_at < left.effective_at)
      problem = 'The refund predates the original.';
    if (
      !transfer &&
      part &&
      v &&
      !cross &&
      minor(v, (part.remaining.split('.')[1] || '').length) >
        minor(part.remaining, (part.remaining.split('.')[1] || '').length)
    )
      problem = 'This refund exceeds the remaining refundable amount.';
    if (
      transfer &&
      cross &&
      (!/^\d{1,16}(\.\d{1,14})?$/.test(rate) || !/[1-9]/.test(rate))
    )
      problem = 'Enter the actual execution rate, not a reference FX rate.';
  }
  const valid = left && right && (transfer || part) && !problem;
  const submit = () => {
    if (!valid) return;
    const body = transfer
      ? {
          from_transaction_id: out,
          to_transaction_id: inc,
          ...(cross ? { actual_rate: rate } : {}),
        }
      : {
          kind,
          original_transaction_id: out,
          refund_transaction_id: inc,
          amount_original_currency: v,
          original_revision: part!.revision,
          original_component_no: part!.component_no,
        };
    void m.run(body, async (k) => {
      await mutate(root + '/' + scope, body, 'POST', k);
      show(false);
      done();
    });
  };
  return (
    <section className="card fin-form">
      <h2>{transfer ? 'Match existing legs' : 'Link an existing refund'}</h2>
      <p className="muted">
        Choose classified, posted movements. Confirming a relationship does not
        move cash.
      </p>
      {!transfer && (
        <Selector
          label="Refund type"
          value={kind}
          onChange={(v) => {
            kindSet(v);
            first('');
            second('');
            pick(null);
          }}
        >
          <option value="customer">Customer refund</option>
          <option value="supplier">Supplier refund</option>
        </Selector>
      )}
      <Msg message={a.err || b.err} />
      {(!a.data || !b.data) && !a.err && !b.err ? (
        <Busy />
      ) : (
        <>
          <Choices
            title={transfer ? 'Outgoing leg' : 'Original transaction'}
            rows={a.data || []}
            value={out}
            change={(v) => {
              first(v);
              pick(null);
            }}
          />
          {!transfer && out && (
            <AllocationPicker
              key={out}
              org={org}
              original={out}
              value={part}
              set={pick}
            />
          )}
          <Choices
            title={transfer ? 'Incoming leg' : 'Refund movement'}
            rows={b.data || []}
            value={inc}
            change={second}
          />
          {transfer && cross && (
            <Field
              label={
                'Execution rate (' +
                left.currency +
                ' per 1 ' +
                right.currency +
                ')'
              }
              id="exec-rate"
              inputMode="decimal"
              value={rate}
              onChange={(e) => rateSet(e.target.value)}
            />
          )}
          {transfer && (
            <p className="muted">
              Only principal legs are matched. Open the source account to review
              separately recorded fees.
            </p>
          )}
          {(!a.data?.length || !b.data?.length) && (
            <p>
              No eligible pair yet.{' '}
              <Link href={href(org) + '/transactions'}>
                Review and classify movements
              </Link>
              .
            </p>
          )}
          <Msg message={problem} />
          <Button disabled={!valid || m.busy} onClick={() => show(true)}>
            {transfer ? 'Review transfer' : 'Review refund'}
          </Button>
        </>
      )}
      {confirm && valid && (
        <Modal
          title={transfer ? 'Confirm transfer match' : 'Confirm refund link'}
          onClose={() => show(false)}
        >
          <p>
            {legLabel(left)} → {legLabel(right)}
          </p>
          {cross && (
            <p>
              Execution evidence: {rate} {left.currency} per 1 {right.currency}
            </p>
          )}
          <p>No new transaction will be posted.</p>
          <Msg message={m.err} />
          <Button disabled={m.busy} onClick={submit}>
            Confirm relationship
          </Button>
        </Modal>
      )}
    </section>
  );
}
export function RelationshipLinks({
  org,
  scope,
}: {
  org: string;
  scope: Scope;
}) {
  const transfer = scope === 'transfers',
    role = useRole(org),
    x = useResource<LinkRecord[]>(endpoint(org) + '/' + scope, true),
    m = useMutation();
  const [state, filter] = useState('all'),
    [kind, by] = useState('all'),
    [version, bump] = useState(0),
    [r, change] = useState<LinkRecord | null>(null),
    [reason, why] = useState('');
  const saved = () => {
    x.reload();
    bump((n) => n + 1);
  };
  const rows = x.data?.filter(
    (v) =>
      (state === 'all' || v.state === state) &&
      (transfer || kind === 'all' || v.kind === kind),
  );
  return (
    <AppShell orgId={org}>
      <main className="page finance">
        <Cap
          title={transfer ? 'Transfers' : 'Refunds'}
          sub={
            transfer
              ? 'Match internal cash movements, including processor payouts.'
              : 'Trace refunds to the original operating allocation.'
          }
          org={org}
        />
        <Msg message={role.error || x.err} />
        {x.err && <Button onClick={x.reload}>Retry register</Button>}
        {role.write ? (
          <Match key={version} org={org} scope={scope} done={saved} />
        ) : (
          role.role === 'viewer' && <p>Read-only workspace access</p>
        )}
        <section className="card">
          <h2>Relationship history</h2>
          <div className="tx-filters">
            <Selector
              label="Relationship state"
              value={state}
              onChange={filter}
            >
              <option value="all">All states</option>
              <option value="matched">Matched</option>
              <option value="unmatched">Unmatched</option>
            </Selector>
            {!transfer && (
              <Selector label="Filter refunds" value={kind} onChange={by}>
                <option value="all">All types</option>
                <option value="customer">Customer</option>
                <option value="supplier">Supplier</option>
              </Selector>
            )}
          </div>
          {!rows && !x.err && <Busy />}
          {rows?.length === 0 && <p>No relationships match this view.</p>}
          {rows?.map((z) => (
            <article key={z.id} id={'r-' + z.id} className="rel-entry">
              <h3>
                {z.processor_payout
                  ? 'Processor payout'
                  : transfer
                    ? 'Internal transfer'
                    : z.kind + ' refund'}{' '}
                · {z.state}
              </h3>
              {[z.outgoing || z.original, z.incoming || z.refund].map(
                (l) =>
                  l && (
                    <p key={l.id}>
                      <Link href={href(org) + '/transactions/' + l.id}>
                        {legLabel(l)}
                      </Link>{' '}
                      ·{' '}
                      <Link href={href(org) + '/accounts/' + l.account_id}>
                        {l.account_name}
                      </Link>
                    </p>
                  ),
              )}
              {z.actual_rate && (
                <p>
                  Actual rate: {z.actual_rate} {z.outgoing?.currency} per{' '}
                  {z.incoming?.currency}. Execution evidence, not a reporting rate. Inspect each leg below for its frozen base value.
                </p>
              )}
              {z.actual_rate && z.reporting && <div className="fx-panel">
                <strong>Reporting valuations · {z.reporting.currency}</strong>
                <p>Outgoing: {z.reporting.outgoing.base_amount ?? 'Unavailable'} ({z.reporting.outgoing.kind}); incoming: {z.reporting.incoming.base_amount ?? 'Unavailable'} ({z.reporting.incoming.kind}). Rates are {z.reporting.currency} per native unit.</p>
                <p>Translation effect: {z.reporting.translation_effect ?? 'Unavailable: missing or changed evidence'}. Not operating profit; no extra cash posting.</p>
              </div>}
              {z.remaining_refundable !== undefined && (
                <p>
                  Remaining refundable: {z.remaining_refundable}{' '}
                  {z.original?.currency} · Original revision{' '}
                  {z.original_revision}, component {z.original_component_no}
                </p>
              )}
              <details>
                <summary>Show history</summary>
                {z.history.map((h) => (
                  <p key={h.revision}>
                    Revision {h.revision} · {h.action} ·{' '}
                    {new Date(h.at).toLocaleString()}{' '}
                    {h.reason && '· ' + h.reason}
                  </p>
                ))}
              </details>
              {role.write && z.state === 'matched' && (
                <Button
                  variant="secondary"
                  onClick={() => {
                    change(z);
                    why('');
                  }}
                >
                  {transfer ? 'Unmatch transfer' : 'Unlink refund'}
                </Button>
              )}
            </article>
          ))}
        </section>
        {r && (
          <Modal
            title={transfer ? 'Unmatch transfer' : 'Unlink refund'}
            onClose={() => change(null)}
          >
            <p>
              Both cash movements and the original evidence will be retained.
            </p>
            <Field
              id="rel-why"
              label="Correction reason"
              value={reason}
              onChange={(e) => why(e.target.value)}
            />
            <Msg message={m.err} />
            <Button
              disabled={!reason.trim() || m.busy}
              onClick={() => {
                const body = { reason };
                void m.run({ id: r.id, ...body }, async (k) => {
                  await mutate(
                    endpoint(org) + '/' + scope + '/' + r.id,
                    body,
                    'DELETE',
                    k,
                    r.revision,
                  );
                  change(null);
                  saved();
                });
              }}
            >
              Confirm correction
            </Button>
          </Modal>
        )}
      </main>
    </AppShell>
  );
}
