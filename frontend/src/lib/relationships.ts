import { minor, decimal } from './transaction-money';
import type { Detail, Tx } from './transactions';
export type Register = 'transfers' | 'refunds' | 'loans';
export type Leg = Pick<
  Tx,
  'id' | 'account_id' | 'amount' | 'currency' | 'effective_at' | 'description'
> & { account_type: string; account_name: string };
type Common = {
  id: string;
  revision: number;
  created_at: string;
  updated_at: string;
};
type Stamp = {
  action: string;
  actor_id: string;
  at: string;
  reason?: string;
  revision: number;
};
export type LinkRecord = Common & {
  state: 'matched' | 'unmatched';
  history: Stamp[];
  outgoing?: Leg;
  incoming?: Leg;
  original?: Leg;
  refund?: Leg;
  kind?: string;
  original_revision?: number;
  original_component_no?: number;
  remaining_refundable?: string;
  actual_rate?: string | null;
  processor_payout?: boolean;
  reporting?: {currency:string;translation_effect:string|null;outgoing:{base_amount:string|null;kind:string;rate:string|null};incoming:{base_amount:string|null;kind:string;rate:string|null}};
};
export type Loan = Common & {
  name: string;
  currency: string;
  direction: 'lent' | 'borrowed';
  opening_principal: string;
  opening_date: string;
  opening_timezone: string;
  principal_outstanding: string;
  counterparty: string;
  status: 'open' | 'closed';
  principal_history?: {
    transaction_id: string;
    effective_at: string;
    classification_revision: number;
    component_no: number;
    amount: string;
    principal_after_instant: string;
  }[];
};
export type Refundable = {
  component_no: number;
  revision: number;
  amount: string;
  remaining: string;
  kind: string;
};
export type RelatedDetail = Detail & { refundable_components: Refundable[] };
export { minor } from './transaction-money';
export function difference(total: string, remaining: string) {
  const places = (remaining.split('.')[1] || '').length;
  return decimal(
    minor(total.replace(/^-/, ''), places) - minor(remaining, places),
    places,
  );
}
export const legLabel = (x: Pick<Leg, 'description' | 'currency' | 'amount'>) =>
  x.description + ' · ' + x.amount + ' ' + x.currency;
