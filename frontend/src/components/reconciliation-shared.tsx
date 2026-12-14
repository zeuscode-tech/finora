'use client';
import { useRef, useState, type ReactNode } from 'react';
import { useRouter } from 'next/navigation';
import { AlertCircle, CheckCircle2, Clock3, FileQuestion } from 'lucide-react';
import Link from 'next/link';
import { ApiFailure } from '@/lib/api';
import { operationKey } from '@/lib/obligation-intent';
import { mutate } from '@/lib/transactions';
import {
  arithmeticName,
  coverageName,
  direction,
  isConfirmed,
  nativeAmount,
  statusName,
  type Check,
  type Figures,
  type Access,
} from '@/lib/reconciliation';
import { Modal, Msg } from './finance-shared';
import { Button } from './ui';

export function Retry({
  error,
  retry,
  label = 'Try again',
}: {
  error: string;
  retry: () => void;
  label?: string;
}) {
  return (
    <div className="stack">
      <Msg message={error} />
      <div>
        <Button variant="secondary" onClick={retry}>
          {label}
        </Button>
      </div>
    </div>
  );
}
export function Badge({
  check,
  exact = false,
}: {
  check: Check;
  exact?: boolean;
}) {
  const complete = isConfirmed(check);
  const variant = check.stale
    ? 'old'
    : complete
      ? 'ok'
      : check.status === 'unreconciled'
        ? 'bad'
        : 'open';
  const Icon = check.stale
    ? Clock3
    : complete
      ? CheckCircle2
      : check.status === 'unreconciled'
        ? AlertCircle
        : FileQuestion;
  return (
    <span className={'rec-badge rec-' + variant}>
      <Icon aria-hidden size={16} />
      {check.stale
        ? exact
          ? 'Historical · recheck'
          : 'Open to recheck'
        : check.status === 'reconciled' && !complete
          ? 'Incomplete · verify'
          : statusName[check.status]}
    </span>
  );
}

export function Facts({ items }: { items: [string, ReactNode][] }) {
  return (
    <dl className="rec-facts">
      {items.map(([name, value]) => (
        <div key={name}>
          <dt>{name}</dt>
          <dd>{value}</dd>
        </div>
      ))}
    </dl>
  );
}
export function WindowLabel({ row }: { row: Figures }) {
  return (
    <div className="rec-period">
      <strong>
        {row.local_start} → {row.local_end}
      </strong>
      <span>End excluded · {row.timezone}</span>
      <details>
        <summary tabIndex={0}>Exact cutoffs</summary>
        <p>
          From {row.period_start} inclusive
          <br />
          Until {row.period_end} exclusive
          <br />
          Closing observation as of {row.observation_cutoff}
        </p>
      </details>
    </div>
  );
}
export const money = (row: Figures, value: string | null, signed = false) =>
  nativeAmount(value, row.currency, row.minor_units, signed);
export function Totals({ row, check }: { row: Figures; check?: Check }) {
  const values: [string, string, string][] = [
    ['Opening', money(row, row.opening), 'Before the period'],
    ['Inflows', money(row, row.inflows), 'Gross receipts'],
    ['Outflows', money(row, row.outflows), 'Amount paid out'],
    [
      'Net movement',
      money(row, row.net, true),
      row.posting_count + ' posted movements',
    ],
  ];
  const difference = check?.variance ?? null;
  const note = {
    above: 'Observed above ledger',
    below: 'Observed below ledger',
    equal: 'Exact balance match',
    unknown: 'Not comparable',
  }[direction(difference)];
  return (
    <div className="rec-summary">
      <dl className="rec-flows">
        {values.map(([label, value, help]) => (
          <div key={label}>
            <dt>{label}</dt>
            <dd>{value}</dd>
            <dd className="rec-help">{help}</dd>
          </div>
        ))}
      </dl>
      <dl className="rec-closing">
        <div>
          <dt>Expected closing</dt>
          <dd data-testid="rec-expected">{money(row, row.expected_closing)}</dd>
          <dd className="rec-help">Opening + inflows − outflows</dd>
        </div>
        {check && (
          <>
            <div>
              <dt>Observed closing</dt>
              <dd data-testid="rec-observed">
                {money(row, check.observed_closing)}
              </dd>
              <dd className="rec-help">
                {check.snapshot_id ? 'Independent observation' : 'Not recorded'}
              </dd>
            </div>
            <div>
              <dt>Variance</dt>
              <dd
                data-testid="rec-variance"
                className={check.arithmetic === 'variance' ? 'error' : ''}
              >
                {money(row, difference, true)}
              </dd>
              <dd className="rec-help">{note}</dd>
            </div>
          </>
        )}
      </dl>
      {check && (
        <div className="rec-matrix">
          <span>{arithmeticName[check.arithmetic]}</span>
          <span>{coverageName[check.coverage]}</span>
          <span>{check.reviewed ? 'Operator reviewed' : 'Not reviewed'}</span>
        </div>
      )}
    </div>
  );
}
export function ReadOnly({ role }: { role: Access['role'] }) {
  return role === 'viewer' ? (
    <p role="status" className="alert">
      Read-only access. An Owner or Editor can record evidence and review a
      check.
    </p>
  ) : null;
}
export function IssueLinks({ org, account }: { org: string; account: string }) {
  const base = '/o/' + org + '/';
  return (
    <nav aria-label="Investigate financial evidence" className="rec-links">
      <Link href={base + 'transactions?account_id=' + account}>
        Transactions & classification
      </Link>
      <Link href={base + 'imports'}>Imports</Link>
      <Link href={base + 'exchange-rates'}>FX evidence</Link>
      <Link href={base + 'transfers'}>Transfers</Link>
      <Link href={base + 'refunds'}>Refunds</Link>
      <Link href={base + 'loans'}>Loans</Link>
      <Link href={base + 'obligations'}>Obligation links</Link>
    </nav>
  );
}
export function Codes({ items }: { items: string[] }) {
  return (
    <span>
      {items
        .map((s) =>
          s === 'DATE_ONLY_BOUNDARY'
            ? 'Use whole source-local days, not an intraday cutoff'
            : s
                .replaceAll('_', ' ')
                .toLowerCase()
                .replace(/\bfx\b/g, 'FX'),
        )
        .join(' · ')}
    </span>
  );
}

