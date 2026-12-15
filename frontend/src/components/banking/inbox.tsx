'use client';
import { useState } from 'react';
import type { FormEvent } from 'react';
import Link from 'next/link';
import {
  bankApi,
  bankConnection,
  bankEvidence,
  bankInbox,
  nativeValue,
  sourceOffset,
  pretty,
  pageQuery,
  states,
  decisionNames,
  validDecision,
  type Connection,
  type EventRow,
  type EventHistory,
  type EventDetail,
  type Outcome,
  type Decision,
  type Page,
} from '@/lib/banking';
import { usePrivateGet } from '../report-resource';
import { ApiFailure } from '@/lib/api';
import { Selector, Modal } from '../finance-shared';
import { Button } from '../ui';
import {
  Result,
  Shell,
  Environment,
  Facts,
  Pager,
  CmdError,
  command,
  useCommand,
  values,
  txt,
} from './shared';
type Events = Page<EventRow> & {
  totals: { currency: string; amount: string; count: number }[];
};
export function BankReviewInbox({
  org,
  id,
  account,
}: {
  org: string;
  id: string;
  account: string;
}) {
  return (
    <Shell
      org={org}
      title="Bank review inbox"
      sub="Review evidence in its original currency. Fetching data never posts it."
    >
      {() => <Inbox org={org} id={id} account={account} />}
    </Shell>
  );
}
function Inbox({
  org,
  id,
  account,
}: {
  org: string;
  id: string;
  account: string;
}) {
  const path = bankApi(org) + '/connections/' + encodeURIComponent(id);
  const connection = usePrivateGet<Connection>(path),
    [status, filter] = useState(''),
    [cursor, next] = useState('');
  const data = usePrivateGet<Events>(
    connection.data
      ? path + '/inbox' + pageQuery(cursor, { status, account_id: account })
      : null,
  );
  return (
    <>
      <Link href={bankConnection(org, id)}>← Connection details</Link>
      <Result load={connection}>
        {(c) => (
          <>
            <div>
              <Environment mode={c.mode} />
            </div>
            {account && (
              <p>
                Filter: one reviewed{' '}
                <Link href={'/o/' + org + '/accounts/' + account}>
                  financial account
                </Link>
                . <Link href={bankInbox(org, id)}>Show all accounts</Link>
              </p>
            )}
            <div className="bank-row">
              <Selector
                label="Review status"
                value={status}
                onChange={(v) => {
                  filter(v);
                  next('');
                }}
              >
                <option value="">All review states</option>
                {states.map((s) => (
                  <option key={s} value={s}>
                    {pretty(s)}
                  </option>
                ))}
              </Selector>
              <Button variant="secondary" onClick={data.refresh}>
                Refresh inbox
              </Button>
            </div>
            <Result load={data}>
              {(p) => (
                <section className="card bank-section">
                  <h2>Normalized evidence</h2>
                  <p>
                    {p.total} matching {p.total === 1 ? 'event' : 'events'}{' '}
                    across this filter. Native totals describe source events,
                    not net cash.
                  </p>
                  {p.totals?.length > 0 && (
                    <Facts
                      values={p.totals.map((g) => [
                        g.currency + ' · ' + g.count + ' events',
                        nativeValue(g.currency, g.amount),
                      ])}
                    />
                  )}
                  {!p.items.length ? (
                    <p>
                      No events in this view. A completed fetch with no events
                      does not prove full coverage.
                    </p>
                  ) : (
                    <ul className="bank-list">
                      {p.items.map((x) => (
                        <li key={x.id}>
                          <div className="bank-row">
                            <div>
                              <Link href={bankEvidence(org, id, x.id)}>
                                {x.description || 'Source change'} · v
                                {x.version}
                              </Link>
                              <p>
                                {pretty(x.change)} · {pretty(x.status)} ·{' '}
                                {x.effective_date ||
                                  'Effective date not provided'}
                              </p>
                            </div>
                            <b className="bank-money">
                              {nativeValue(x.currency, x.amount)}
                            </b>
                          </div>
                        </li>
                      ))}
                    </ul>
                  )}
                  <Pager page={p} cursor={cursor} go={next} label="events" />
                </section>
              )}
            </Result>
          </>
        )}
      </Result>
    </>
  );
}
export function BankSourceEvidence({
  org,
  id,
  event,
}: {
  org: string;
  id: string;
  event: string;
}) {
  return (
    <Shell
      org={org}
      title="Bank source evidence"
      sub="An immutable provider observation, not proof of a posted movement."
    >
      {(a) => (
        <Evidence org={org} id={id} event={event} write={a.role !== 'viewer'} />
      )}
    </Shell>
  );
}
function Evidence({
  org,
  id,
  event,
  write,
}: {
  org: string;
  id: string;
  event: string;
  write: boolean;
}) {
  const path = bankApi(org) + '/connections/' + encodeURIComponent(id),
    url = path + '/inbox/' + encodeURIComponent(event),
    c = usePrivateGet<Connection>(path),
    row = usePrivateGet<EventDetail>(c.data ? url : null);
  const [review, show] = useState<EventDetail | null>(null),
    [notice, say] = useState('');
  function refresh() {
    show(null);
    row.refresh();
  }
  return (
    <>
      <Link href={bankInbox(org, id)}>← Review inbox</Link>
      <Result load={c}>
        {(conn) => (
          <Result load={row}>
            {(r) => (
              <>
                <section className="card bank-section bank-lead">
                  <div className="bank-row">
                    <h2>{r.description || 'Provider observation'}</h2>
                    <Environment mode={conn.mode} />
                  </div>
                  <Facts
                    values={[
                      ['Review state', pretty(r.status)],
                      ['Provider change', pretty(r.change)],
                      [
                        'Signed native amount',
                        nativeValue(r.currency, r.amount),
                      ],
                      [
                        'Provider sign before normalization',
                        nativeValue(r.currency, r.source_amount ?? null),
                      ],
                      [
                        'Native currency decimal places',
                        r.native_minor_units ?? 'Not recorded',
                      ],
                      ['Effective date', r.effective_date],
                      ['Precision', pretty(r.precision)],
                      [
                        'Effective timestamp (UTC)',
                        r.effective_timestamp ||
                          'Not provided; do not infer intraday order',
                      ],
                      [
                        'Original source UTC offset',
                        sourceOffset(r.precision, r.source_utc_offset),
                      ],
                      ['Evidence version', r.version],
                    ]}
                  />
                  {r.issue && (
                    <p className="bank-caution">
                      Evidence issue: {pretty(r.issue)}.
                    </p>
                  )}
                  {r.pending_event_id && (
                    <Link href={bankEvidence(org, id, r.pending_event_id)}>
                      Inspect related pending evidence
                    </Link>
                  )}
                  {r.pending && (
                    <p className="bank-caution">
                      Pending authorization. This is not posted cash and cannot
                      be approved.
                    </p>
                  )}
                  {[
                    'removed',
                    'disputed',
                    'correction_required',
                    'metadata_changed',
                    'corrected',
                  ].includes(r.status) && (
                    <p className="bank-caution">
                      A provider change is not a refund. Existing postings
                      remain until a separately reviewed correction is
                      permitted. Active financial links may block compensation.
                    </p>
                  )}
                  {r.blocking_reason && (
                    <p role="status" className="bank-caution">
                      {pretty(r.blocking_reason)}
                    </p>
                  )}
                  {r.financial_account_id && (
                    <Link
                      href={'/o/' + org + '/accounts/' + r.financial_account_id}
                    >
                      Open financial account
                    </Link>
                  )}
                  {r.latest_outcome && (
                    <>
                      <h3>Latest review decision</h3>
                      <Facts
                        values={[
                          ['Decision', pretty(r.latest_outcome.action)],
                          ['Review reason', r.latest_outcome.reason],
                          ['Recorded at', r.latest_outcome.created_at],
                        ]}
                      />
                      {r.latest_outcome.movement_id && (
                        <Link
                          href={
                            '/o/' +
                            org +
                            '/transactions/' +
                            r.latest_outcome.movement_id
                          }
                        >
                          Open linked posting
                        </Link>
                      )}
                    </>
                  )}
                  {notice && <p role="status">{notice}</p>}
                  <div className="bank-actions">
                    {write &&
                      r.can_review !== false &&
                      r.allowed_actions?.some((k) =>
                        Object.hasOwn(decisionNames, k),
                      ) && (
                        <Button onClick={() => show(r)}>Review decision</Button>
                      )}
                    <Button variant="secondary" onClick={refresh}>
                      Refresh evidence
                    </Button>
                  </div>
                </section>
                <section className="card bank-section">
                  <h2>Possible duplicate postings</h2>
                  <p>
                    Matching amounts or descriptions do not establish a
                    duplicate. Compare the account, date and source before
                    choosing.
                  </p>
                  {r.candidates.length ? (
                    <ul className="bank-list">
                      {r.candidates.map((x) => (
                        <li key={x.id}>
                          <Link href={'/o/' + org + '/transactions/' + x.id}>
                            {x.description || 'Open posting'}
                          </Link>
                          <p>
                            {nativeValue(x.currency, x.amount)} ·{' '}
                            {x.effective_at} · {pretty(x.source_type)} ·{' '}
                            {pretty(x.status)}
                          </p>
                        </li>
                      ))}
                    </ul>
                  ) : (
                    <p>No candidates reported.</p>
                  )}
                  {r.candidates_truncated && (
                    <p>
                      Only the first 20 candidates are shown. Do not choose an
                      unverified match.
                    </p>
                  )}
                </section>
                <VersionHistory org={org} id={id} url={url} event={r} />

                {review && write && (
                  <DecisionDialog
                    org={org}
                    url={url}
                    item={review}
                    onClose={() => show(null)}
                    refresh={refresh}
                    done={(o) => {
                      say(
                        'Recorded decision: ' + decisionNames[o.action] + '.',
                      );
                      refresh();
                    }}
                  />
                )}
              </>
            )}
          </Result>
        )}
      </Result>
    </>
  );
}

