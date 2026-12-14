'use client';
import { useState, useEffect } from 'react';
import Link from 'next/link';
import { api, ApiFailure } from '@/lib/api';
import { DependencyList } from './obligation-dependencies';
import type { LinkPage } from '@/lib/obligations';
import {
  Batch,
  Page,
  Mapping,
  Row,
  active,
  url,
  href,
  approval,
} from '@/lib/imports';
import { useResource, useMutation } from './txn-shared';
import { Cap, Busy, Msg, Selector, Modal, useRole } from './finance-shared';
import { Button } from './ui';
import { AppShell } from './app-shell';

type Change = (verb: string, data: Record<string, unknown>) => Promise<void>;
function MappingForm({
  b,
  org,
  apply,
  decisions,
}: {
  b: Batch;
  org: string;
  apply: Change;
  decisions: Record<string, unknown>;
}) {
  const templates = useResource<Page<Mapping>>(
    '/organizations/' + org + '/import-mappings',
  );
  const [template, select] = useState(''),
    [name, title] = useState('Statement'),
    [sheet, sheetSet] = useState(''),
    [header, head] = useState('1'),
    [del, delSet] = useState(b.structure.suggested_delimiter || ','),
    [fmt, dateFmt] = useState('iso_date'),
    [zone, zoneSet] = useState('UTC'),
    [decimal, dec] = useState('.'),
    [group, grp] = useState(''),
    [scheme, schemeSet] = useState(''),
    [sign, signSet] = useState('normal'),
    [currency, assume] = useState(false),
    [split, switchSplit] = useState(false);
  const [cols, col] = useState<Record<string, string>>({
    date: '1',
    description: '2',
    amount: '3',
    external_id: '',
    currency: '',
    debit: '',
    credit: '',
    row_type: '',
    counterparty: '',
  });
  const sheets = b.structure.worksheets || [];
  const [archive, setArchive] = useState(false);
  const ls = (
    label: string,
    val: string,
    fn: (s: string) => void,
    options: [string, string][],
  ) => (
    <Selector label={label} value={val} onChange={fn}>
      {options.map(([v, n]) => (
        <option key={v} value={v}>
          {n}
        </option>
      ))}
    </Selector>
  );
  return (
    <form
      className="card import-form"
      onSubmit={(e) => {
        e.preventDefault();
        const columns = Object.fromEntries(
          Object.entries(cols)
            .filter(
              ([k, v]) =>
                v !== '' &&
                (split ? k !== 'amount' : !['debit', 'credit'].includes(k)),
            )
            .map(([k, v]) => [k, parseInt(v, 10) - 1]),
        );
        void apply('preview', {
          ...(template
            ? { mapping_id: template }
            : {
                inline_mapping: {
                  name,
                  columns,
                  sheet: sheet || (sheets.length === 1 ? sheets[0] : ''),
                  header: parseInt(header, 10),
                  delimiter: del,
                  encoding: 'utf-8',
                  date_format: fmt,
                  timezone: zone,
                  decimal,
                  grouping: group,
                  sign,
                  scheme,
                  assume_currency: currency,
                },
              }),
          decisions,
          archive_template: archive,
        });
      }}
    >
      <h2>Map statement columns</h2>
      <p>
        Step 2 of 3 · Choose the worksheet and how to read the file. No
        movements are posted here.
      </p>
      <Selector label="Saved mapping" value={template} onChange={select}>
        <option value="">New mapping version</option>
        {templates.data?.items
          .filter((x) => x.format === b.format)
          .map((x) => (
            <option key={x.id} value={x.id}>
              {x.name} v{x.version}
            </option>
          ))}
      </Selector>
      {template ? (
        <label>
          <input
            type="checkbox"
            checked={archive}
            onChange={(e) => setArchive(e.target.checked)}
          />{' '}
          Archive template after applying (history remains)
        </label>
      ) : (
        <>
          <div className="import-grid">
            <label>
              Template name
              <input
                required
                value={name}
                onChange={(e) => title(e.target.value)}
              />
            </label>
            <label>
              Header row
              <input
                required
                type="number"
                min="1"
                max="20"
                value={header}
                onChange={(e) => head(e.target.value)}
              />
            </label>
            {b.format === 'xlsx'
              ? ls('Worksheet', sheet, sheetSet, [
                  ['', 'Choose worksheet'],
                  ...sheets.map((x) => [x, x] as [string, string]),
                ])
              : ls('CSV delimiter', del, delSet, [
                  [',', 'Comma'],
                  [';', 'Semicolon'],
                  ['\t', 'Tab'],
                ])}
            {ls('Date format', fmt, dateFmt, [
              ['iso_date', 'YYYY-MM-DD'],
              ['day_first', 'DD/MM/YYYY'],
              ['month_first', 'MM/DD/YYYY'],
              ['local_datetime', 'YYYY-MM-DD HH:MM:SS'],
              ['offset', 'Timestamp with UTC offset'],
            ])}
            <label>
              Source timezone
              <input
                required
                value={zone}
                onChange={(e) => zoneSet(e.target.value)}
              />
            </label>
            {ls('Decimal separator', decimal, dec, [
              ['.', 'Point'],
              [',', 'Comma'],
            ])}
            {ls('Grouping separator', group, grp, [
              ['', 'None'],
              [',', 'Comma'],
              ['.', 'Point'],
              [' ', 'Space'],
            ])}
            {ls('Sign convention', sign, signSet, [
              ['normal', 'As entered'],
              ['inverted', 'Invert signs'],
            ])}
          </div>
          <label>
            <input
              type="checkbox"
              checked={split}
              onChange={(e) => switchSplit(e.target.checked)}
            />{' '}
            Separate debit and credit columns
          </label>
          <p>
            Enter a column number, starting with 1. For example, if the first
            three columns are Date, Description and Amount, use 1, 2 and 3.{' '}
            {b.structure.column_count
              ? `Detected ${b.structure.column_count} columns. `
              : ''}
            Blank optional fields are ignored.
          </p>
          <div className="import-grid">
            {Object.entries(cols)
              .filter(([k]) =>
                split ? k !== 'amount' : !['debit', 'credit'].includes(k),
              )
              .map(([k, v]) => (
                <label key={k}>
                  {k} column
                  <input
                    aria-label={k + ' column'}
                    value={v}
                    type="number"
                    min="1"
                    max="20"
                    required={[
                      'date',
                      'description',
                      'amount',
                      'debit',
                      'credit',
                    ].includes(k)}
                    onChange={(e) => col({ ...cols, [k]: e.target.value })}
                  />
                </label>
              ))}
          </div>
          <label>
            Trusted external ID scheme (optional)
            <input
              value={scheme}
              placeholder="e.g. bank-export"
              onChange={(e) => schemeSet(e.target.value)}
            />
          </label>
          <p>
            Only use a scheme for a stable identifier issued by the same source,
            not the row number.
          </p>
          <label>
            <input
              type="checkbox"
              checked={currency}
              onChange={(e) => assume(e.target.checked)}
            />{' '}
            Use account currency when the statement has no currency column
          </label>
        </>
      )}
      <Button>Build reviewed preview</Button>
    </form>
  );
}

