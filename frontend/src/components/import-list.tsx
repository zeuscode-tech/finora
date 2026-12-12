'use client';
import { useState } from 'react';
import Link from 'next/link';
import { useRouter } from 'next/navigation';
import { api } from '@/lib/api';
import { Batch, Page, url, href } from '@/lib/imports';
import type { Account } from '@/lib/accounts';
import { AppShell } from './app-shell';
import { Busy, Cap, Msg, Selector, useRole } from './finance-shared';
import { useResource, useMutation } from './txn-shared';
import { Button } from './ui';

export function ImportHistory({ org }: { org: string }) {
  const role = useRole(org),
    [state, filter] = useState(''),
    [cursor, next] = useState(''),
    [account, choose] = useState('');
  const accounts = useResource<Account[]>(
    '/organizations/' + org + '/accounts',
    true,
  );
  const query = new URLSearchParams({ limit: '25' });
  if (state) query.set('status', state);
  if (cursor) query.set('cursor', cursor);
  if (account) query.set('account_id', account);
  const data = useResource<Page<Batch>>(url(org) + '?' + query);
  return (
    <AppShell orgId={org}>
      <main className="page finance">
        <Cap
          org={org}
          title="Statement imports"
          sub="Review statement files and follow each movement back to its source."
        >
          {role.write && (
            <Link className="btn" href={href(org) + '/new'}>
              New import
            </Link>
          )}
        </Cap>
        <div className="actions">
          <Selector
            label="Account"
            value={account}
            onChange={(v) => {
              choose(v);
              next('');
            }}
          >
            <option value="">All accounts</option>
            {accounts.data?.map((a) => (
              <option key={a.id} value={a.id}>
                {a.name}
              </option>
            ))}
          </Selector>
          <Selector
            label="Status"
            value={state}
            onChange={(v) => {
              filter(v);
              next('');
            }}
          >
            <option value="">All statuses</option>
            {[
              'uploaded',
              'previewed',
              'confirmed',
              'processing',
              'completed',
              'completed_with_errors',
              'failed',
              'rolled_back',
            ].map((x) => (
              <option key={x}>{x}</option>
            ))}
          </Selector>
        </div>
        <Msg message={data.err || role.error} />
        {data.err && <Button onClick={data.reload}>Try again</Button>}
        {!data.data && !data.err && <Busy />}
        {data.data?.items.length === 0 && (
          <p className="card">No statement imports for these filters.</p>
        )}
        {data.data?.items.map((b) => (
          <section className="card" key={b.id}>
            <Link href={href(org) + '/' + b.id}>
              <strong>{b.filename}</strong>
            </Link>
            <p>
              {accounts.data?.find((a) => a.id === b.account_id)?.name} ·{' '}
              {new Date(b.created_at).toLocaleString()} · {b.status}
            </p>
            <p>
              Posted: {b.counts.posted ?? 0} · Duplicates:{' '}
              {b.counts.duplicate ?? 0} · Blocked: {b.counts.blocked ?? 0}
            </p>
          </section>
        ))}
        <div className="actions">
          {cursor && <Button onClick={() => next('')}>First page</Button>}
          {data.data?.meta.next_cursor && (
            <Button onClick={() => next(data.data!.meta.next_cursor!)}>
              Next page
            </Button>
          )}
        </div>
      </main>
    </AppShell>
  );
}
export function ImportNew({
  org,
  initial = '',
}: {
  org: string;
  initial?: string;
}) {
  const router = useRouter(),
    role = useRole(org),
    accounts = useResource<Account[]>(
      '/organizations/' + org + '/accounts',
      true,
    ),
    m = useMutation();
  const [account, choose] = useState(initial),
    [file, pick] = useState<File | null>(null),
    [problem, fail] = useState('');
  const a = accounts.data?.find((a) => a.id === account);
  return (
    <AppShell orgId={org}>
      <main className="page finance">
        <Cap
          org={org}
          title="Upload a statement"
          sub="Step 1 of 3 · Private quarantine. Uploading never creates a posting."
        />
        <Link href={href(org)}>← Import history</Link>
        <Msg message={problem || m.err || accounts.err || role.error} />
        {role.role && !role.write ? (
          <p>Read-only access. Ask an Editor or Owner to upload.</p>
        ) : (
          role.write && (
            <form
              className="card import-form"
              onSubmit={(e) => {
                e.preventDefault();
                if (!file || !a) return;
                void m.run(
                  [a.id, file.name, file.size, file.lastModified],
                  async (key) => {
                    const d = new FormData();
                    d.set('account_id', a.id);
                    d.set('file', file);
                    const b = await api<Batch>(url(org), {
                      method: 'POST',
                      headers: { 'Idempotency-Key': key },
                      body: d,
                    });
                    router.push(href(org) + '/' + b.id);
                  },
                );
              }}
            >
              <Selector
                label="Financial account"
                value={account}
                onChange={choose}
              >
                <option value="">Choose account</option>
                {accounts.data
                  ?.filter((a) => a.state === 'active')
                  .map((a) => (
                    <option key={a.id} value={a.id}>
                      {a.name} ({a.currency})
                    </option>
                  ))}
              </Selector>
              {a && (
                <p>
                  Native currency: {a.currency}. Opening boundary:{' '}
                  {a.opening_on}.
                </p>
              )}
              <label>
                Statement file
                <input
                  className="input"
                  type="file"
                  accept=".csv,.xlsx"
                  required
                  onChange={(e) => {
                    const f = e.target.files?.[0];
                    if (
                      !f ||
                      f.size > 10485760 ||
                      !f.size ||
                      !/[.](csv|xlsx)$/i.test(f.name)
                    ) {
                      fail('Choose a nonempty CSV or XLSX, at most 10 MiB.');
                      pick(null);
                    } else {
                      fail('');
                      pick(f);
                    }
                  }}
                />
              </label>
              <p>
                UTF-8 CSV or macro-free XLSX. At most 20,000 rows and 20
                columns. No formulas or external links. Originals expire after
                24 hours unless confirmed.
              </p>
              <Button disabled={!a || !file || m.busy}>Upload privately</Button>
            </form>
          )
        )}
      </main>
    </AppShell>
  );
}