export function Pager({
  cursor,
  next,
  go,
  label,
}: {
  cursor: string;
  next?: string;
  go: (s: string) => void;
  label: string;
}) {
  if (!cursor && !next) return null;
  return (
    <nav className="actions" aria-label={label + ' pages'}>
      {cursor && (
        <Button type="button" variant="secondary" onClick={() => go('')}>
          First {label}
        </Button>
      )}
      {next && (
        <Button type="button" variant="secondary" onClick={() => go(next)}>
          Next {label}
        </Button>
      )}
    </nav>
  );
}
type Decision = {
  title: string;
  url: string;
  body: Record<string, unknown>;
  fingerprint: string;
  facts: [string, ReactNode][];
  notice: string;
};

/** The dialog freezes what the operator saw. A network retry reuses exactly
 * the same body, revision and idempotency key, even after a tab reload.
 * The durable backend receipt remains authoritative. */
export function useDecision(actor: string, onSaved: (id: string) => void) {
  const [draft, choose] = useState<Decision | null>(null);
  const [busy, working] = useState(false),
    [error, fail] = useState(''),
    [refresh, requireRefresh] = useState(false);
  const lock = useRef(false);
  const router = useRouter();
  function open(value: Decision) {
    if (lock.current || refresh) return;
    choose(value);
    fail('');
  }
  async function confirm() {
    if (!draft || !actor || lock.current) return;
    lock.current = true;
    working(true);
    fail('');
    try {
      let intent: Awaited<ReturnType<typeof operationKey>>;
      try {
        intent = await operationKey(localStorage, actor, {
          url: draft.url,
          method: 'POST',
          body: { revision: draft.fingerprint, payload: draft.body },
        });
      } catch {
        fail(
          'Nothing was sent. Enable browser storage to protect retries and confirm again.',
        );
        return;
      }
      const saved = await mutate<{ id: string }>(
        draft.url,
        draft.body,
        'POST',
        intent.key,
        '"' + draft.fingerprint + '"',
      );
      if (!saved.id) throw Error('No decision identity.');
      try {
        intent.clear();
      } catch {
        /* Committed. Do not resubmit. */
      }
      choose(null);
      onSaved(saved.id);
    } catch (e) {
      if (
        e instanceof ApiFailure &&
        [400, 401, 403, 404, 409, 412, 422].includes(e.status)
      ) {
        choose(null);
        if (e.status === 401 || e.status === 403 || e.status === 404) {
          fail(
            'Access or evidence is no longer available. Check your current workspace.',
          );
          requireRefresh(true);
          router.refresh();
        } else if (e.status === 412 || e.status === 409) {
          requireRefresh(true);
          fail(
            'Evidence changed or this decision conflicts with an existing record. Reload and review before submitting again.',
          );
        } else {
          const fields = e.detail.details
            ?.map((v) => v.field.replaceAll('_', ' '))
            .join(', ');
          fail(
            [e.message, fields && 'Check: ' + fields].filter(Boolean).join(' '),
          );
        }
      } else {
        fail(
          'Confirmation could not be verified. Check the saved history before resubmitting. Confirm again here to retry only this same decision.',
        );
      }
    } finally {
      lock.current = false;
      working(false);
    }
  }
  const dialog = draft ? (
    <Modal
      title={draft.title}
      onClose={() => {
        if (!lock.current) {
          choose(null);
          fail('');
        }
      }}
    >
      <Facts items={draft.facts} />
      <p className="rec-disclaimer">
        {draft.notice} No cash will be posted or adjusted.
      </p>
      <Msg message={error} />
      <Button disabled={busy} onClick={confirm}>
        {busy ? 'Saving…' : 'Confirm'}
      </Button>
    </Modal>
  ) : null;
  const message =
    !draft && error ? (
      refresh ? (
        <Retry
          error={error}
          label="Reload current evidence"
          retry={() => window.location.reload()}
        />
      ) : (
        <Msg message={error} />
      )
    ) : null;
  return { open, dialog, message, busy: busy || refresh };
}
