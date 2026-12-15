import { api } from './api';
import type { Stock } from './accounts';
export const kinds = [
  'operating_revenue',
  'operating_expense',
  'nonoperating_cash',
  'transfer',
  'loan_principal',
  'owner_equity',
  'asset_purchase',
  'refund_revenue',
  'refund_expense',
  'unclassified',
] as const;
export type Kind = (typeof kinds)[number];
export type Category = {
  id: string;
  name: string;
  kind: Kind;
  archived: boolean;
  revision: number;
};
export type Component = {
  component_no: number;
  amount: string;
  kind: Kind;
  category_id?: string;
  loan_id?: string;
};
export type HistoryRow = {
  revision: number;
  reason: string;
  author_id: string;
  at: string;
  allocations: Component[];
};
export type Tx = Stock & {
  id: string;
  account_id: string;
  description: string;
  effective_at: string;
  status: 'posted' | 'voided' | 'pending';
  revision: number;
  current_revision: number;
  source_id: string;
  classification_state: string;
  source_type?:string;
  provider_lineage?:import('./banking').Lineage;
  reverses_id: string | null;
  compensation_id: string | null;
};
export type Detail = Tx & {
  valuation: import('./fx').FlowValue;
  counterparty?: string;
  source: {
    id: string;
    event_id: string;
    fingerprint: string;
    first_seen_at: string;
    type: 'manual'|'statement'|'import_reversal'|'provider'|'provider_reversal';
    provider_lineage?:import('./banking').Lineage;
    import_lineage?:{batch_id:string;record_id:string;row:number;worksheet:string;row_hash:string;preview_revision:number};
    original_amount: string;
    currency: string;
    author_id: string;
  };
  history: HistoryRow[];
  unresolved_kinds: Kind[];
  relationships: {
    type: 'transfers' | 'refunds';
    id: string;
    state: string;
    revision: number;
  }[];
  voided_at: string | null;
};
export type Page<T> = { items: T[]; meta: { next_cursor?: string } };
export const endpoint = (org: string) => '/organizations/' + org;
export const href = (org: string) => '/o/' + org;
export const label = (s: string) => s.replaceAll('_', ' ');
export async function allPages<T>(resource: string): Promise<T[]> {
  const result: T[] = [];
  const seen = new Set<string>();
  let cursor = '';
  do {
    const q = new URLSearchParams({ limit: '100' });
    if (cursor) q.set('cursor', cursor);
    const res = await api<Page<T>>(
      resource + (resource.includes('?') ? '&' : '?') + q,
    );
    result.push(...res.items);
    cursor = res.meta.next_cursor || '';
    if (seen.has(cursor)) throw Error('Repeated pagination cursor.');
    seen.add(cursor);
  } while (cursor);
  return result;
}
export function mutate<T>(
  path: string,
  body: unknown,
  method: 'POST' | 'PATCH' | 'DELETE',
  key?: string,
  rev?: number|string,
) {
  const headers: Record<string, string> = {};
  if (key) headers['Idempotency-Key'] = key;
  if (rev !== undefined) headers['If-Match'] = typeof rev==="string"?rev:'"'+rev+'"';
  return api<T>(path, { method, headers, body: JSON.stringify(body) });
}
