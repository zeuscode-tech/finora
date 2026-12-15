import type { Detail } from './transactions';
export type Direction = 'receivable' | 'payable';
export type Status = 'open' | 'partially_settled' | 'settled' | 'cancelled';
export type ObligationRow = {
  id: string;
  revision: number;
  direction: Direction;
  counterparty: string;
  currency: string;
  total_amount: string;
  settled_amount: string;
  outstanding_amount: string | null;
  status: Status;
  overdue: boolean;
  issued_on: string | null;
  due_on: string | null;
  description: string;
};
export type Totals = {
  direction: Direction;
  currency: string;
  count: number;
  face_amount: string;
  settled_amount: string;
  outstanding_amount: string;
};
export type Register = {
  items: ObligationRow[];
  meta: { next_cursor?: string };
  totals: Totals[];
};
export type Settlement = {
  id: string;
  obligation_id: string;
  transaction_id: string;
  account_id: string;
  source_id: string;
  source: {
    id: string;
    type: string;
    provider_lineage?:import('./banking').Lineage;
    import_lineage: null | {
      batch_id: string;
      record_id: string;
      row: number;
      worksheet: string;
      row_hash: string;
      preview_revision: number;
    };
  };
  classification_revision: number;
  classification_component_no: number;
  classification_kind: string;
  valuation_revision: number;
  valuation: {
    id: string;
    revision: number;
    kind: string;
    base_currency: string;
    base_amount: string | null;
    unavailable_reason: string | null;
  };
  effective_at: string;
  business_date: string;
  business_timezone: string;
  native_currency: string;
  obligation_currency: string;
  amount_native: string;
  amount_obligation_currency: string;
  component_available_native: string;
  execution_kind: string;
  actual_rate: string | null;
  execution_reason: string | null;
  execution_reference: string | null;
  execution_on: string | null;
  state: 'active' | 'released';
  created_at: string;
  author_id: string;
  released_at: string | null;
  release_reason: string | null;
  released_by: string | null;
};
export type Obligation = ObligationRow & {
  settlements: Settlement[];
  history_meta: { limit: number; next_cursor?: string };
  history: {
    kind: string;
    revision: number;
    effective_on: string;
    recorded_at: string;
    due_on: string | null;
    reason: string | null;
    author_id: string;
    settlement_id: string | null;
    reviewed_classification_revision?: number | null;
    reviewed_valuation_revision?: number | null;
  }[];
  as_of: string;
  known_at: string;
};
export type PaymentComponent = {
  component_no: number;
  classification_revision: number;
  kind: string;
  amount: string;
  allocated_native: string;
  available_native: string;
  eligible: boolean;
  reason?: string | null;
};
export type ActiveLink = {
  obligation_id: string;
  settlement_id: string;
  amount_native: string;
  component_no: number;
};
export type LinkPage = {
  total: number;
  has_more: boolean;
  next_cursor?: string;
};
export type Payment = Detail & {
  obligation_links_meta?: LinkPage;
  settlement_components: PaymentComponent[];
  obligation_links: ActiveLink[];
  obligation_protected: boolean;
};
export type Review = {
  title: string;
  summary: [string, string][];
  method: 'POST' | 'PATCH';
  url: string;
  body: Record<string, unknown>;
  revision?: number;
};
export const statuses: Status[] = [
  'open',
  'partially_settled',
  'settled',
  'cancelled',
];
export const human = (s: string) => s.replaceAll('_', ' ');
export function permitted(direction: Direction, c: PaymentComponent) {
  return (
    c.eligible &&
    (direction === 'receivable'
      ? c.kind === 'operating_revenue' && !c.amount.startsWith('-')
      : ['operating_expense', 'asset_purchase'].includes(c.kind) &&
        c.amount.startsWith('-'))
  );
}
