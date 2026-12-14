'use client';
import { useRef, useState } from 'react';
import Link from 'next/link';
import { ApiFailure } from '@/lib/api';
import type { List, Role, Currencies } from '@/lib/accounts';
import { href, endpoint, mutate } from '@/lib/transactions';
import { operationKey } from '@/lib/obligation-intent';
import { formatCurrencyDecimal } from '@/lib/format';
import { nativeDisplay } from '@/lib/obligation-money';
import type { Review } from '@/lib/obligations';
import { Modal, Msg } from './finance-shared';
import { Button } from './ui';
import { useResource } from './txn-shared';
export const obPath = (org: string) => endpoint(org) + '/obligations';
export const obHref = (org: string) => href(org) + '/obligations';
export const money = (
  amount: string | null,
  ccy: string,
  catalog?: Currencies,
) => {
  if (amount === null) return 'Not applicable';
  const unit = catalog?.find((c) => c.code === ccy)?.minor_units;
  return formatCurrencyDecimal(
    unit === undefined ? amount : nativeDisplay(amount, unit),
    ccy,
  );
};
export function useWorkspace(org: string) {
  const access = useResource<{ user_id: string; role: Role }>(
    endpoint(org) + '/my-membership',
  );
  const catalog = useResource<List>(endpoint(org) + '/accounts?limit=1');
  return {
    access,
    catalog,
    units: catalog.data?.meta.currencies || [],
    write: access.data?.role === 'owner' || access.data?.role === 'editor',
  };
}
export function ObBack({ org }: { org: string }) {
  return (
    <Link className="ob-back" href={obHref(org)}>
      ← Obligations register
    </Link>
  );
}
export function Denied() {
  return (
    <p role="status" className="alert">
      Read-only access. An Owner or Editor can record a commitment or change its
      allocations.
    </p>
  );
}
export function Grid({ items }: { items: [string, string][] }) {
  return (
    <dl className="ob-facts">
      {items.map(([label, value]) => (
        <div key={label}>
          <dt>{label}</dt>
          <dd>{value}</dd>
        </div>
      ))}
    </dl>
  );
}
function errorText(e: unknown) {
  if (e instanceof ApiFailure) {
    if (e.status === 412) return 'The commitment or its payment has changed.';
    const fields = e.detail.details
      ?.map((d) => d.field + ' (' + d.code + ')')
      .join(', ');
    return [
      e.message,
      fields && 'Fields: ' + fields,
      e.detail.code && 'Code: ' + e.detail.code,
    ]
      .filter(Boolean)
      .join(' · ');
  }
  return e instanceof Error ? e.message : 'Request failed.';
}
export function useCommand<T>(
  actor: string | undefined,
  onSuccess: (result: T) => void,
  onConflict: () => void,
) {
  const [review, choose] = useState<Review | null>(null),
    [busy, loading] = useState(false),
    [err, fail] = useState('');
  const lock = useRef(false);
  function open(d: Review) {
    if (!lock.current) {
      fail('');
      choose(d);
    }
  }
  async function confirm() {
    if (!review || !actor || lock.current) return;
    lock.current = true;
    loading(true);
    fail('');
    try {
      let intent: Awaited<ReturnType<typeof operationKey>>;
      try {
        intent = await operationKey(localStorage, actor, review);
      } catch {
        fail(
          'No request was sent: the browser could not save a safe retry identity. Allow site storage, then review again.',
        );
        return;
      }
      const result = await mutate<T>(
        review.url,
        review.body,
        review.method,
        intent.key,
        review.revision,
      );
      try {
        intent.clear();
      } catch {
        /* HTTP success is already established. */
      }
      choose(null);
      onSuccess(result);
    } catch (e) {
      if (
        e instanceof ApiFailure &&
        [400, 401, 403, 404, 409, 412, 422].includes(e.status)
      ) {
        choose(null);
        onConflict();
        fail(
          errorText(e) +
            (e.status === 409 || e.status === 412
              ? ' Current records were requested again. Review the latest figures before submitting a new decision.'
              : ' Check the current record before making a new decision.'),
        );
      } else
        fail(
          'Confirmation was not verified. Check the register before retrying the same reviewed request. ' +
            errorText(e),
        );
    } finally {
      lock.current = false;
      loading(false);
    }
  }
  const dialog = review ? (
    <Modal
      title={review.title}
      onClose={() => {
        if (!lock.current) {
          choose(null);
          fail('');
        }
      }}
    >
      <Grid items={review.summary} />
      <p>
        This changes the commitment record only. No cash is posted or moved.
      </p>
      <Msg message={err} />
      <Button disabled={busy} onClick={confirm}>
        {busy ? 'Saving…' : 'Confirm'}
      </Button>
    </Modal>
  ) : null;
  return { open, dialog, err: review ? '' : err, busy, fail };
}