export function ImportDetail({ org, id }: { org: string; id: string }) {
  const path = url(org) + '/' + id,
    [cursor, next] = useState(''),
    [filter, setFilter] = useState(''),
    [dlg, dialog] = useState(''),
    [exclude, accept] = useState(false),
    [reason, why] = useState(''),
    [password, pass] = useState(''),
    [decisions, choose] = useState<
      Record<string, { action: string; reason: string; target_id?: string }>
    >({});
  const role = useRole(org),
    batch = useResource<Batch>(path),
    m = useMutation(),
    b = batch.data;
  const [rev, refresh] = useState(0);
  const [blockers, setBlockers] = useState<{
    rows: NonNullable<Batch['rollback_blockers']>;
    meta?: LinkPage;
  } | null>(null);
  const [res, setRes] = useState<Page<Row> | null>(null),
    [rowErr, rowFail] = useState('');
  const live = !!b && active(b);
  useEffect(() => {
    if (!live) return;
    const t = setInterval(batch.reload, 1750);
    return () => clearInterval(t);
  }, [live, batch.reload]);
  useEffect(() => {
    let here = true;
    if (!b?.preview_revision) return;
    const q = new URLSearchParams({
      limit: '25',
      revision: String(b.preview_revision),
    });
    if (cursor) q.set('cursor', cursor);
    if (filter) q.set('decision', filter);
    api<Page<Row>>(path + '/preview?' + q)
      .then((v) => {
        if (here) {
          setRes(v);
          rowFail('');
        }
      })
      .catch((e: Error) => {
        if (here) rowFail(e.message);
      });
    return () => {
      here = false;
    };
  }, [path, b?.preview_revision, b?.status, rev, cursor, filter]);
  const change: Change = async (verb, data) => {
    if (!b) return;
    await m.run(
      [verb, b.revision, { ...data, password: undefined }],
      async (key) => {
        try {
          await api<Batch>(path + '/' + verb, {
            method: 'POST',
            headers: {
              'If-Match': '"' + b.revision + '"',
              'Idempotency-Key': key,
            },
            body: JSON.stringify(data),
          });
        } catch (e) {
          if (
            e instanceof ApiFailure &&
            e.status === 409 &&
            e.detail.blocking_links?.length
          ) {
            setBlockers({
              rows: e.detail.blocking_links,
              meta: e.detail.blocking_links_meta,
            });
            dialog('');
            pass('');
          }
          throw e;
        }
        setBlockers(null);
        dialog('');
        pass('');
        batch.reload();
        refresh((n) => n + 1);
      },
    );
  };
  const editable =
    b &&
    !live &&
    role.write &&
    !b.original_purged &&
    ['uploaded', 'failed', 'previewed'].includes(b.status);
  return (
    <AppShell orgId={org}>
      <main className="page finance">
        <Cap
          org={org}
          title={b?.filename || 'Statement detail'}
          sub="Statement evidence and processing history. Coverage is not assessed."
        />
        <Link href={href(org)}>← Import history</Link>
        <Msg message={batch.err || role.error || m.err || rowErr} />
        {Boolean(
          (b?.rollback_blockers?.length || 0) + (blockers?.rows.length || 0),
        ) && (
          <section className="card">
            <h2>Rollback dependencies</h2>
            <p>
              The batch has not been reversed. Inspect and release active
              commitment allocations, then review the latest batch again.
            </p>
            <DependencyList
              key={
                b?.revision +
                ':' +
                (blockers?.rows[0]?.settlement_id || 'batch')
              }
              initial={blockers?.rows || b?.rollback_blockers || []}
              meta={blockers?.meta || b?.rollback_blockers_meta}
              more="Show more rollback dependencies"
              onReload={() => {
                setBlockers(null);
                batch.reload();
              }}
              fetchPage={async (cursor) => {
                const d = await api<Batch>(
                  path +
                    '?' +
                    new URLSearchParams({ rollback_blockers_cursor: cursor }),
                );
                if (!d.rollback_blockers_meta)
                  throw Error(
                    'The server did not return continuation metadata. Reload before reviewing again.',
                  );
                return {
                  rows: d.rollback_blockers || [],
                  meta: d.rollback_blockers_meta,
                };
              }}
              render={(x) => (
                <>
                  <Link
                    href={
                      '/o/' +
                      org +
                      '/obligations/' +
                      x.obligation_id +
                      '#settlements'
                    }
                  >
                    Open dependent commitment
                  </Link>{' '}
                  ·{' '}
                  <Link
                    href={'/o/' + org + '/transactions/' + x.transaction_id}
                  >
                    Source payment
                  </Link>
                </>
              )}
            />
          </section>
        )}

        {!b && !batch.err && <Busy />}
        <Button
          variant="secondary"
          onClick={() => {
            batch.reload();
            refresh((n) => n + 1);
          }}
        >
          Refresh status
        </Button>
        {b && (
          <>
            <section className="card" aria-live="polite">
              <strong>Status: {b.status}</strong>
              <p>
                {b.job &&
                  b.job.action +
                    ' · ' +
                    b.job.phase +
                    ' · attempt ' +
                    b.job.attempt}
              </p>
              {b.error && (
                <p role="alert">
                  Action needed: {b.error}. Review the file or mapping before
                  retrying.
                </p>
              )}
              <p>
                Original{' '}
                {b.original_purged
                  ? 'purged'
                  : 'expires ' + new Date(b.expires_at).toLocaleString()}
                . Raw evidence expires{' '}
                {new Date(b.raw_expires_at).toLocaleString()}.
              </p>
              {b.mapping && (
                <p>
                  Mapping: {b.mapping.name} v{b.mapping.version} · preview{' '}
                  {b.preview_revision}
                </p>
              )}
            </section>
            {b.status === 'failed' &&
              b.job?.error === 'infrastructure_failure' &&
              role.write &&
              !live && (
                <Button onClick={() => void change('retry', { confirm: true })}>
                  Retry interrupted job
                </Button>
              )}
            {editable && (
              <MappingForm
                b={b}
                org={org}
                apply={change}
                decisions={decisions}
              />
            )}
            {b.preview_revision > 0 && (
              <section className="card">
                <h2>Review import</h2>
                <p>
                  Ready: {b.counts.ready} · Duplicates: {b.counts.duplicate} ·
                  Blocked: {b.counts.blocked} · Needs review:{' '}
                  {b.counts.possible} · Non-movements: {b.counts.ignored}
                </p>
                <p>
                  Reviewed net movement:{' '}
                  <strong>
                    {b.counts.net} {b.counts.currency}
                  </strong>
                  . Posted: {b.counts.posted ?? 0}. Reconciliation is not
                  assessed.
                </p>
                <Selector
                  label="Row decision"
                  value={filter}
                  onChange={(v) => {
                    setFilter(v);
                    next('');
                  }}
                >
                  {[
                    '',
                    'ready',
                    'duplicate',
                    'possible',
                    'conflict',
                    'invalid',
                    'ignored',
                  ].map((x) => (
                    <option key={x} value={x}>
                      {x || 'All rows'}
                    </option>
                  ))}
                </Selector>
                {res?.items.map((r) => (
                  <article className="import-row" key={r.id}>
                    <strong>
                      {r.worksheet && r.worksheet + ' · '}Row {r.coordinate}:{' '}
                      {r.outcome || r.decision}
                    </strong>
                    <p>
                      {r.evidence.description} {r.evidence.amount}{' '}
                      {r.evidence.currency}
                    </p>
                    <small>
                      {r.evidence.effective_at} {r.evidence.precision}{' '}
                      {r.reason}
                    </small>
                    {r.evidence.fx === 'missing_review' && (
                      <p>
                        <Link href={'/o/' + org + '/exchange-rates'}>
                          Missing reporting FX · review exchange rates
                        </Link>
                      </p>
                    )}
                    {r.transaction_id && (
                      <p>
                        <Link
                          href={
                            '/o/' + org + '/transactions/' + r.transaction_id
                          }
                        >
                          View movement
                        </Link>
                      </p>
                    )}
                    {r.decision === 'possible' && editable && (
                      <div>
                        <Selector
                          label={'Decision for row ' + r.coordinate}
                          value={
                            decisions[r.coordinate]?.action === 'skip'
                              ? decisions[r.coordinate]?.target_id || ''
                              : 'distinct' === decisions[r.coordinate]?.action
                                ? 'distinct'
                                : ''
                          }
                          onChange={(v) =>
                            choose({
                              ...decisions,
                              [r.coordinate]: {
                                action: v === 'distinct' ? 'distinct' : 'skip',
                                reason: decisions[r.coordinate]?.reason || '',
                                target_id: v === 'distinct' ? undefined : v,
                              },
                            })
                          }
                        >
                          <option value="">Choose</option>
                          <option value="distinct">Post as distinct</option>
                          {r.evidence.candidates?.map((c) => (
                            <option key={c} value={c}>
                              Skip: {c}
                            </option>
                          ))}
                        </Selector>
                        <label>
                          Reason for row {r.coordinate}
                          <input
                            value={decisions[r.coordinate]?.reason || ''}
                            onChange={(e) =>
                              choose({
                                ...decisions,
                                [r.coordinate]: {
                                  ...decisions[r.coordinate],
                                  reason: e.target.value,
                                },
                              })
                            }
                          />
                        </label>
                      </div>
                    )}
                  </article>
                ))}
                <div className="actions">
                  {cursor && (
                    <Button onClick={() => next('')}>First rows</Button>
                  )}
                  {res?.meta.next_cursor && (
                    <Button onClick={() => next(res.meta.next_cursor!)}>
                      Next rows
                    </Button>
                  )}
                  {b.status === 'previewed' &&
                    !live &&
                    role.write &&
                    b.counts.possible !== 0 && (
                      <Button
                        onClick={() =>
                          void change('preview', {
                            mapping_id: b.mapping!.id,
                            decisions,
                          })
                        }
                      >
                        Rebuild with decisions
                      </Button>
                    )}
                  {b.status === 'previewed' &&
                    !live &&
                    role.write &&
                    b.counts.possible === 0 && (
                      <Button onClick={() => dialog('confirm')}>
                        Review and confirm
                      </Button>
                    )}
                </div>
              </section>
            )}
            {role.role === 'owner' &&
              !live &&
              ['completed', 'completed_with_errors'].includes(b.status) && (
                <Button variant="secondary" onClick={() => dialog('rollback')}>
                  Review rollback
                </Button>
              )}
            {b.status === 'rolled_back' && (
              <section className="card">
                <h2>Compensating rollback</h2>
                <p>
                  {b.counts.compensated} reversals; recorded ledger{' '}
                  {b.counts.ledger_before} → {b.counts.ledger_after}{' '}
                  {b.counts.currency}. Original movements remain in history.
                </p>
              </section>
            )}
            <p>
              <Link href={'/o/' + org + '/accounts/' + b.account_id}>
                Account ledger and manual balance observations
              </Link>
            </p>
            {dlg && (
              <Modal
                title={
                  dlg === 'confirm'
                    ? 'Confirm reviewed movements'
                    : 'Compensating rollback'
                }
                onClose={() => {
                  dialog('');
                  pass('');
                }}
              >
                {dlg === 'confirm' ? (
                  <>
                    <p>
                      Post exactly {b.counts.ready} rows totalling{' '}
                      {b.counts.net} {b.counts.currency}. Skip{' '}
                      {b.counts.duplicate} duplicates.
                    </p>
                    {!!b.counts.blocked && (
                      <label>
                        <input
                          type="checkbox"
                          checked={exclude}
                          onChange={(e) => accept(e.target.checked)}
                        />{' '}
                        Exclude {b.counts.blocked} blocked rows
                      </label>
                    )}
                    <Button
                      disabled={m.busy || !approval(b, exclude)}
                      onClick={() => {
                        const body = approval(b, exclude);
                        if (body) void change('confirm', body);
                      }}
                    >
                      Confirm posting
                    </Button>
                  </>
                ) : (
                  <>
                    <p>
                      Reverse only {b.counts.posted} movements owned by this
                      batch, whose recorded net was {b.counts.net}{' '}
                      {b.counts.currency}. Linked movements block the whole
                      rollback. No history is deleted.
                    </p>
                    <label>
                      Rollback reason
                      <input
                        value={reason}
                        onChange={(e) => why(e.target.value)}
                      />
                    </label>
                    <label>
                      Current password
                      <input
                        type="password"
                        autoComplete="current-password"
                        value={password}
                        onChange={(e) => pass(e.target.value)}
                      />
                    </label>
                    <Button
                      disabled={
                        m.busy || reason.trim().length < 10 || !password
                      }
                      onClick={() =>
                        void change('rollback', {
                          reason,
                          password,
                          confirm: true,
                        })
                      }
                    >
                      Confirm rollback
                    </Button>
                  </>
                )}
                <Msg message={m.err} />
              </Modal>
            )}
          </>
        )}
      </main>
    </AppShell>
  );
}
