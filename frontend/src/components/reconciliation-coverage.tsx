'use client';
import { useState } from 'react';
import Link from 'next/link';
import type { Account } from '@/lib/accounts';
import {
  coverageName,
  root,
  scopeParams,
  type Coverage,
  type Declared,
  type Scope,
  type Source,
} from '@/lib/reconciliation';
import { useResource } from './txn-shared';
import { Busy, Msg, Selector } from './finance-shared';
import { Button, Field } from './ui';
import {
  useDecision,
  Pager,
  Codes,
  Retry,
  Facts,
} from './reconciliation-shared';

export function Gaps({ summary }: { summary: Partial<Coverage> }) {
  const gaps = summary.gaps ?? [];
  return (
    <>
      {summary.reason_codes?.length ? (
        <p className="muted">
          Reasons: <Codes items={summary.reason_codes} />
        </p>
      ) : null}
      {!!summary.gap_count && (
        <div className="rec-gaps">
          <strong>Missing intervals ({summary.gap_count})</strong>
          {gaps.length > 0 && (
            <ul>
              {gaps.map((g) => (
                <li key={g.period_start}>
                  From {g.period_start} to before {g.period_end}
                </li>
              ))}
            </ul>
          )}
          {summary.gap_count > gaps.length && (
            <p>Only part of the evidence is on this page.</p>
          )}
        </div>
      )}
    </>
  );
}
function ImportSource({ org, source: s }: { org: string; source: Source }) {
  return (
    <li>
      <Link href={'/o/' + org + '/imports/' + s.batch_id}>
        Statement {s.batch_id.slice(0, 8)}
      </Link>{' '}
      · {s.status.replaceAll('_', ' ')}
      <p>
        {s.in_scope_posted} of {s.posted} postings in this period · {s.skipped}{' '}
        skipped · {s.invalid} invalid · {s.ignored} ignored · {s.unresolved}{' '}
        unresolved
      </p>
      <p className="muted">
        Mapping v{s.mapping_version ?? '—'} · Preview v
        {s.preview_version ?? '—'} · Date only: {s.date_only} (no intraday
        order)
      </p>
      <p className="muted">
        Original file {s.original_available ? 'retained' : 'unavailable'} · Raw
        rows {s.raw_available ? 'retained' : 'unavailable'}
      </p>
      {s.invalid > 0 && (
        <p>
          {s.invalid_resolved
            ? 'Excluded rows reviewed'
            : 'Excluded rows need a documented resolution.'}
        </p>
      )}
    </li>
  );
}

type Props = {
  org: string;
  actor: string;
  account: Account;
  zone: string;
  scope: Scope;
  saved: () => void;
};
export function CoveragePanel(props: Props) {
  const { org, scope, zone } = props;
  const [cursor, go] = useState('');
  const [editing, edit] = useState<Declared | null>(null);
  const [adding, add] = useState(false);
  const q = scopeParams(scope);
  q.set('limit', '10');
  if (cursor) q.set('cursor', cursor);
  const r = useResource<Coverage>(root(org) + '/coverage?' + q);
  const data = r.data;
  const stop = () => {
    add(false);
    edit(null);
  };
  return (
    <section className="card rec-block">
      <div className="between">
        <h2>Source coverage</h2>
        {data && (
          <span
            className={
              'rec-badge ' +
              (data.state === 'attested' ? 'rec-neutral' : 'rec-open')
            }
          >
            {coverageName[data.state]}
          </span>
        )}
      </div>
      <p className="muted">
        Coverage is an operator statement, not bank verification. Declare only
        the dates documented by your source, including periods with no activity.
      </p>
      {r.err ? (
        <Retry
          error={r.err}
          retry={() => {
            stop();
            go('');
            r.reload();
          }}
        />
      ) : !data ? (
        <Busy />
      ) : (
        <>
          <Gaps summary={data} />
          <div className="rec-two">
            <div>
              <h3>Statements ({data.source_count})</h3>
              {data.source_count === 0 ? (
                <p className="muted">No statement evidence found.</p>
              ) : (
                <ul className="rec-list">
                  {data.sources.map((s) => (
                    <ImportSource key={s.batch_id} source={s} org={org} />
                  ))}
                </ul>
              )}
            </div>
            <div>
              <h3>Declarations ({data.declaration_count})</h3>
              {data.declaration_count === 0 ? (
                <p className="muted">No declarations yet.</p>
              ) : (
                <ul className="rec-list">
                  {data.declarations.map((d) => (
                    <li key={d.id}>
                      <strong>{d.source_reference}</strong> · {d.source_type}
                      <p>
                        {d.period_start} to before {d.period_end}
                      </p>
                      <p>{d.reason}</p>
                      {d.nonmovement_reason && (
                        <p>Nonmovement: {d.nonmovement_reason}</p>
                      )}
                      <p className="muted">
                        {d.eligible ? 'Eligible' : 'Not counted'} ·{' '}
                        {d.created_at}
                      </p>
                      {d.supersedes_id && (
                        <small>Replaces declaration {d.supersedes_id}</small>
                      )}
                      <div>
                        <Button
                          type="button"
                          variant="secondary"
                          onClick={() => {
                            edit(d);
                            add(false);
                          }}
                        >
                          Correct declaration
                        </Button>
                      </div>
                    </li>
                  ))}
                </ul>
              )}
            </div>
          </div>
          <Pager
            label="sources"
            cursor={cursor}
            next={data.meta.next_cursor}
            go={(v) => {
              stop();
              go(v);
            }}
          />
          {editing || adding ? (
            <Declare
              key={editing?.id ?? 'new'}
              {...props}
              data={data}
              editing={editing}
              cancel={stop}
            />
          ) : (
            <div>
              <Button
                type="button"
                variant="secondary"
                onClick={() => add(true)}
              >
                Declare coverage
              </Button>
            </div>
          )}
          <p className="muted">
            For a shorter source interval, review its dates first in {zone},
            then return to check the full period. Overlapping intervals do not
            multiply cash.
          </p>
        </>
      )}
    </section>
  );
}

