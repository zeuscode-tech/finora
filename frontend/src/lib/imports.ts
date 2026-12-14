export type Counts = {
  ready?: number;
  duplicate?: number;
  blocked?: number;
  possible?: number;
  ignored?: number;
  detected?: number;
  posted?: number;
  skipped?: number;
  errors?: number;
  net?: string;
  currency?: string;
  compensated?: number;
  ledger_before?: string;
  ledger_after?: string;
};
export type Mapping = {
  id: string;
  name: string;
  version: number;
  format?: string;
  config: Record<string, unknown>;
};
export type Batch = {
  rollback_blockers_meta?:import("./obligations").LinkPage;
  rollback_blockers?: {transaction_id:string;obligation_id:string;settlement_id:string}[];
  id: string;
  account_id: string;
  filename: string;
  format: string;
  status: string;
  revision: number;
  preview_revision: number;
  digest: string | null;
  counts: Counts;
  structure: {
    worksheets?: string[];
    column_count?: number;
    suggested_delimiter?: string;
  };
  byte_length: number;
  created_at: string;
  expires_at: string;
  raw_expires_at: string;
  original_purged: boolean;
  error: string;
  job: { action: string; phase: string; attempt: number; error: string } | null;
  mapping: Mapping | null;
};
export type Row = {
  id: string;
  coordinate: number;
  worksheet: string;
  decision: string;
  reason: string;
  evidence: {
    amount?: string;
    currency?: string;
    effective_at?: string;
    description?: string;
    candidates?: string[];
    fx?: string;
    precision?: string;
    target_id?: string;
  };
  outcome: string | null;
  transaction_id: string | null;
};
export type Page<T> = { items: T[]; meta: { next_cursor?: string } };
export const url = (org: string) => '/organizations/' + org + '/imports';
export const href = (org: string) => '/o/' + org + '/imports';
export const active = (b: Batch) =>
  b.job?.phase === 'queued' || b.job?.phase === 'running';

/** Bind review to the server's immutable digest and row count, never to rounded client totals. */
export function approval(
  b: Batch,
  acceptErrors: boolean,
): { digest: string; expected_rows: number; accept_errors: boolean } | null {
  if (
    b.status !== 'previewed' ||
    active(b) ||
    !b.digest ||
    b.counts.ready === undefined ||
    b.counts.possible !== 0 ||
    ((b.counts.blocked ?? 0) > 0 && !acceptErrors)
  )
    return null;
  return {
    digest: b.digest,
    expected_rows: b.counts.ready,
    accept_errors: acceptErrors,
  };
}
