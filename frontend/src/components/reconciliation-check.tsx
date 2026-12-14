'use client';
import { useState } from 'react';
import { useRouter } from 'next/navigation';
import { amountError, type Account } from '@/lib/accounts';
import {
  coverageName,
  historyUrl,
  root,
  scopeParams,
  type Access,
  type Preview,
  type Scope,
} from '@/lib/reconciliation';
import { useResource } from './txn-shared';
import { Busy, Msg, Selector } from './finance-shared';
import { Field, Button } from './ui';
import {
  Totals,
  Retry,
  WindowLabel,
  money,
  useDecision,
} from './reconciliation-shared';
import { CoveragePanel } from './reconciliation-coverage';

type Props = {
  org: string;
  access: Access;
  scope: Scope;
  account: Account;
  zone: string;
};
export function CheckPeriod({ org, access, scope, account, zone }: Props) {
  const preview = useResource<Preview>(
    root(org) + '/preview?' + scopeParams(scope),
  );
  const [notice, notify] = useState('');
  const row = preview.data;
  if (preview.err) return <Retry error={preview.err} retry={preview.reload} />;
  if (!row) return <Busy />;
  if (
    row.account_id !== account.id ||
    row.currency !== account.currency ||
    row.timezone !== zone
  )
    return (
      <Retry
        error="This account or timezone has changed. Review the dates in the current workspace."
        retry={() => window.location.reload()}
      />
    );
  return (
    <>
      <section className="card rec-block">
        <div className="between">
          <h2>Recorded cash · {account.name}</h2>
          <span className="rec-neutral">Draft · not saved</span>
        </div>
        <WindowLabel row={row} />
        <Totals row={row} />
      </section>
      {notice && (
        <p role="status" className="rec-info">
          {notice}
        </p>
      )}
      <CoveragePanel
        org={org}
        scope={scope}
        account={account}
        actor={access.user_id}
        zone={zone}
        saved={() => {
          notify(
            'Coverage decision saved. Review the new figures and enter an independent observation.',
          );
          preview.reload();
        }}
      />
      <Observation
        org={org}
        account={account}
        row={row}
        actor={access.user_id}
        scope={scope}
      />
    </>
  );
}

function Observation({
  org,
  account,
  row,
  actor,
  scope,
}: {
  org: string;
  account: Account;
  row: Preview;
  actor: string;
  scope: Scope;
}) {
  const [mode, pick] = useState('');
  const [amount, enter] = useState(''),
    [note, describe] = useState('');
  const [confirmed, acknowledge] = useState(false);
  const [err, fail] = useState('');
  const router = useRouter();
  const cmd = useDecision(actor, (id) =>
    router.push(historyUrl(org) + '/' + id),
  );
  const candidate = row.snapshot_candidates[0];
  const missing = mode === 'none';
  const manual = mode === 'manual' || mode === 'correct';
  function submit(e: React.FormEvent) {
    e.preventDefault();
    if (!mode) {
      fail('Select how to handle the closing observation.');
      return;
    }
    if (!missing) {
      if (manual) {
        const problem = amountError(
          amount,
          row.minor_units,
          account.type !== 'cash',
        );
        if (problem) {
          fail(problem);
          return;
        }
      }
      if (note.trim().length < 5) {
        fail(
          'Describe the independent source and why it applies (at least five characters).',
        );
        return;
      }
      if (!confirmed) {
        fail('Confirm the closing boundary on your source.');
        return;
      }
    }
    const observed = manual ? amount : missing ? null : candidate.amount;
    fail('');
    cmd.open({
      title: 'Save this check?',
      url: root(org),
      body: {
        ...scope,
        observed_closing: manual ? amount : null,
        ...(!missing
          ? { reason: note.trim(), boundary_claim: 'before_exclusive_end' }
          : {}),
        ...(mode === 'select' ? { snapshot_id: candidate.id } : {}),
        ...(mode === 'correct' ? { corrects_snapshot_id: candidate.id } : {}),
      },
      fingerprint: row.fingerprint,
      facts: [
        ['Account', account.name],
        ['Period', <WindowLabel key="dates" row={row} />],
        ['Expected closing', money(row, row.expected_closing)],
        ['Observed closing', missing ? 'Not recorded' : money(row, observed)],
        [
          'Observation',
          missing
            ? 'None'
            : mode === 'select'
              ? 'Saved observation'
              : mode === 'correct'
                ? 'Reasoned correction'
                : 'Manual evidence',
        ],
        ['Source coverage', coverageName[row.coverage]],
        ...(!missing
          ? [['Source & reason', note.trim()] as [string, string]]
          : []),
      ],
      notice:
        'This preserves a new calculation. A balance match does not confirm complete coverage.',
    });
  }
  return (
    <section className="card rec-block">
      <h2>Closing observation</h2>
      <p className="muted">
        Use an independent figure immediately before {row.local_end} in{' '}
        {row.timezone}. No balance is extracted from an uploaded file.
      </p>
      <form onSubmit={submit} noValidate>
        <Selector
          label="Observation source"
          value={mode}
          onChange={(v) => {
            pick(v);
            acknowledge(false);
            describe('');
            enter('');
            fail('');
          }}
        >
          <option value="">Choose a source</option>
          <option value="none">No closing observation</option>
          {candidate ? (
            <>
              <option value="select">
                Use saved observation · {money(row, candidate.amount)}
              </option>
              <option value="correct">Correct the saved observation</option>
            </>
          ) : (
            <option value="manual">Record a manual observation</option>
          )}
        </Selector>
        {candidate && (
          <p>
            Saved at this boundary:{' '}
            <strong>{money(row, candidate.amount)}</strong> · v
            {candidate.version} · {candidate.as_of}
          </p>
        )}
        {missing && (
          <p className="alert">
            The observed balance and variance will stay unknown. This check will
            be incomplete.
          </p>
        )}
        {manual && (
          <Field
            label={'Observed closing (' + row.currency + ')'}
            id="rec-observed"
            required
            inputMode="decimal"
            autoComplete="off"
            value={amount}
            onChange={(e) => enter(e.target.value)}
          />
        )}
        {mode && !missing && (
          <>
            <Field
              label={
                mode === 'correct'
                  ? 'Source and correction reason'
                  : 'Source and reason'
              }
              id="rec-note"
              value={note}
              minLength={5}
              maxLength={300}
              required
              onChange={(e) => describe(e.target.value)}
            />
            {mode === 'correct' && (
              <p className="alert">
                This records another version of the observation. Prior checks
                keep the original, even if it is no longer current.
              </p>
            )}
            <label className="rec-ack">
              <input
                type="checkbox"
                checked={confirmed}
                onChange={(e) => acknowledge(e.target.checked)}
              />
              I checked the source balance immediately before the exclusive end
              ({row.observation_cutoff}).
            </label>
          </>
        )}
        <Msg message={err} />
        {cmd.message}
        <div>
          <Button disabled={cmd.busy}>Review check</Button>
        </div>
      </form>
      {cmd.dialog}
    </section>
  );
}
