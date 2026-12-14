import type { Role } from './accounts';

export type Scope = {
  account_id: string;
  period_start: string;
  period_end: string;
};
export type Access = {
  user_id: string;
  role: Role;
  state: 'active' | 'revoked';
};
export type CoverageState = 'not_assessed' | 'partial' | 'attested';
export type Snapshot = {
  id: string;
  amount: string;
  as_of: string;
  version: number;
};
export type Declared = {
  id: string;
  period_start: string;
  period_end: string;
  timezone: string;
  source_type: 'statement' | 'manual';
  source_reference: string;
  reason: string;
  batch_id: string | null;
  actor_id: string;
  created_at: string;
  supersedes_id: string | null;
  nonmovement_reason: string | null;
  eligible: boolean;
};
export type Source = {
  batch_id: string;
  status: string;
  preview_id: string | null;
  preview_version: number | null;
  mapping_id: string | null;
  mapping_version: number | null;
  posted: number;
  skipped: number;
  invalid: number;
  ignored: number;
  unresolved: number;
  original_available: boolean;
  raw_available: boolean;
  in_scope_posted: number;
  date_only: number;
  invalid_resolved: boolean;
  eligible: boolean;
};
export type Coverage = {
  state: CoverageState;
  reason_codes: string[];
  fingerprint: string;
  gaps: { period_start: string; period_end: string }[];
  declarations: Declared[];
  sources: Source[];
  gap_count: number;
  declaration_count: number;
  source_count: number;
  meta: { next_cursor?: string };
};
export type Figures = Scope & {
  currency: string;
  minor_units: number;
  timezone: string;
  local_start: string;
  local_end: string;
  opening: string;
  inflows: string;
  outflows: string;
  net: string;
  expected_closing: string;
  posting_count: number;
  observation_cutoff: string;
  coverage: CoverageState;
  report_reasons: string[];
  fingerprint: string;
};
export type Preview = Figures & {
  snapshot_candidates: Snapshot[];
  coverage_summary: Partial<Coverage>;
};
export type Check = Figures & {
  id: string;
  revision: number;
  previous_id: string | null;
  opening_id: string;
  observed_closing: string | null;
  variance: string | null;
  snapshot_id: string | null;
  arithmetic: 'unknown' | 'matched' | 'variance';
  status: 'incomplete' | 'unreconciled' | 'reconciled';
  reviewed: boolean;
  stale: boolean;
  report_stale: boolean;
  reason_codes: string[];
  reason: string;
  actor_id: string;
  known_at: string;
  created_at: string;
  policy_version: string;
  data_revision: number;
  account_revision: number;
  evidence_count: number;
};
export type Saved = Check & Preview;
export type Evidence = {
  position: number;
  kind: 'posting' | 'coverage' | 'relationship';
  transaction_id: string | null;
  source_id: string | null;
  fx_snapshot_id: string | null;
  classification_revision: number | null;
  amount: string | null;
  effective_at: string | null;
  details: Record<string, unknown>;
};
export type EvidencePage = {
  items: Evidence[];
  meta: { total: number; next_cursor?: string; fingerprint: string };
};

export const coverageName = {
  not_assessed: 'Not assessed',
  partial: 'Coverage gaps',
  attested: 'Operator-attested',
};
export const arithmeticName = {
  unknown: 'No observation',
  matched: 'Balance matched',
  variance: 'Balance differs',
};
export const statusName = {
  incomplete: 'Incomplete',
  reconciled: 'Reconciled',
  unreconciled: 'Unreconciled',
};

export function canWrite(access: Access | null) {
  return (
    access?.state === 'active' &&
    (access.role === 'owner' || access.role === 'editor')
  );
}
export function isConfirmed(
  c: Pick<
    Check,
    'arithmetic' | 'coverage' | 'reviewed' | 'stale' | 'variance' | 'status'
  >,
) {
  return (
    c.status === 'reconciled' &&
    c.reviewed === true &&
    c.stale === false &&
    c.coverage === 'attested' &&
    c.arithmetic === 'matched' &&
    direction(c.variance) === 'equal'
  );
}
export function canReview(
  c: Pick<
    Check,
    | 'arithmetic'
    | 'coverage'
    | 'reviewed'
    | 'stale'
    | 'report_stale'
    | 'variance'
    | 'status'
  >,
) {
  return (
    c.stale === false &&
    c.report_stale === false &&
    c.reviewed === false &&
    c.arithmetic === 'matched' &&
    c.coverage === 'attested' &&
    c.status === 'incomplete' &&
    direction(c.variance) === 'equal'
  );
}
export function direction(amount: string | null) {
  if (amount === null) return 'unknown';
  if (!/^-?\d+(?:\.\d+)?$/.test(amount)) throw Error('Invalid native amount.');
  if (!/[1-9]/.test(amount)) return 'equal';
  return amount.startsWith('-') ? 'below' : 'above';
}
export function nativeAmount(
  amount: string | null,
  code: string,
  units: number,
  withSign = false,
) {
  if (amount === null) return '—';
  const sign = direction(amount);
  const [whole, frac = ''] = amount.replace(/^-/, '').split('.');
  if (
    !Number.isInteger(units) ||
    units < 0 ||
    units > 8 ||
    /[1-9]/.test(frac.slice(units))
  )
    throw Error('Unexpected minor units.');
  const prefix =
    sign === 'below' ? '−' : withSign && sign === 'above' ? '+' : '';
  return (
    prefix +
    code +
    ' ' +
    BigInt(whole).toLocaleString('en-US') +
    (units ? '.' + frac.slice(0, units).padEnd(units, '0') : '')
  );
}

/** Plain business dates go to the server untouched. The server resolves local
 * midnight (including DST). A browser in a different zone never shifts dates.
 */
export function dayInZone(zone: string, instant = new Date()) {
  const parts = new Intl.DateTimeFormat('en-US', {
    timeZone: zone,
    year: 'numeric',
    month: '2-digit',
    day: '2-digit',
  }).formatToParts(instant);
  return ['year', 'month', 'day']
    .map((type) => parts.find((p) => p.type === type)?.value)
    .join('-');
}
export function periodIssue(
  start: string,
  end: string,
  opening: string,
  today: string,
) {
  if (
    ![start, end].every(
      (d) =>
        /^\d{4}-\d{2}-\d{2}$/.test(d) &&
        !isNaN(Date.parse(d)) &&
        new Date(d).toISOString().slice(0, 10) === d,
    )
  )
    return 'Choose both calendar dates.';
  if (end <= start) return 'Choose an exclusive end after the start.';
  if (start < opening)
    return (
      'This account only existed from ' +
      opening +
      '. Start on or after that date.'
    );
  if (end > today)
    return 'Choose a period that has already ended in the reporting timezone.';
  return '';
}

export function scopeParams(scope: Scope) {
  return new URLSearchParams({
    account_id: scope.account_id,
    period_start: scope.period_start,
    period_end: scope.period_end,
  });
}
export function historyUrl(org: string, account = '') {
  return (
    '/o/' +
    org +
    '/reconciliation' +
    (account ? '?account_id=' + encodeURIComponent(account) : '')
  );
}
export function newCheckUrl(org: string, account = '', from = '', to = '') {
  const params = new URLSearchParams({ new: '1' });
  if (account) params.set('account_id', account);
  if (from && to) {
    params.set('from', from);
    params.set('to_exclusive', to);
  }
  return historyUrl(org) + '?' + params;
}
export const root = (org: string) =>
  '/organizations/' + org + '/reconciliations';
