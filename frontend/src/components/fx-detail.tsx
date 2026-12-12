'use client';
import { useState } from 'react';
import Link from 'next/link';
import { Button, Field } from './ui';
import { Modal, Msg } from './finance-shared';
import { useMutation } from './txn-shared';
import { endpoint, href, mutate, type Detail } from '@/lib/transactions';
import { previewFx } from '@/lib/fx';
export function FxDetail({
  org,
  t,
  write,
  reload,
}: {
  org: string;
  t: Detail;
  write: boolean;
  reload: () => void;
}) {
  const fx = t.valuation,
    c = fx.current,
    base = fx.base_currency,
    mutation = useMutation();
  const [mode, set] = useState<'' | 'manual' | 'resolve'>(''),
    [review, confirm] = useState(false),
    [rate, setRate] = useState(''),
    [reason, setReason] = useState(''),
    [notice, notify] = useState('');
  let p = null,
    issue = '';
  if (mode === 'manual' && rate) {
    try {
      p = previewFx(t.amount, rate, fx.target_units, c?.base_amount ?? null);
    } catch (e) {
      issue = (e as Error).message;
    }
  }
  const close = () => {
    set('');
    confirm(false);
    setReason('');
    setRate('');
  };
  const body = () => ({
    transaction_id: t.id,
    reason: reason.trim(),
    ...(mode === 'manual' ? { rate, rate_on: fx.business_date } : {}),
  });
  const save = () =>
    void mutation.run({ body: body(), etag: fx.etag }, async (key) => {
      await mutate(
        endpoint(org) +
          '/exchange-rates/' +
          (mode === 'manual' ? 'overrides' : 'resolutions'),
        body(),
        'POST',
        key,
        fx.etag,
      );
      close();
      notify('A new immutable valuation was recorded.');
      reload();
    });
  return (
    <section className="card fx-panel">
      <div className="between">
        <div>
          <span className="eyebrow">MOVEMENT VALUATION</span>
          <h2>Historical reporting value</h2>
        </div>
        <b className="badge">
          {fx.status === 'known'
            ? 'Valued'
            : fx.status === 'pending'
              ? 'Pending'
              : 'FX missing'}
        </b>
      </div>
      <p>
        Native movement:{' '}
        <strong>
          {t.currency} {t.amount}
        </strong>{' '}
        · Reporting amount:{' '}
        <strong>
          {c?.base_amount != null ? base + ' ' + c.base_amount : 'Unavailable'}
        </strong>
      </p>
      <p>
        Business date: {fx.business_date} ·{' '}
        {c?.reporting_timezone ?? 'Legacy account timezone'}. This is a flow,
        not account stock or reconciliation.
      </p>
      {c?.rate && (
        <p>
          1 {t.currency} = {c.rate} {base} · {c.kind} ·{' '}
          {c.method.replaceAll('_', ' ')}
        </p>
      )}
      {c?.reference && <p>{c.reference.provider==="DEMO"?"Synthetic demo reference, not market data.":<><a href="https://data.ecb.europa.eu/data/datasets/EXR">ECB reference data are available free of charge.</a> The reporting amount is calculated by Finora.</>}</p>}
      {c?.reason_code && (
        <p role="status">
          Missing evidence: {c.reason_code.replaceAll('_', ' ')}. No latest-rate
          fallback.
        </p>
      )}
      {fx.evidence_changed && (
        <p className="alert" role="status">
          Transfer evidence changed. The frozen value stays in use until
          reviewed.
        </p>
      )}
      {notice && <p role="status">{notice}</p>}
      {write && fx.status !== 'pending' && (
        <div className="actions">
          {fx.manual_allowed && (
            <Button variant="secondary" onClick={() => set('manual')}>
              Enter manual FX rate
            </Button>
          )}
          {(fx.evidence_changed || !c || c.kind !== 'identity') && (
            <Button variant="secondary" onClick={() => set('resolve')}>
              Review dated evidence
            </Button>
          )}
        </div>
      )}
      {!write && <p className="muted">Valuation evidence is read-only.</p>}
      {fx.allocations.length > 0 && (
        <details>
          <summary>Valued classification components</summary>
          {fx.allocations.map((a) => (
            <p key={a.component_no}>
              #{a.component_no} · {a.kind} ·{' '}
              {a.base_amount === null
                ? 'Unavailable'
                : base + ' ' + a.base_amount}
            </p>
          ))}
        </details>
      )}
      <details>
        <summary>Valuation history ({fx.history.length})</summary>
        {fx.history
          .slice()
          .reverse()
          .map((v) => (
            <article className="tx-history" key={v.id}>
              <h3>
                Valuation v{v.revision} · {v.kind}
              </h3>
              <p>
                {v.base_amount === null
                  ? 'Unavailable'
                  : base + ' ' + v.base_amount}{' '}
                · {v.rate ?? 'No rate'} · {v.rate_on ?? fx.business_date}
              </p>
              <p>
                {v.reason} · {v.actor_id ? 'Actor ' + v.actor_id : 'Service'} ·{' '}
                {v.created_at}
              </p>
              {v.reference && (
                <p>
                  {v.reference.provider === 'DEMO' ? 'Synthetic demo · ' : ''}
                  {v.reference.provider} · source revision{' '}
                  <code>{v.reference.source_revision}</code>
                </p>
              )}
              {v.transfer_id && (
                <p>
                  <Link href={href(org) + '/transfers#r-' + v.transfer_id}>
                    Execution evidence
                  </Link>{' '}
                  · revision {v.transfer_revision}
                </p>
              )}
              <p>
                Classification v{v.classification_revision} · organization data
                v{v.org_revision} · {v.method.replaceAll('_', ' ')}
              </p>
              <code>{v.id}</code>
            </article>
          ))}
      </details>
      {mode && (
        <Modal
          title={
            mode === 'manual' ? 'Manual FX correction' : 'Review dated evidence'
          }
          onClose={close}
        >
          <p>
            {t.currency} {t.amount} on {fx.business_date} · target {base}
          </p>
          <p>
            Previous value:{' '}
            {c?.base_amount != null
              ? base + ' ' + c.base_amount
              : 'Unavailable'}
          </p>
          {mode === 'manual' && (
            <>
              <Field
                label={'Rate (' + base + ' per 1 ' + t.currency + ')'}
                id="fx-rate"
                value={rate}
                inputMode="decimal"
                onChange={(e) => {
                  setRate(e.target.value);
                  confirm(false);
                }}
              />
              {p && (
                <p role="status">
                  Proposed:{' '}
                  <strong>
                    {base} {p.amount}
                  </strong>{' '}
                  · Difference:{' '}
                  {p.difference === null
                    ? 'Not available'
                    : base + ' ' + p.difference}
                </p>
              )}
            </>
          )}
          {mode === 'resolve' && (
            <p>
              Use currently eligible execution or exact-date reference evidence.
              Any old selection remains in history.
            </p>
          )}
          <Field
            label="Reason (10–500 characters)"
            id="fx-reason"
            value={reason}
            maxLength={500}
            onChange={(e) => {
              setReason(e.target.value);
              confirm(false);
            }}
          />
          <Msg message={issue || mutation.err} />
          {mutation.err && (
            <Button
              variant="secondary"
              onClick={() => {
                close();
                reload();
              }}
            >
              Reload transaction
            </Button>
          )}
          {review ? (
            <>
              <p>
                Confirm a new revision? The native movement will not change.
              </p>
              <Button disabled={mutation.busy} onClick={save}>
                Confirm valuation
              </Button>
            </>
          ) : (
            <Button
              disabled={reason.trim().length < 10 || (mode === 'manual' && !p)}
              onClick={() => confirm(true)}
            >
              Review correction
            </Button>
          )}
        </Modal>
      )}
    </section>
  );
}