function Declare({
  org,
  account,
  scope,
  actor,
  data,
  editing,
  zone,
  cancel,
  saved,
}: Props & { data: Coverage; editing: Declared | null; cancel: () => void }) {
  // A correction must use the fingerprint of the exact original interval,
  // even when the check covers several shorter declarations.
  const declared = editing
    ? {
        ...scope,
        period_start: editing.period_start,
        period_end: editing.period_end,
      }
    : scope;
  const context = useResource<Coverage>(
    root(org) + '/coverage?' + scopeParams(declared),
  );
  const [kind, choose] = useState(editing?.source_type ?? '');
  const [batch, pick] = useState(editing?.batch_id ?? '');
  const [reference, describe] = useState(editing?.source_reference ?? '');
  const [reason, explain] = useState('');
  const [excluded, resolve] = useState('');
  const [reviewed, attest] = useState(false),
    [withdrawal, withdraw] = useState(false);
  const [err, fail] = useState('');
  const cmd = useDecision(actor, saved);
  if (context.err) return <Retry error={context.err} retry={context.reload} />;
  if (!context.data) return <Busy />;
  if (!editing && context.data.fingerprint !== data.fingerprint)
    return (
      <Retry
        error="The source record changed. Refresh the period before declaring coverage."
        retry={() => window.location.reload()}
      />
    );
  const fingerprint = context.data.fingerprint;
  const sources = editing ? context.data.sources : data.sources;
  const choices = sources.filter(
    (s) =>
      s.eligible &&
      ['completed', 'completed_with_errors'].includes(s.status) &&
      (s.posted > 0 || s.invalid > 0),
  );
  const selected = sources.find((s) => s.batch_id === batch);
  const statement = kind === 'statement';
  const invalid = statement && !withdrawal && !!selected?.invalid;
  function submit(e: React.FormEvent) {
    e.preventDefault();
    if (!kind || reference.trim().length < 5 || reason.trim().length < 5) {
      fail(
        'Choose the source and enter a reference and reason of at least five characters each.',
      );
      return;
    }
    if (
      statement &&
      !withdrawal &&
      !choices.some((s) => s.batch_id === batch)
    ) {
      fail(
        'Choose a completed statement with evidence for this account and interval.',
      );
      return;
    }
    if (invalid && excluded.trim().length < 5) {
      fail(
        'Do not attest unresolved exclusions. Document why each excluded row is not a cash movement.',
      );
      return;
    }
    if (!reviewed) {
      fail('Review the stated interval and evidence first.');
      return;
    }
    fail('');
    cmd.open({
      title: withdrawal
        ? 'Withdraw this declaration?'
        : editing
          ? 'Replace coverage evidence?'
          : 'Save coverage evidence?',
      url: root(org) + '/coverage',
      fingerprint,
      body: {
        ...declared,
        source_type: kind,
        source_reference: reference.trim(),
        reason: reason.trim(),
        ...(statement ? { batch_id: batch } : {}),
        ...(invalid
          ? { nonmovement_reason: excluded.trim() }
          : withdrawal && editing?.nonmovement_reason
            ? { nonmovement_reason: editing.nonmovement_reason }
            : {}),
        ...(editing ? { supersedes_id: editing.id, withdrawal } : {}),
      },
      facts: [
        ['Account', account.name],
        [
          'Interval',
          declared.period_start +
            ' to before ' +
            declared.period_end +
            ' · ' +
            zone,
        ],
        ['Reference', reference],
        ['Reviewed source', statement ? 'Statement ' + batch : 'Manual'],
        ['Reason', reason],
        ...(invalid ? [['Excluded rows', excluded] as [string, string]] : []),
      ],
      notice:
        'An operator decision is permanent. Prior evidence stays in the history.',
    });
  }
  return (
    <>
      <form className="rec-inset" onSubmit={submit} noValidate>
        <h3>
          {editing ? 'Correct coverage evidence' : 'Declare this interval'}
        </h3>
        <Facts
          items={[
            [
              account.name,
              declared.period_start +
                ' to before ' +
                declared.period_end +
                ' · ' +
                zone,
            ],
          ]}
        />
        {editing && (
          <label className="rec-ack">
            <input
              type="checkbox"
              checked={withdrawal}
              onChange={(e) => {
                withdraw(e.target.checked);
                choose(editing.source_type);
                pick(editing.batch_id ?? '');
                describe(editing.source_reference);
                attest(false);
              }}
            />
            Withdraw this declaration without replacing the interval
          </label>
        )}
        {!withdrawal && (
          <>
            <Selector
              label="Coverage source"
              value={kind}
              onChange={(v) => {
                choose(v);
                pick('');
                resolve('');
                attest(false);
              }}
            >
              <option value="">Choose evidence</option>
              <option value="manual">Manual records</option>
              <option value="statement">Reviewed statement</option>
            </Selector>
            {statement && (
              <>
                <Selector
                  label="Statement batch"
                  value={batch}
                  onChange={(v) => {
                    pick(v);
                    resolve('');
                    attest(false);
                  }}
                >
                  <option value="">Choose a statement</option>
                  {choices.map((s) => (
                    <option key={s.batch_id} value={s.batch_id}>
                      {s.batch_id.slice(0, 8)} · {s.posted} posted · {s.invalid}{' '}
                      invalid
                    </option>
                  ))}
                </Selector>
                {!choices.length && (
                  <p className="alert">
                    No completed statements on this page. A skipped duplicate
                    alone is not evidence of another interval.
                  </p>
                )}
                {selected && (
                  <p>
                    <Link href={'/o/' + org + '/imports/' + batch}>
                      Inspect statement rows
                    </Link>
                    . All owned postings must fall within the dates declared.
                  </p>
                )}
              </>
            )}
            <Field
              label="Source reference"
              id="rec-source"
              value={reference}
              autoComplete="off"
              minLength={5}
              maxLength={160}
              required
              onChange={(e) => describe(e.target.value)}
            />
            {invalid && (
              <>
                <p className="alert">
                  Check all {selected?.invalid} invalid rows. If any could
                  represent cash, leave coverage incomplete and investigate.
                </p>
                <Field
                  label="Why excluded rows are not movements"
                  id="rec-invalid"
                  required
                  minLength={5}
                  maxLength={300}
                  value={excluded}
                  onChange={(e) => resolve(e.target.value)}
                />
              </>
            )}
          </>
        )}
        <Field
          label="Coverage reason"
          id="rec-reason"
          required
          minLength={5}
          maxLength={300}
          value={reason}
          onChange={(e) => explain(e.target.value)}
        />
        <label className="rec-ack">
          <input
            type="checkbox"
            checked={reviewed}
            onChange={(e) => attest(e.target.checked)}
          />
          {withdrawal
            ? 'I reviewed the withdrawal and its reason.'
            : 'I reviewed this account and source interval, including exclusions and any periods with no activity.'}
        </label>
        <Msg message={err} />
        {cmd.message}
        <div className="actions">
          <Button disabled={cmd.busy}>Review coverage</Button>
          <Button variant="secondary" type="button" onClick={cancel}>
            Cancel
          </Button>
        </div>
      </form>
      {cmd.dialog}
    </>
  );
}
