'use client';
import { useState } from 'react';
import type { FormEvent } from 'react';
import Link from 'next/link';
import {
  bankApi,
  bankInbox,
  bankHome,
  pageQuery,
  pretty,
  sameNativeAccount,
  canReconnect,
  availableConsent,
  type Capabilities,
  type Connection,
  type ExternalAccount,
  type EventRow,
  type Job,
  type Page,
  type Schedule,
} from '@/lib/banking';
import type { List } from '@/lib/accounts';
import { Button } from '../ui';
import { Modal } from '../finance-shared';
import { usePrivateGet } from '../report-resource';
import {
  Shell,
  Result,
  Facts,
  Pager,
  Environment,
  Password,
  reauth,
  takePassword,
  CmdError,
  command,
  useCommand,
  values,
  txt,
  type Access,
} from './shared';
import { ConsentDialog } from './consent';
export function ConnectionDetail({ org, id }: { org: string; id: string }) {
  return (
    <Shell
      org={org}
      title="Connection details"
      sub="Provider access, financial account mapping and fetch history are tracked separately."
    >
      {(a) => <Detail org={org} id={id} access={a} />}
    </Shell>
  );
}
function Detail({
  org,
  id,
  access,
}: {
  org: string;
  id: string;
  access: Access;
}) {
  const path = bankApi(org) + '/connections/' + encodeURIComponent(id),
    r = usePrivateGet<Connection>(path, 20000);
  const [disconnect, setDisconnect] = useState<Connection | null>(null),
    [reconnect, setReconnect] = useState<Connection | null>(null),
    [notice, say] = useState(''),
    [cycle, advance] = useState(0);
  const caps = usePrivateGet<Capabilities>(
    reconnect ? bankApi(org) + '/capabilities' : null,
  );
  function refresh() {
    advance((i) => i + 1);
    r.refresh();
  }
  return (
    <>
      <Link href={bankHome(org)}>← All connections</Link>
      <Result load={r}>
        {(c) => (
          <>
            <section className="card bank-section bank-lead">
              <div className="bank-row">
                <h2>Connection health</h2>
                <Environment mode={c.mode} />
              </div>
              <Facts
                values={[
                  ['Access state', pretty(c.state)],
                  ['Last fetch attempt', c.last_attempt_at],
                  ['Last successful fetch', c.last_success_at],
                  ['Provider last updated', c.provider_updated_at],
                  [
                    'Consent expiry from provider',
                    c.consent_expires_at || 'Unknown',
                  ],
                  ['Access generation', c.generation],
                  ['Remote revocation', pretty(c.remote_revocation)],
                ]}
              />
              {c.last_error && (
                <p className="bank-caution">
                  Provider issue: {pretty(c.last_error)}.
                </p>
              )}
              <p>
                Fetched evidence is not posted cash. A matching balance or
                completed fetch does not prove coverage.
              </p>
              <div className="bank-actions">
                <Link className="btn btn-primary" href={bankInbox(org, c.id)}>
                  Review inbox
                </Link>
                {access.role === 'owner' && canReconnect(c) && (
                  <Button variant="secondary" onClick={() => setReconnect(c)}>
                    Reconnect
                  </Button>
                )}
                {access.role === 'owner' &&
                  c.mode === 'plaid_sandbox' &&
                  c.state === 'revoked' &&
                  c.remote_revocation === 'confirmed' && (
                    <p>
                      This Plaid item was removed. Its earlier evidence remains
                      available, but the old connection cannot be renewed.{' '}
                      <Link href={bankHome(org)}>Start a new connection</Link>{' '}
                      from Bank connections, then review each account mapping
                      again. The old fetch cursor will not be used.
                    </p>
                  )}
                {access.role === 'owner' &&
                  ['active', 'degraded', 'reconnect_required'].includes(
                    c.state,
                  ) && (
                    <Button
                      variant="secondary"
                      onClick={() => setDisconnect(c)}
                    >
                      Disconnect
                    </Button>
                  )}
                <Button variant="secondary" onClick={refresh}>
                  Refresh connection
                </Button>
              </div>
            </section>
            {notice && <p role="status">{notice}</p>}
            <Backlog org={org} c={c} path={path} key={'backlog' + cycle} />
            <Mappings
              key={'accounts' + cycle}
              org={org}
              path={path}
              c={c}
              owner={access.role === 'owner'}
              reload={refresh}
            />
            <Timeline
              key={'timeline' + cycle}
              path={path}
              c={c}
              access={access}
            />
            {access.role === 'owner' && (
              <SchedulePanel path={path} org={org} c={c} />
            )}
            {disconnect && access.role === 'owner' && (
              <Disconnect
                org={org}
                c={disconnect}
                path={path}
                close={() => setDisconnect(null)}
                done={(x) => {
                  setDisconnect(null);
                  say(
                    'Local access: ' +
                      pretty(x.state) +
                      '. Remote revocation: ' +
                      pretty(x.remote_revocation) +
                      '.',
                  );
                  refresh();
                }}
              />
            )}
            {reconnect && access.role === 'owner' && (
              <Result load={caps}>
                {(cap) =>
                  availableConsent(cap, 'owner') &&
                  cap.mode === reconnect.mode ? (
                    <ConsentDialog
                      org={org}
                      capability={cap}
                      reconnect={reconnect}
                      onClose={() => setReconnect(null)}
                      done={() => {
                        setReconnect(null);
                        refresh();
                      }}
                    />
                  ) : (
                    <p role="alert">
                      The original provider is not available in this workspace.
                      No reconnect was started.{' '}
                      <Button
                        variant="secondary"
                        onClick={() => setReconnect(null)}
                      >
                        Close
                      </Button>
                    </p>
                  )
                }
              </Result>
            )}
          </>
        )}
      </Result>
    </>
  );
}

