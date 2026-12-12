'use client';
import { useState } from 'react';
import Link from 'next/link';
import { AppShell } from './app-shell';
import { Button, Field } from './ui';
import { Busy, Cap, Modal, Msg, Selector, useRole } from './finance-shared';
import { useResource, useMutation } from './txn-shared';
import { endpoint, href, kinds, label, mutate, type Category, type Kind } from '@/lib/transactions';
export function TxCategories({ org }: { org: string }) {
  const role = useRole(org),
    path = endpoint(org) + '/categories',
    cs = useResource<Category[]>(path, true),
    m = useMutation();
  const [edit, set] = useState<Category | 'new' | null>(null),
    [archive, confirm] = useState<Category | null>(null),
    [name, rename] = useState(''),
    [kind, choose] = useState<Kind>('operating_expense');
  const begin = (c: Category | 'new') => {
    set(c);
    rename(c === 'new' ? '' : c.name);
    choose(c === 'new' ? 'operating_expense' : c.kind);
  };
  return (
    <AppShell orgId={org}>
      <main className="page finance">
        <Cap
          org={org}
          title="Categories"
          sub="Name the kinds of activity you track. Archiving keeps historical references."
        >
          {role.write && <Button onClick={() => begin('new')}>Add category</Button>}
        </Cap>
        <Link href={href(org) + '/transactions'}>← Transactions</Link>
        <Msg message={role.error || cs.err} />
        {!cs.data && !cs.err && <Busy />}
        {cs.data && (
          <section className="card">
            <h2>Organization categories</h2>
            {!cs.data.length && (
              <p>No named categories yet. Unclassified movements are still available for review.</p>
            )}
            {cs.data.map((c) => (
              <div className="tx-row" key={c.id}>
                <span>
                  <strong>{c.name}</strong>
                  <small>{label(c.kind)}</small>
                </span>
                <span>{c.archived ? 'Archived' : 'Active'}</span>
                {role.write && !c.archived && (
                  <div className="actions">
                    <Button variant="secondary" onClick={() => begin(c)}>
                      Rename {c.name}
                    </Button>
                    <Button variant="secondary" onClick={() => confirm(c)}>
                      Archive {c.name}
                    </Button>
                  </div>
                )}
              </div>
            ))}
          </section>
        )}
        {edit && (
          <Modal
            title={edit === 'new' ? 'New category' : 'Rename category'}
            onClose={() => set(null)}
          >
            <form
              onSubmit={(e) => {
                e.preventDefault();
                void m.run({ edit, name, kind }, async (key) => {
                  if (edit === 'new') await mutate(path, { name: name.trim(), kind }, 'POST', key);
                  else
                    await mutate(
                      path + '/' + edit.id,
                      { name: name.trim(), archived: false },
                      'PATCH',
                      undefined,
                      edit.revision,
                    );
                  set(null);
                  cs.reload();
                });
              }}
            >
              <Field
                id="cat-name"
                label="Category name"
                required
                maxLength={120}
                value={name}
                onChange={(e) => rename(e.target.value)}
              />
              {edit === 'new' ? (
                <Selector label="Category kind" value={kind} onChange={(s) => choose(s as Kind)}>
                  {kinds
                    .filter((k) => k !== 'unclassified')
                    .map((k) => (
                      <option value={k} key={k}>
                        {label(k)}
                      </option>
                    ))}
                </Selector>
              ) : (
                <p>{label(edit.kind)} · Kind cannot be changed.</p>
              )}
              <Msg message={m.err} />
              <Button disabled={m.busy}>Save category</Button>
            </form>
          </Modal>
        )}
        {archive && (
          <Modal title={'Archive ' + archive.name + '?'} onClose={() => confirm(null)}>
            <p>This category will no longer be assignable. Prior allocations remain intact.</p>
            <Msg message={m.err} />
            <Button
              variant="danger"
              disabled={m.busy}
              onClick={() => {
                void m.run({ archive: archive.id }, async () => {
                  await mutate(
                    path + '/' + archive.id,
                    { name: archive.name, archived: true },
                    'PATCH',
                    undefined,
                    archive.revision,
                  );
                  confirm(null);
                  cs.reload();
                });
              }}
            >
              Confirm archive
            </Button>
          </Modal>
        )}
      </main>
    </AppShell>
  );
}
