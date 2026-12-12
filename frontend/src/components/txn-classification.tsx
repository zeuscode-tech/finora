'use client';
import { useState } from 'react';
import { Button, Field } from './ui';
import { Msg, Selector } from './finance-shared';
import { useMutation, useResource } from './txn-shared';
import { allocationPreview } from '@/lib/transaction-money';
import {
  endpoint,
  kinds,
  label,
  mutate,
  type Category,
  type Component,
  type Detail,
  type Kind,
} from '@/lib/transactions';
export function TxClassify({
  org,
  t,
  categories,
  done,
}: {
  org: string;
  t: Detail;
  categories: Category[];
  done: () => void;
}) {
  const [pieces, set] = useState<Component[]>(() =>
      t.history.at(-1)!.allocations.map((x) => ({ ...x })),
    ),
    [reason, why] = useState(''),
    [err, fail] = useState(''),
    m = useMutation();
  const loans = useResource<import('@/lib/relationships').Loan[]>(
    endpoint(org) + '/loans?status=open&currency=' + t.currency,
    true,
  );
  const units = t.amount.split('.')[1]?.length || 0;
  let preview: null | ReturnType<typeof allocationPreview> = null,
    issue = '';
  try {
    preview = allocationPreview(
      t.amount,
      pieces.map((x) => x.amount),
      units,
    );
  } catch (e) {
    issue = (e as Error).message;
  }
  const change = (i: number, patch: Partial<Component>) =>
    set(pieces.map((p, j) => (j === i ? { ...p, ...patch } : p)));
  const send = () => {
    if (!preview?.complete || !reason.trim()) {
      fail('Allocate the full movement and explain the change.');
      return;
    }
    const body = {
      expected_revision: t.current_revision,
      reason: reason.trim(),
      allocations: pieces.map((p, i) => ({ ...p, component_no: i + 1 })),
    };
    void m.run(body, async (key) => {
      await mutate(
        endpoint(org) + '/transactions/' + t.id + '/classifications',
        body,
        'POST',
        key,
        t.revision,
      );
      done();
    });
  };
  return (
    <form
      aria-label="Classification editor"
      className="card fin-form"
      onSubmit={(e) => {
        e.preventDefault();
        send();
      }}
    >
      <h2>Classify movement</h2>
      <p>
        Keep each component’s original sign. Previously saved versions remain
        visible.
      </p>
      {pieces.map((p, i) => (
        <fieldset className="tx-piece" key={i}>
          <legend>Component {i + 1}</legend>
          <Field
            id={'piece-' + i}
            label={'Signed amount ' + (i + 1)}
            inputMode="decimal"
            value={p.amount}
            required
            onChange={(e) => change(i, { amount: e.target.value })}
          />
          <Selector
            label={'Kind ' + (i + 1)}
            value={p.kind}
            onChange={(v) =>
              change(i, {
                kind: v as Kind,
                category_id: undefined,
                loan_id: undefined,
              })
            }
          >
            {kinds.map((k) => (
              <option key={k} value={k}>
                {label(k)}
              </option>
            ))}
          </Selector>
          <Selector
            label={'Category ' + (i + 1)}
            value={p.category_id || ''}
            onChange={(v) => change(i, { category_id: v || undefined })}
          >
            <option value="">No named category</option>
            {categories
              .filter((c) => !c.archived && c.kind === p.kind)
              .map((c) => (
                <option key={c.id} value={c.id}>
                  {c.name}
                </option>
              ))}
          </Selector>
          {p.kind === 'loan_principal' && (
            <>
              <Selector
                label={'Verified loan ' + (i + 1)}
                value={p.loan_id || ''}
                onChange={(v) => change(i, { loan_id: v || undefined })}
              >
                <option value="">Unresolved (no loan selected)</option>
                {loans.data?.map((l) => (
                  <option key={l.id} value={l.id}>
                    {l.name} · {l.direction} · {l.principal_outstanding}{' '}
                    {l.currency}
                  </option>
                ))}
              </Selector>
              <Msg message={loans.err} />
            </>
          )}
          {pieces.length > 1 && (
            <Button
              type="button"
              variant="secondary"
              onClick={() => set(pieces.filter((_, j) => j !== i))}
            >
              Remove component {i + 1}
            </Button>
          )}
        </fieldset>
      ))}
      {pieces.length < 100 && (
        <Button
          type="button"
          variant="secondary"
          onClick={() =>
            set([
              ...pieces,
              {
                component_no: pieces.length + 1,
                amount: '',
                kind: 'unclassified',
              },
            ])
          }
        >
          Split amount
        </Button>
      )}
      <div role="status" className="stock">
        {preview
          ? 'Allocated: ' +
            preview.allocated +
            ' ' +
            t.currency +
            ' · Remaining: ' +
            preview.remaining +
            ' ' +
            t.currency
          : issue}
      </div>
      <Field
        label="Reason for classification"
        id="class-reason"
        value={reason}
        required
        maxLength={500}
        onChange={(e) => why(e.target.value)}
      />
      <Msg message={m.err || err} />
      <div className="actions">
        <Button disabled={m.busy}>Save classification</Button>
        <Button type="button" variant="secondary" onClick={done}>
          Cancel editing
        </Button>
      </div>
    </form>
  );
}
