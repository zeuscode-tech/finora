'use client';
import { useState, type ReactNode } from 'react';
import { ApiFailure } from '@/lib/api';
import type { LinkPage } from '@/lib/obligations';
import { Msg } from './finance-shared';
import { Button } from './ui';
/** The command service computes totals and protection for ALL links; paginate only display rows. */
export function DependencyList<T extends { settlement_id: string }>({
  initial,
  meta,
  fetchPage,
  render,
  more,
  onReload,
}: {
  initial: T[];
  meta?: LinkPage;
  fetchPage: (cursor: string) => Promise<{ rows: T[]; meta: LinkPage }>;
  render: (row: T) => ReactNode;
  more: string;
  onReload: () => void;
}) {
  const [rows, setRows] = useState(initial),
    [page, setPage] = useState(meta),
    [busy, pending] = useState(false),
    [err, fail] = useState('');
  async function advance() {
    if (!page?.has_more || !page.next_cursor || busy) return;
    pending(true);
    fail('');
    try {
      const add = await fetchPage(page.next_cursor);
      if (
        add.meta.total !== page.total ||
        (add.meta.has_more &&
          (!add.meta.next_cursor || add.meta.next_cursor === page.next_cursor))
      )
        throw Error(
          'The dependency list changed. Reload it before continuing.',
        );
      setRows((before) =>
        Array.from(
          new Map(
            [...before, ...add.rows].map((row) => [row.settlement_id, row]),
          ).values(),
        ),
      );
      setPage(add.meta);
    } catch (e) {
      fail(
        e instanceof ApiFailure && e.status === 412
          ? 'The dependency list changed. Reload the current record before continuing.'
          : e instanceof Error
            ? e.message
            : 'Unable to load dependencies.',
      );
    } finally {
      pending(false);
    }
  }
  return (
    <div>
      {page && (
        <p role="status">
          Showing {rows.length} of {page.total} active allocations.
        </p>
      )}
      {rows.map((r) => (
        <p key={r.settlement_id}>{render(r)}</p>
      ))}
      <Msg message={err} />
      {err ? (
        <Button type="button" variant="secondary" onClick={onReload}>
          Reload current record
        </Button>
      ) : (
        page?.has_more && (
          <Button
            type="button"
            variant="secondary"
            disabled={busy}
            onClick={advance}
          >
            {busy ? 'Loading allocations…' : more}
          </Button>
        )
      )}
    </div>
  );
}