function Backlog({
  org,
  c,
  path,
}: {
  org: string;
  c: Connection;
  path: string;
}) {
  const [open, setOpen] = useState(false);
  const status = (key: string) =>
    open ? path + '/inbox?limit=1&status=' + key : null;
  const pending = usePrivateGet<Page<EventRow>>(status('pending')),
    possible = usePrivateGet<Page<EventRow>>(status('needs_review')),
    corrections = usePrivateGet<Page<EventRow>>(status('correction_required'));
  return (
    <details className="card" onToggle={(e) => setOpen(e.currentTarget.open)}>
      <summary>Review backlog</summary>
      {open && (
        <div className="bank-section">
          <p>
            Separate current counts; neither a fetch nor an empty queue proves
            the ledger is complete.
          </p>
          {(
            [
              ['Pending authorizations', pending],
              ['Possible duplicates', possible],
              ['Corrections requiring review', corrections],
            ] as const
          ).map(([label, r]) => (
            <Result key={label} load={r}>
              {(p) => (
                <p>
                  {label}: <b>{p.total}</b>
                </p>
              )}
            </Result>
          ))}
          <Link href={bankInbox(org, c.id)}>Open all review states</Link>
        </div>
      )}
    </details>
  );
}
function Disconnect({
  org,
  c,
  path,
  close,
  done,
}: {
  org: string;
  c: Connection;
  path: string;
  close: () => void;
  done: (c: Connection) => void;
}) {
  const act = useCommand();
  function submit(e: FormEvent<HTMLFormElement>) {
    const d = values(e);
    let pw = takePassword(e.currentTarget);
    const body = { reason: txt(d, 'reason'), confirm: true };
    void act.run(
      JSON.stringify([c.etag, body]),
      async (k, s) => {
        try {
          await reauth(org, pw, s);
        } finally {
          pw = '';
        }
        return command<Connection>(path + '/disconnect', body, k, s, c.etag);
      },
      done,
    );
  }
  return (
    <Modal title="Disconnect this connection?" onClose={close}>
      <p>
        Stop future fetches and scheduling. Existing financial movements and
        normalized history stay unchanged. Remote revocation can remain pending.
      </p>
      <form className="bank-form" onSubmit={submit}>
        <label className="field">
          Disconnect reason
          <input
            className="input"
            name="reason"
            minLength={5}
            maxLength={300}
            required
          />
        </label>
        <Password />
        <Button variant="danger" disabled={act.busy}>
          Confirm disconnect
        </Button>
      </form>
      <CmdError error={act.error} />
    </Modal>
  );
}
function Mappings({
  org,
  path,
  c,
  owner,
  reload,
}: {
  org: string;
  path: string;
  c: Connection;
  owner: boolean;
  reload: () => void;
}) {
  const [cursor, next] = useState(''),
    [editing, edit] = useState<{
      account: ExternalAccount;
      c: Connection;
      unmap: boolean;
    } | null>(null);
  const accounts = usePrivateGet<Page<ExternalAccount>>(
    path + '/accounts' + pageQuery(cursor),
  );
  return (
    <section className="card bank-section">
      <h2>Account mapping</h2>
      <p>
        Choose an existing Finora bank account in the same currency. Names,
        masks and balances are not proof of identity. To move a mapping, unmap
        it explicitly first.
      </p>
      <Result load={accounts}>
        {(p) => (
          <>
            {p.items.length ? (
              <ul className="bank-list">
                {p.items.map((a) => (
                  <li key={a.id}>
                    <div className="bank-row">
                      <div>
                        <strong>{a.label}</strong>{' '}
                        {a.mask && <small>ending {a.mask}</small>} ·{' '}
                        {a.currency || 'Currency unknown'}
                        <p>
                          {!a.supported ? (
                            'Unsupported account'
                          ) : !a.active ? (
                            'Inactive'
                          ) : a.financial_account_id ? (
                            <Link
                              href={
                                '/o/' +
                                org +
                                '/accounts/' +
                                a.financial_account_id
                              }
                            >
                              Mapped financial account
                            </Link>
                          ) : (
                            'Not mapped'
                          )}{' '}
                          · {pretty(a.account_kind)}
                        </p>
                      </div>
                      {owner &&
                        a.supported &&
                        a.active &&
                        ['active', 'degraded'].includes(c.state) && (
                          <div className="bank-actions">
                            {!a.financial_account_id && (
                              <Button
                                variant="secondary"
                                onClick={() =>
                                  edit({ account: a, c, unmap: false })
                                }
                              >
                                Map account
                              </Button>
                            )}
                            {a.financial_account_id && (
                              <Button
                                variant="secondary"
                                onClick={() =>
                                  edit({ account: a, c, unmap: true })
                                }
                              >
                                Unmap account
                              </Button>
                            )}
                          </div>
                        )}
                    </div>
                    {!a.supported && (
                      <Link href={'/o/' + org + '/imports'}>
                        Use statement imports instead
                      </Link>
                    )}
                  </li>
                ))}
              </ul>
            ) : (
              <p>No external accounts are available.</p>
            )}
            <Pager
              page={p}
              cursor={cursor}
              go={next}
              label="external accounts"
            />
          </>
        )}
      </Result>
      {editing && owner && (
        <MapDialog
          org={org}
          path={path}
          c={editing.c}
          item={editing.account}
          unmap={editing.unmap}
          close={() => edit(null)}
          done={() => {
            edit(null);
            reload();
          }}
        />
      )}
    </section>
  );
}
function MapDialog({
  org,
  path,
  c,
  item,
  unmap,
  close,
  done,
}: {
  org: string;
  path: string;
  c: Connection;
  item: ExternalAccount;
  unmap: boolean;
  close: () => void;
  done: () => void;
}) {
  const [cursor, next] = useState(''),
    [selected, select] = useState('');
  const accounts = usePrivateGet<List>(
    unmap ? null : '/organizations/' + org + '/accounts' + pageQuery(cursor),
  );
  const act = useCommand();
  function submit(e: FormEvent<HTMLFormElement>) {
    const d = values(e);
    let pw = takePassword(e.currentTarget);
    const body = {
      external_account_id: item.id,
      financial_account_id: unmap ? null : selected,
      reason: txt(d, 'reason'),
    };
    if (!unmap && !selected) return;
    void act.run(
      JSON.stringify([body, c.etag]),
      async (k, s) => {
        try {
          await reauth(org, pw, s);
        } finally {
          pw = '';
        }
        return command(path + '/account-mappings', body, k, s, c.etag);
      },
      done,
    );
  }
  return (
    <Modal
      title={unmap ? 'Unmap account' : 'Map external account'}
      onClose={close}
    >
      <p>
        {item.label} · {item.currency}. Opening stock and prior postings will
        not change.
      </p>
      <form className="bank-form" onSubmit={submit}>
        {!unmap && (
          <>
            <Result load={accounts}>
              {(p) => (
                <>
                  <label className="field">
                    Financial account
                    <select
                      aria-label="Financial account"
                      className="input"
                      required
                      value={selected}
                      onChange={(e) => select(e.target.value)}
                    >
                      <option value="">
                        Choose a matching native bank account
                      </option>
                      {p.items
                        .filter((local) => sameNativeAccount(item, local))
                        .map((local) => (
                          <option key={local.id} value={local.id}>
                            {local.name} ({local.currency}) · opening{' '}
                            {local.opening_on}
                          </option>
                        ))}
                    </select>
                  </label>
                  {cursor && (
                    <Button
                      type="button"
                      variant="secondary"
                      onClick={() => {
                        next('');
                        select('');
                      }}
                    >
                      First account page
                    </Button>
                  )}
                  {p.meta.next_cursor && (
                    <Button
                      type="button"
                      variant="secondary"
                      onClick={() => {
                        next(p.meta.next_cursor!);
                        select('');
                      }}
                    >
                      More financial accounts
                    </Button>
                  )}
                </>
              )}
            </Result>
            <Link
              href={
                '/o/' +
                org +
                '/accounts/new?from_connection=' +
                encodeURIComponent(c.id)
              }
            >
              Create a financial account with a reviewed opening
            </Link>
          </>
        )}
        <label className="field">
          Mapping reason
          <input
            name="reason"
            className="input"
            minLength={5}
            maxLength={300}
            required
          />
        </label>
        <Password />
        <Button disabled={act.busy || (!unmap && !selected)}>
          {unmap ? 'Confirm unmapping' : 'Confirm mapping'}
        </Button>
      </form>
      <CmdError error={act.error} />
    </Modal>
  );
}
function Timeline({
  path,
  c,
  access,
}: {
  path: string;
  c: Connection;
  access: Access;
}) {
  const [cursor, next] = useState(''),
    [selection, inspect] = useState(''),
    [note, say] = useState('');
  const jobs = usePrivateGet<Page<Job>>(
      path + '/sync-jobs' + pageQuery(cursor),
      8000,
    ),
    one = usePrivateGet<Job>(
      selection ? path + '/sync-jobs/' + encodeURIComponent(selection) : null,
      4000,
    );
  const act = useCommand();
  return (
    <section className="card bank-section">
      <div className="bank-row">
        <h2>Sync timeline</h2>
        {['active', 'degraded'].includes(c.state) &&
          (access.role === 'owner' ||
            (access.role === 'editor' && c.delegated_sync)) && (
            <Button
              disabled={act.busy}
              onClick={() =>
                void act.run(
                  'sync:' + c.id + ':' + c.etag,
                  (k, s) => command<Job>(path + '/sync', {}, k, s, c.etag),
                  (j) => {
                    say(
                      'Fetch request: ' +
                        pretty(j.state) +
                        '. No cash was posted.',
                    );
                    inspect(j.id);
                    jobs.refresh();
                  },
                )
              }
            >
              Request sync
            </Button>
          )}
      </div>
      {note && <p role="status">{note}</p>}
      <CmdError error={act.error} refresh={jobs.refresh} />
      <Result load={jobs}>
        {(p) => (
          <>
            {p.items.length ? (
              <ul className="bank-list">
                {p.items.map((j) => (
                  <li key={j.id}>
                    <div className="bank-row">
                      <div>
                        <strong>{pretty(j.state)}</strong> · {pretty(j.origin)}
                        <p>
                          {j.created_at} · {j.fetched} fetched · {j.staged}{' '}
                          staged
                        </p>
                      </div>
                      <Button variant="secondary" onClick={() => inspect(j.id)}>
                        Job details
                      </Button>
                    </div>
                  </li>
                ))}
              </ul>
            ) : (
              <p>No fetch requests yet.</p>
            )}
            <Pager page={p} cursor={cursor} go={next} label="jobs" />
          </>
        )}
      </Result>
      {selection && (
        <Modal title="Sync job details" onClose={() => inspect('')}>
          <Result load={one}>
            {(j) => (
              <Facts
                values={[
                  ['State', pretty(j.state)],
                  ['Requested', j.created_at],
                  ['Finished', j.completed_at],
                  ['Attempts', j.attempts],
                  ['Fetched', j.fetched],
                  ['Staged', j.staged],
                  [
                    'Error',
                    j.error_code ? pretty(j.error_code) : 'None reported',
                  ],
                ]}
              />
            )}
          </Result>
          <p>
            Counts refer to provider evidence, not accepted ledger postings.
          </p>
        </Modal>
      )}
    </section>
  );
}
function SchedulePanel({
  org,
  path,
  c,
}: {
  org: string;
  path: string;
  c: Connection;
}) {
  const data = usePrivateGet<Schedule>(path + '/schedule'),
    [review, setReview] = useState<Schedule | null>(null),
    cmd = useCommand();
  function submit(e: FormEvent<HTMLFormElement>) {
    const d = values(e);
    if (!review) return;
    let pw = takePassword(e.currentTarget);
    const body = {
      enabled: d.get('enabled') === 'on',
      interval_hours: Number(txt(d, 'interval')),
      reason: txt(d, 'reason'),
    };
    void cmd.run(
      JSON.stringify([body, review.revision]),
      async (k, s) => {
        try {
          await reauth(org, pw, s);
        } finally {
          pw = '';
        }
        return command<Schedule>(
          path + '/schedule',
          body,
          k,
          s,
          review.revision,
          'PATCH',
        );
      },
      () => {
        setReview(null);
        data.refresh();
      },
    );
  }
  return (
    <details className="card">
      <summary>Automatic fetch schedule</summary>
      <Result load={data}>
        {(x) => (
          <div className="bank-section">
            <Facts
              values={[
                ['Schedule', x.enabled ? 'Enabled' : 'Off'],
                [
                  'Interval',
                  x.enabled ? x.interval_hours + ' hours' : 'Not polling',
                ],
                ['Next eligible fetch', x.next_due_at],
                ['Paused reason', pretty(x.paused_reason)],
              ]}
            />
            <p>
              Fetching does not authorize posting or guarantee provider
              freshness.
            </p>
            {['active', 'degraded'].includes(c.state) && (
              <div>
                <Button variant="secondary" onClick={() => setReview(x)}>
                  Edit schedule
                </Button>
              </div>
            )}
          </div>
        )}
      </Result>
      {review && (
        <Modal
          title="Change automatic fetch schedule"
          onClose={() => setReview(null)}
        >
          <form className="bank-form" onSubmit={submit}>
            <label>
              <input
                type="checkbox"
                name="enabled"
                defaultChecked={review.enabled}
              />
              Enable automatic fetch
            </label>
            <label className="field">
              Fetch interval
              <select
                className="input"
                name="interval"
                defaultValue={review.interval_hours || 24}
              >
                {[6, 12, 24].map((h) => (
                  <option value={h} key={h}>
                    {h} hours
                  </option>
                ))}
              </select>
            </label>
            <label className="field">
              Schedule reason
              <input
                className="input"
                name="reason"
                minLength={5}
                maxLength={300}
                required
              />
            </label>
            <Password />
            <Button disabled={cmd.busy}>Confirm schedule</Button>
          </form>
          <CmdError error={cmd.error} />
        </Modal>
      )}
    </details>
  );
}
