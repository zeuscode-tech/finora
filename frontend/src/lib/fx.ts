/** Exact decimal strings in and out. Exponents are counts, never financial amounts. */
export type ReferenceRate = {
  id: string;
  provider: string;
  source_revision: string;
  digest: string;
  effective_on: string;
  published_at: string | null;
  recorded_at: string;
  rate: string;
  from_currency: string;
  to_currency: string;
};
export type Frozen = {
  id: string;
  revision: number;
  kind: 'identity' | 'actual' | 'reference' | 'manual' | 'missing';
  rate: string | null;
  rate_on: string | null;
  base_amount: string | null;
  reason: string;
  reason_code: string | null;
  method: string;
  actor_id: string | null;
  reference: ReferenceRate | null;
  transfer_id: string | null;
  transfer_revision: number | null;
  reporting_timezone: string;
  created_at: string;
  classification_revision: number;
  org_revision: number;
  supersedes_id: string | null;
  source_units: number;
  target_units: number;
};
export type FlowValue = {
  etag: string;
  current: Frozen | null;
  history: Frozen[];
  evidence_changed: boolean;
  manual_allowed: boolean;
  base_currency: string;
  target_units: number;
  business_date: string;
  status: string;
  allocations: {
    component_no: number;
    base_amount: string | null;
    kind: string;
  }[];
};
export type QueueEntry = {
  transaction_id: string;
  account_id: string;
  description: string;
  business_date: string;
  original_amount: string;
  from_currency: string;
  to_currency: string;
  reason_code: string | null;
  valuation: Frozen | null;
};
export type FlowSummary = {
  known_subtotal: string | null;
  known_count: number;
  missing_count: number;
  fx_status: string;
  currency: string;
};
function pieces(raw: string) {
  const neg = raw.startsWith('-'),
    [head, frac = ''] = (neg ? raw.slice(1) : raw).split('.');
  return {
    num: (neg ? -1n : 1n) * BigInt(head + frac),
    den: 10n ** BigInt(frac.length),
  };
}
function fmt(v: bigint, u: number) {
  const abs = (v < 0n ? -v : v).toString().padStart(u + 1, '0');
  return (
    (v < 0n ? '-' : '') + (u ? abs.slice(0, -u) + '.' + abs.slice(-u) : abs)
  );
}
export function previewFx(
  native: string,
  rate: string,
  units: number,
  previous: string | null,
) {
  if (
    !/^\d{1,16}(\.\d{1,14})?$/.test(rate) ||
    !/^[0-9.]*[1-9][0-9.]*$/.test(rate)
  )
    throw Error(
      'Enter a positive decimal rate with at most 14 fractional digits.',
    );
  if (
    !/^-?\d{1,16}(\.\d{1,8})?$/.test(native) ||
    !Number.isInteger(units) ||
    units < 0 ||
    units > 8
  )
    throw Error('Invalid currency precision.');
  const a = pieces(native),
    r = pieces(rate),
    target = 10n ** BigInt(units),
    raw = a.num * r.num * target,
    den = a.den * r.den,
    abs = raw < 0n ? -raw : raw;
  const floor = abs / den,
    rem = abs % den;
  const val =
    (raw < 0n ? -1n : 1n) *
    (floor +
      (rem * 2n > den || (rem * 2n === den && floor % 2n === 1n) ? 1n : 0n));
  if ((val < 0n ? -val : val) >= 10n ** 16n * target)
    throw Error(
      'The converted amount exceeds the supported single-posting range.',
    );
  let diff = null;
  if (previous !== null) {
    const p = pieces(previous);
    diff = fmt(val - (p.num * target) / p.den, units);
  }
  return { amount: fmt(val, units), difference: diff };
}
