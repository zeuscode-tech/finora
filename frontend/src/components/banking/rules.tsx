'use client';
import { useState } from 'react';
import type { FormEvent } from 'react';
import Link from 'next/link';
import {
  rulesApi,
  pretty,
  pageQuery,
  nativeValue,
  type Rule,
  type Page,
  type Suggestion,
} from '@/lib/banking';
import type { Category, Page as LegacyPage, Tx } from '@/lib/transactions';
import type { List } from '@/lib/accounts';
import {
  Shell,
  Facts,
  Pager,
  Result,
  CmdError,
  command,
  useCommand,
  values,
  txt,
} from './shared';
import { usePrivateGet } from '../report-resource';
import { Button } from '../ui';
import { Modal, Selector } from '../finance-shared';
export function AutomationRules({ org }: { org: string }) {
  return (
    <Shell
      org={org}
      title="Automation rules"
      sub="Use explicit matching rules to suggest a category. No suggestion posts money or edits a movement without review."
    >
      {(a) => <Rules org={org} write={a.role !== 'viewer'} />}
    </Shell>
  );
}
function Rules({ org, write }: { org: string; write: boolean }) {
  const [cursor, next] = useState(''),
    [archive, filter] = useState('false'),
    [draft, edit] = useState<Rule | 'new' | null>(null),
    [history, inspect] = useState<Rule | null>(null),
    [retire, disable] = useState<Rule | null>(null);
  const path = rulesApi(org) + '/rules',
    r = usePrivateGet<Page<Rule>>(
      path + pageQuery(cursor, { archived: archive }),
    ),
    cmd = useCommand();
  function refresh() {
    edit(null);
    disable(null);
    r.refresh();
  }
  function archiveRule(e: FormEvent<HTMLFormElement>) {
    const d = values(e);
    if (!retire) return;
    const body = { archived: true, reason: txt(d, 'reason') };
    void cmd.run(
      JSON.stringify([retire.id, retire.revision, body]),
      (k, s) =>
        command(path + '/' + retire.id, body, k, s, retire.revision, 'PATCH'),
      refresh,
    );
  }
  return (
    <>
      <section className="card bank-section">
        <div className="bank-row">
          <h2>Saved rules</h2>
          {write && <Button onClick={() => edit('new')}>New rule</Button>}
        </div>
        <p>
          Lowest priority number takes precedence. Conflicting categories at
          that priority require review. Rules never decide that a transaction is
          a loan, transfer or refund.
        </p>
        <Selector
          label="Rule status"
          value={archive}
          onChange={(v) => {
            filter(v);
            next('');
          }}
        >
          <option value="false">Active</option>
          <option value="true">Archived</option>
          <option value="">All rules</option>
        </Selector>
        <Result load={r}>
          {(p) => (
            <>
              {p.items.length ? (
                <ul className="bank-list">
                  {p.items.map((x) => (
                    <li key={x.id}>
                      <div className="bank-row">
                        <h3>{x.name}</h3>
                        <span className="bank-tag">
                          Priority {x.priority} · v{x.revision}
                        </span>
                      </div>
                      <p>
                        {pretty(x.field)} {pretty(x.operator)} “{x.literal}” ·{' '}
                        {x.sign} {x.currency} → {x.category_name}
                      </p>
                      <div className="bank-actions">
                        <Button variant="secondary" onClick={() => inspect(x)}>
                          Version history
                        </Button>
                        {write && !x.archived && (
                          <>
                            <Button variant="secondary" onClick={() => edit(x)}>
                              Edit rule
                            </Button>
                            <Button
                              variant="secondary"
                              onClick={() => disable(x)}
                            >
                              Archive rule
                            </Button>
                          </>
                        )}
                      </div>
                    </li>
                  ))}
                </ul>
              ) : (
                <p>No rules match this filter.</p>
              )}
              <Pager page={p} cursor={cursor} go={next} label="rules" />
            </>
          )}
        </Result>
      </section>
      {draft && write && (
        <RuleForm
          org={org}
          rule={draft === 'new' ? null : draft}
          close={() => edit(null)}
          done={refresh}
        />
      )}
      {retire && write && (
        <Modal title="Archive rule" onClose={() => disable(null)}>
          <p>
            {retire.name} · version {retire.revision}. This stops future
            suggestions from this rule; decisions already recorded do not
            change.
          </p>
          <form className="bank-form" onSubmit={archiveRule}>
            <Reason />
            <Button variant="danger" disabled={cmd.busy}>
              Confirm archive
            </Button>
          </form>
          <CmdError error={cmd.error} refresh={refresh} />
        </Modal>
      )}
      {history && (
        <Versions
          path={path + '/' + history.id + '/versions'}
          close={() => inspect(null)}
        />
      )}
      <Suggestions org={org} write={write} />
    </>
  );
}
function Reason() {
  return (
    <label className="field">
      Reason
      <input
        className="input"
        name="reason"
        required
        minLength={1}
        maxLength={300}
      />
    </label>
  );
}
function RuleForm({
  org,
  rule,
  close,
  done,
}: {
  org: string;
  rule: Rule | null;
  close: () => void;
  done: () => void;
}) {
  const [sign, setSign] = useState(rule?.sign || 'negative'),
    [currency, cur] = useState(rule?.currency || ''),
    [category, cat] = useState(rule?.category_id || ''),
    [account, acc] = useState(rule?.account_id || '');
  const [cc, cPage] = useState(''),
    [ac, aPage] = useState('');
  const categories = usePrivateGet<LegacyPage<Category>>(
      '/organizations/' + org + '/categories' + pageQuery(cc),
    ),
    accounts = usePrivateGet<List>(
      '/organizations/' + org + '/accounts' + pageQuery(ac),
    ),
    cmd = useCommand();
  function submit(e: FormEvent<HTMLFormElement>) {
    const d = values(e),
      body = {
        name: txt(d, 'name'),
        priority: Number(txt(d, 'priority')),
        field: txt(d, 'field'),
        operator: txt(d, 'operator'),
        literal: txt(d, 'literal'),
        sign,
        currency,
        category_id: category,
        account_id: account || null,
        source_kind: txt(d, 'source') || null,
        min_amount: txt(d, 'min') || null,
        max_amount: txt(d, 'max') || null,
        reason: txt(d, 'reason'),
      };
    if (!category || !currency) return;
    void cmd.run(
      JSON.stringify([rule?.id, rule?.revision, body]),
      (k, s) =>
        command(
          rulesApi(org) + '/rules' + (rule ? '/' + rule.id : ''),
          body,
          k,
          s,
          rule?.revision,
          rule ? 'PATCH' : 'POST',
        ),
      done,
    );
  }
  return (
    <Modal
      title={rule ? 'Edit rule' : 'Create suggestion rule'}
      onClose={close}
    >
      <p>Only subsequent reviewed previews use the new version.</p>
      <form className="bank-form" onSubmit={submit}>
        <label className="field">
          Rule name
          <input
            name="name"
            className="input"
            defaultValue={rule?.name}
            required
            maxLength={80}
          />
        </label>
        <div className="bank-grid">
          <label className="field">
            Match field
            <select
              className="input"
              name="field"
              defaultValue={rule?.field || 'description'}
            >
              <option value="description">Description</option>
              <option value="counterparty">Counterparty</option>
            </select>
          </label>
          <label className="field">
            Match operation
            <select
              className="input"
              name="operator"
              defaultValue={rule?.operator || 'exact'}
            >
              <option value="exact">Exact</option>
              <option value="contains">Contains</option>
            </select>
          </label>
        </div>
        <label className="field">
          Literal to match
          <input
            name="literal"
            className="input"
            defaultValue={rule?.literal}
            required
            maxLength={100}
          />
        </label>
        <div className="bank-grid">
          <Selector
            label="Movement direction"
            value={sign}
            onChange={(s) => {
              setSign(s as Rule['sign']);
              cat('');
            }}
          >
            <option value="negative">Payment (negative)</option>
            <option value="positive">Receipt (positive)</option>
          </Selector>
          <label className="field">
            Priority
            <input
              className="input"
              name="priority"
              type="number"
              required
              min={1}
              max={1000}
              step={1}
              defaultValue={rule?.priority ?? 10}
            />
          </label>
        </div>
        <Result load={accounts}>
          {(p) => (
            <>
              <Selector
                label="Native currency"
                value={currency}
                onChange={(v) => {
                  cur(v);
                  acc('');
                }}
              >
                <option value="">Choose currency</option>
                {p.meta.currencies.map((x) => (
                  <option key={x.code}>{x.code}</option>
                ))}
              </Selector>
              <Selector label="Account scope" value={account} onChange={acc}>
                <option value="">All eligible accounts in this currency</option>
                {account && !p.items.some((x) => x.id === account) && (
                  <option value={account}>
                    Previously selected account · {account}
                  </option>
                )}
                {p.items
                  .filter(
                    (x) => x.state === 'active' && x.currency === currency,
                  )
                  .map((x) => (
                    <option key={x.id} value={x.id}>
                      {x.name}
                    </option>
                  ))}
              </Selector>
              <LegacyPager
                cursor={ac}
                next={p.meta.next_cursor}
                update={aPage}
                label="account"
              />
            </>
          )}
        </Result>
        <Result load={categories}>
          {(p) => (
            <>
              <Selector
                label="Suggested category"
                value={category}
                onChange={cat}
              >
                <option value="">Choose compatible operating category</option>
                {category && !p.items.some((x) => x.id === category) && (
                  <option value={category}>
                    Previously selected category · {category}
                  </option>
                )}
                {p.items
                  .filter(
                    (x) =>
                      !x.archived &&
                      x.kind ===
                        (sign === 'negative'
                          ? 'operating_expense'
                          : 'operating_revenue'),
                  )
                  .map((x) => (
                    <option key={x.id} value={x.id}>
                      {x.name}
                    </option>
                  ))}
              </Selector>
              <LegacyPager
                cursor={cc}
                next={p.meta.next_cursor}
                update={cPage}
                label="category"
              />
            </>
          )}
        </Result>
        <details>
          <summary>Optional conditions</summary>
          <div className="bank-form">
            <label className="field">
              Source kind
              <select
                name="source"
                className="input"
                defaultValue={rule?.source_kind || ''}
              >
                <option value="">Any eligible source</option>
                {['manual', 'statement', 'provider'].map((x) => (
                  <option key={x}>{x}</option>
                ))}
              </select>
            </label>
            <label className="field">
              Minimum native magnitude
              <input
                className="input"
                name="min"
                inputMode="decimal"
                defaultValue={rule?.min_amount ?? ''}
              />
            </label>
            <label className="field">
              Maximum native magnitude
              <input
                className="input"
                name="max"
                inputMode="decimal"
                defaultValue={rule?.max_amount ?? ''}
              />
            </label>
          </div>
        </details>
        <Reason />
        <Button disabled={!category || !currency || cmd.busy}>
          {rule ? 'Save new version' : 'Create rule'}
        </Button>
      </form>
      <CmdError error={cmd.error} refresh={rule ? done : undefined} />
    </Modal>
  );
}
function LegacyPager({
  cursor,
  next,
  update,
  label,
}: {
  cursor: string;
  next?: string | null;
  update: (v: string) => void;
  label: string;
}) {
  return (
    <div className="bank-actions">
      {cursor && (
        <Button variant="secondary" type="button" onClick={() => update('')}>
          First {label} page
        </Button>
      )}
      {next && (
        <Button variant="secondary" type="button" onClick={() => update(next)}>
          More {label} choices
        </Button>
      )}
    </div>
  );
}
function Versions({ path, close }: { path: string; close: () => void }) {
  const [cursor, next] = useState('');
  const r = usePrivateGet<Page<Rule>>(path + pageQuery(cursor));
  return (
    <Modal title="Rule version history" onClose={close}>
      <Result load={r}>
        {(p) => (
          <>
            <ul className="bank-list">
              {p.items.map((x) => (
                <li key={x.revision}>
                  <b>
                    Version {x.revision}: {x.name}
                  </b>{' '}
                  · {x.archived ? 'archived' : 'active'}
                  <p>
                    {x.field} {x.operator} “{x.literal}” → {x.category_name} ·
                    priority {x.priority}
                  </p>
                  <p>
                    {x.created_at} · {x.reason} · author {x.author_id}
                  </p>
                </li>
              ))}
            </ul>
            <Pager page={p} cursor={cursor} go={next} label="versions" />
          </>
        )}
      </Result>
    </Modal>
  );
}
function Suggestions({ org, write }: { org: string; write: boolean }) {
  const path = rulesApi(org) + '/suggestions',
    [cursor, next] = useState(''),
    [preview, select] = useState(false),
    [detail, view] = useState('');
  const r = usePrivateGet<Page<Suggestion>>(path + pageQuery(cursor));
  return (
    <section className="card bank-section">
      <div className="bank-row">
        <h2>Classification suggestions</h2>
        {write && <Button onClick={() => select(true)}>Preview rules</Button>}
      </div>
      <p>
        Preview one unclassified posted movement. A preview changes no financial
        values.
      </p>
      <Result load={r}>
        {(p) => (
          <>
            {p.items.length ? (
              <ul className="bank-list">
                {p.items.map((x) => (
                  <li key={x.id}>
                    <div className="bank-row">
                      <div>
                        <b>{x.category_name || pretty(x.state)}</b>
                        <p>
                          {nativeValue(x.currency, x.amount)} ·{' '}
                          {pretty(x.state)}
                        </p>
                      </div>
                      <Button variant="secondary" onClick={() => view(x.id)}>
                        Review suggestion
                      </Button>
                    </div>
                  </li>
                ))}
              </ul>
            ) : (
              <p>No reviewed previews yet.</p>
            )}
            <Pager page={p} cursor={cursor} go={next} label="suggestions" />
          </>
        )}
      </Result>
      {preview && write && (
        <Preview
          org={org}
          close={() => select(false)}
          done={(x) => {
            select(false);
            r.refresh();
            view(x.id);
          }}
        />
      )}
      {detail && (
        <SuggestionReview
          org={org}
          path={path + '/' + encodeURIComponent(detail)}
          write={write}
          close={() => view('')}
          updated={r.refresh}
        />
      )}
    </section>
  );
}
function Preview({
  org,
  close,
  done,
}: {
  org: string;
  close: () => void;
  done: (s: Suggestion) => void;
}) {
  const [cursor, next] = useState(''),
    [selected, choose] = useState<Tx | null>(null);
  const r = usePrivateGet<LegacyPage<Tx>>(
      '/organizations/' +
        org +
        '/transactions' +
        pageQuery(cursor, { needs_classification: 'true' }),
    ),
    cmd = useCommand();
  return (
    <Modal title="Preview classification rules" onClose={close}>
      <p>
        Only wholly unclassified, eligible posted originals can be reviewed.
        Pending bank data cannot be classified here.
      </p>
      <Result load={r}>
        {(p) => (
          <div className="bank-form">
            <Selector
              label="Posted movement"
              value={selected?.id || ''}
              onChange={(v) => choose(p.items.find((x) => x.id === v) || null)}
            >
              <option value="">Choose an unclassified movement</option>
              {p.items
                .filter((x) => x.status === 'posted' && !x.reverses_id)
                .map((x) => (
                  <option key={x.id} value={x.id}>
                    {x.description} · {nativeValue(x.currency, x.amount)} ·{' '}
                    {x.effective_at}
                  </option>
                ))}
            </Selector>
            <LegacyPager
              label="movement"
              cursor={cursor}
              next={p.meta.next_cursor}
              update={(v) => {
                next(v);
                choose(null);
              }}
            />
            <Button
              disabled={cmd.busy || !selected}
              onClick={() =>
                selected &&
                void cmd.run(
                  JSON.stringify([selected.id, selected.revision]),
                  (k, s) =>
                    command<Suggestion>(
                      rulesApi(org) + '/suggestions/preview',
                      { transaction_id: selected.id },
                      k,
                      s,
                      selected.revision,
                    ),
                  done,
                )
              }
            >
              Run reviewed preview
            </Button>
          </div>
        )}
      </Result>
      <CmdError
        error={cmd.error}
        refresh={() => {
          choose(null);
          r.refresh();
        }}
      />
    </Modal>
  );
}
function SuggestionReview({
  org,
  path,
  write,
  close,
  updated,
}: {
  org: string;
  path: string;
  write: boolean;
  close: () => void;
  updated: () => void;
}) {
  const r = usePrivateGet<Suggestion>(path),
    cmd = useCommand(),
    [choice, pick] = useState<{
      kind: 'accept' | 'reject';
      s: Suggestion;
    } | null>(null);
  function clear() {
    pick(null);
    r.refresh();
    updated();
  }
  function decide(e: FormEvent<HTMLFormElement>) {
    const d = values(e);
    if (!choice) return;
    const body = { decision: choice.kind, reason: txt(d, 'reason') };
    void cmd.run(
      JSON.stringify([choice.s.id, choice.s.revision, body]),
      (k, s) =>
        command<Suggestion>(path + '/decision', body, k, s, choice.s.revision),
      clear,
    );
  }
  return (
    <Modal title="Review classification suggestion" onClose={close}>
      <Result load={r}>
        {(x) => (
          <div className="bank-section">
            <Facts
              values={[
                ['State', pretty(x.state)],
                ['Native amount', nativeValue(x.currency, x.amount)],
                [
                  'Suggested category',
                  x.category_name || 'No selected category',
                ],
                ['Reviewed classification', x.classification_revision],
              ]}
            />
            <Link href={'/o/' + org + '/transactions/' + x.transaction_id}>
              Open reviewed posting
            </Link>
            {x.state === 'ambiguous' && (
              <p className="bank-caution">
                Conflicting rules at the same priority. No category was chosen;
                nothing has changed.
              </p>
            )}
            {!x.matches.length ? (
              <p>No matching rule.</p>
            ) : (
              <ul className="bank-list">
                {x.matches.map((m) => (
                  <li key={m.rule_id}>
                    <b>{m.name}</b> · v{m.rule_revision} · priority {m.priority}
                    <p>
                      {m.field} ({m.operator}) → {m.category_name}
                      {m.matched_at_priority ? ' · winning priority' : ''}
                    </p>
                  </li>
                ))}
              </ul>
            )}
            {x.outcome ? (
              <p>
                Recorded {pretty(x.outcome.decision)} · {x.outcome.created_at} ·{' '}
                {x.outcome.reason}. Actor: {x.outcome.actor_id}.
              </p>
            ) : (
              write && (
                <div className="bank-actions">
                  {x.state === 'suggested' && (
                    <Button onClick={() => pick({ kind: 'accept', s: x })}>
                      Accept suggestion
                    </Button>
                  )}
                  {['suggested', 'ambiguous', 'no_match'].includes(x.state) && (
                    <Button
                      variant="secondary"
                      onClick={() => pick({ kind: 'reject', s: x })}
                    >
                      Reject suggestion
                    </Button>
                  )}
                </div>
              )
            )}
            {choice && (
              <form className="bank-form" onSubmit={decide}>
                <p>
                  {choice.kind === 'accept'
                    ? 'Confirm classification of the existing movement as ' +
                      (choice.s.category_name || '') +
                      '. No cash is added.'
                    : 'Reject this review. Classification and cash will not change.'}
                </p>
                <Reason />
                <Button disabled={cmd.busy}>
                  Confirm{' '}
                  {choice.kind === 'accept' ? 'acceptance' : 'rejection'}
                </Button>
              </form>
            )}
            <CmdError error={cmd.error} refresh={clear} />
          </div>
        )}
      </Result>
    </Modal>
  );
}
