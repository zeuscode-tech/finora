import { api } from './api';
export type Role = 'owner' | 'editor' | 'viewer';
export type Stock = { amount: string; currency: string };
export type Account = {
  id: string;
  name: string;
  type: 'bank' | 'cash' | 'processor';
  currency: string;
  state: 'active' | 'archived';
  source_kind: 'statement' | 'manual';
  opening_on: string;
  opening_balance: Stock;
  observed_balance: (Stock & { as_of: string }) | null;
  ledger_balance: Stock & {
    inflows: string;
    outflows: string;
    net: string;
    opening_id: string;
    as_of: string;
    coverage: 'not_assessed';
  };
  provider_mapping?:{connection_id:string;external_account_id:string}|null;
  reconciliation_status: 'not_assessed';
  revision: number;
};
export type Observation = Stock & {
  id: string;
  account_id: string;
  as_of: string;
  source_kind: 'manual';
  version?: number;
};
export type Currencies = { code: string; minor_units: number }[];
export type List = {
  items: Account[];
  meta: {
    next_cursor?: string;
    opening_totals: Stock[];
    ledger_totals: Stock[];
    currencies: Currencies;
  };
};
export type History = { items: Observation[]; meta: { next_cursor?: string } };
export { amountError } from './money-input';
export function sendFinancial<T>(
  path: string,
  body: unknown,
  method: 'POST' | 'PATCH',
  guard: string,
) {
  return api<T>(path, {
    method,
    body: JSON.stringify(body),
    headers: method === 'POST' ? { 'Idempotency-Key': guard } : { 'If-Match': '"' + guard + '"' },
  });
}
export function localInputNow() {
  const now = new Date();
  return new Date(now.getTime() - now.getTimezoneOffset() * 60000).toISOString().slice(0, 16);
}