function VersionHistory({
  org,
  id,
  url,
  event,
}: {
  org: string;
  id: string;
  url: string;
  event: EventDetail;
}) {
  const [open, setOpen] = useState(false),
    [cursor, go] = useState('');
  const list = usePrivateGet<Page<EventHistory>>(
    open && event.history_total > event.history.length
      ? url + '/history' + pageQuery(cursor)
      : null,
  );
  const rows = (items: EventHistory[]) =>
    items.length ? (
      <ul className="bank-list">
        {items.map((x) => (
          <li key={x.id}>
            <Link href={bankEvidence(org, id, x.id)}>
              Version {x.version} · {pretty(x.change)}
            </Link>{' '}
            · {x.effective_date || 'Date not provided'} · {x.created_at}
            {x.pending ? ' · pending' : ''}
            {x.issue ? ' · ' + pretty(x.issue) : ''}
          </li>
        ))}
      </ul>
    ) : (
      <p>No versions reported.</p>
    );
  return (
    <details className="card" onToggle={(e) => setOpen(e.currentTarget.open)}>
      <summary>Source history</summary>
      {event.history_total > event.history.length && open ? (
        <Result load={list}>
          {(p) => (
            <>
              {rows(p.items)}
              <Pager page={p} cursor={cursor} go={go} label="versions" />
            </>
          )}
        </Result>
      ) : (
        <>
          <p>
            {event.history.length} shown of {event.history_total} versions.
          </p>
          {rows(event.history)}
        </>
      )}
    </details>
  );
}
function DecisionDialog({
  org,
  url,
  item,
  onClose,
  done,
  refresh,
}: {
  org: string;
  url: string;
  item: EventDetail;
  onClose: () => void;
  done: (x: Outcome) => void;
  refresh: () => void;
}) {
  const [decision, choose] = useState<Decision | ''>(''),
    [target, pick] = useState('');
  const cmd = useCommand();
  function submit(e: FormEvent<HTMLFormElement>) {
    const d = values(e);
    if (!validDecision(item, decision, target)) return;
    const body = {
      action: decision,
      reason: txt(d, 'reason'),
      ...(decision === 'duplicate' ? { target_id: target } : {}),
    };
    void cmd.run(
      JSON.stringify([item.etag, body]),
      (k, s) => command<Outcome>(url + '/decisions', body, k, s, item.etag),
      done,
    );
  }
  const stale =
    !!cmd.error &&
    'status' in cmd.error &&
    [409, 412].includes(cmd.error.status as number);
  return (
    <Modal title="Review one bank event" onClose={onClose}>
      <p>
        <b>1 event</b> · version {item.version} ·{' '}
        {nativeValue(item.currency, item.amount)} ·{' '}
        {item.effective_date || 'No effective date'}.
      </p>
      <form className="bank-form" onSubmit={submit}>
        <Selector
          label="Decision"
          value={decision}
          onChange={(v) => {
            choose(v as Decision);
            pick('');
          }}
        >
          <option value="">Choose an action</option>
          {item.allowed_actions
            .filter((k) => Object.hasOwn(decisionNames, k))
            .map((x) => (
              <option key={x} value={x}>
                {decisionNames[x]}
              </option>
            ))}
        </Selector>
        {decision === 'duplicate' && (
          <>
            <Selector
              label="Matching posted movement"
              value={target}
              onChange={pick}
            >
              <option value="">Choose reviewed candidate</option>
              {item.candidates
                .filter((c) => c.status === 'posted')
                .map((x) => (
                  <option key={x.id} value={x.id}>
                    {x.description} · {nativeValue(x.currency, x.amount)} ·{' '}
                    {x.effective_at}
                  </option>
                ))}
            </Selector>
            {target && (
              <Link href={'/o/' + org + '/transactions/' + target}>
                Inspect selected movement
              </Link>
            )}
          </>
        )}
        {decision === 'compensate' &&
          (item.compensation_preview ? (
            <>
              <p>
                <strong>
                  Proposed signed correction:{' '}
                  {nativeValue(
                    item.compensation_preview.currency,
                    item.compensation_preview.amount,
                  )}
                </strong>
              </p>
              <Link
                href={
                  '/o/' +
                  org +
                  '/transactions/' +
                  encodeURIComponent(item.compensation_preview.movement_id)
                }
              >
                Inspect original owned posting
              </Link>
            </>
          ) : (
            <p className="bank-caution">
              The original posting and exact correction amount are not
              available. Refresh and review; no correction can be submitted.
            </p>
          ))}
        {decision && (
          <p className="bank-caution">
            {decision === 'compensate'
              ? 'A new opposite movement is requested on the correction date, not a refund. Earlier history is retained.'
              : decision === 'distinct' || decision === 'approve'
                ? 'This creates one signed ledger posting, subject to current authority, financial guards and FX policy.'
                : 'No new cash movement is requested.'}
          </p>
        )}
        <label className="field">
          Decision reason
          <input
            className="input"
            required
            minLength={5}
            maxLength={300}
            name="reason"
          />
        </label>
        <Button
          disabled={cmd.busy || stale || !validDecision(item, decision, target)}
        >
          Confirm decision
        </Button>
      </form>
      <CmdError error={cmd.error} refresh={refresh} />
      {cmd.error instanceof ApiFailure &&
        cmd.error.detail.blocking_links?.map((link) => (
          <p key={link.settlement_id}>
            <Link
              href={
                '/o/' +
                org +
                '/obligations/' +
                encodeURIComponent(link.obligation_id)
              }
            >
              Inspect blocking obligation allocation
            </Link>
          </p>
        ))}
    </Modal>
  );
}
