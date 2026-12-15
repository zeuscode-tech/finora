/** All identifiers are Finora UUIDs, never provider-native account/item IDs. */
const segment = encodeURIComponent;
export const bankApi = (org: string) =>
  '/organizations/' + segment(org) + '/integrations';
export const bankHome = (org: string) => '/o/' + segment(org) + '/integrations';
export const bankConnection = (org: string, id: string) =>
  bankHome(org) + '/connections/' + segment(id);
export const bankInbox = (org: string, id: string) =>
  bankConnection(org, id) + '/inbox';
export const bankEvidence = (org: string, id: string, event: string) =>
  bankInbox(org, id) + '/' + segment(event);
export const rulesApi = (org: string) =>
  '/organizations/' + segment(org) + '/automation';
export const rulesHref = (org: string) =>
  '/o/' + segment(org) + '/automation/rules';
export type Page<T> = { items: T[]; total: number; next_cursor: string | null };
export type Mode = 'disabled' | 'synthetic_test' | 'plaid_sandbox';
export type Capabilities = {
  mode: Mode;
  available: boolean;
  synthetic: boolean;
  reason: string;
  scopes: string[];
};
export type Connection = {
  id: string;
  mode: Mode;
  state: string;
  generation: number;
  revision: number;
  etag: string;
  synthetic: boolean;
  delegated_sync: boolean;
  last_attempt_at: string | null;
  last_success_at: string | null;
  provider_updated_at: string | null;
  last_error: string;
  remote_revocation: string;
  consent_expires_at: string | null;
};
export type Consent = {
  id: string;
  state: string;
  link_token: string;
  link_mode: 'create' | 'update';
  mode: Mode;
  expires_at: string;
};
export type ExternalAccount = {
  id: string;
  label: string;
  mask: string;
  account_kind: string;
  currency: string | null;
  supported: boolean;
  active: boolean;
  financial_account_id: string | null;
  revision: number;
};
export type Job = {
  id: string;
  state: string;
  origin: string;
  attempts: number;
  error_code: string;
  fetched: number;
  staged: number;
  created_at: string;
  completed_at: string | null;
};
export type Schedule = {
  id: string | null;
  connection_id: string;
  enabled: boolean;
  interval_hours: number;
  revision: number;
  generation: number;
  next_due_at: string | null;
  paused_reason: string | null;
};
export const modes: Record<Mode, string> = {
  disabled: 'Bank connections disabled',
  synthetic_test: 'Synthetic test data',
  plaid_sandbox: 'Plaid Sandbox · test data only',
};
export const pretty = (value: string | null | undefined) =>
  value ? value.replaceAll('_', ' ') : 'Not reported';
export const nativeValue = (currency: string | null, amount: string | null) =>
  currency && amount !== null && /^-?\d+(?:\.\d+)?$/.test(amount)
    ? currency + ' ' + amount
    : 'Not provided';
export function pageQuery(cursor: string, filter?: Record<string, string>) {
  const q = new URLSearchParams({ limit: '25' });
  if (cursor) q.set('cursor', cursor);
  for (const [k, v] of Object.entries(filter || {})) if (v) q.set(k, v);
  return '?' + q;
}
export function availableConsent(c: Capabilities, role: string) {
  return (
    role === 'owner' &&
    c.available === true &&
    (c.mode === 'synthetic_test' || c.mode === 'plaid_sandbox')
  );
}
export function sameNativeAccount(
  external: Pick<ExternalAccount, 'supported' | 'active' | 'currency'>,
  local: { type: string; currency: string; state: string },
) {
  return (
    external.supported &&
    external.active &&
    external.currency !== null &&
    local.type === 'bank' &&
    local.state === 'active' &&
    external.currency === local.currency
  );
}
export type Lineage = {
  connection_id: string;
  event_id: string;
  precision?: string;
  source_utc_offset?: string | null;
  native_minor_units?: number | null;
  date?: string | null;
  version?: number;
};
export const uuid = /^[a-f\d]{8}-(?:[a-f\d]{4}-){3}[a-f\d]{12}$/i;
export function lineageHref(org: string, p: unknown) {
  if (!p || typeof p !== 'object') return null;
  const x = p as Partial<Lineage>;
  return typeof x.connection_id === 'string' &&
    uuid.test(x.connection_id) &&
    typeof x.event_id === 'string' &&
    uuid.test(x.event_id)
    ? bankEvidence(org, x.connection_id, x.event_id)
    : null;
}
export const states = [
  'pending',
  'eligible',
  'needs_review',
  'invalid',
  'unmapped',
  'excluded',
  'posted',
  'duplicate',
  'disputed',
  'removed',
  'superseded',
  'correction_required',
  'metadata_changed',
  'corrected',
];
export type EventRow = {
  id: string;
  connection_id: string;
  status: string;
  currency: string | null;
  amount: string | null;
  effective_date: string | null;
  native_minor_units?: number | null;
  source_utc_offset?: string | null;
  precision: string;
  description: string;
  change: string;
  version: number;
  pending: boolean;
  can_review: boolean;
};
export type Candidate = {
  id: string;
  amount: string;
  currency: string;
  effective_at: string;
  description: string;
  status: string;
  source_type: string;
};
export const decisionNames = {
  approve: 'Approve posting',
  distinct: 'Keep distinct and post',
  duplicate: 'Link as duplicate',
  exclude: 'Exclude from posting',
  compensate: 'Approve compensation',
  accept_metadata: 'Accept metadata only',
};
export type Decision = keyof typeof decisionNames;
export type EventHistory = {
  id: string;
  version: number;
  change: string;
  pending: boolean;
  effective_date: string | null;
  created_at: string;
  issue: string | null;
};
export type Outcome = {
  id: string;
  event_id: string;
  action: Decision;
  movement_id: string | null;
  reason: string | null;
  created_at: string;
};
export type EventDetail = EventRow & {
  compensation_preview: {
    movement_id: string;
    amount: string;
    currency: string;
  } | null;
  etag: string;
  allowed_actions: Decision[];
  candidates: Candidate[];
  history: EventHistory[];
  history_total: number;
  candidates_truncated: boolean;
  pending_event_id: string | null;
  issue?: string | null;
  effective_timestamp?: string | null;
  latest_outcome: Outcome | null;
  financial_account_id: string | null;
  source_amount?: string | null;
  recorded_at?: string;
  blocking_reason?: string | null;
};
export type Rule = {
  id: string;
  revision: number;
  name: string;
  priority: number;
  field: 'description' | 'counterparty';
  operator: 'exact' | 'contains';
  literal: string;
  sign: 'positive' | 'negative';
  currency: string;
  category_id: string;
  category_name: string;
  category_kind: string;
  reason: string;
  account_id: string | null;
  source_kind: string | null;
  min_amount: string | null;
  max_amount: string | null;
  author_id: string;
  archived: boolean;
  created_at: string;
};
export type Suggestion = {
  id: string;
  transaction_id: string;
  revision: number;
  state: 'suggested' | 'ambiguous' | 'no_match' | 'accepted' | 'rejected';
  amount: string;
  currency: string;
  transaction_revision: number;
  classification_revision: number;
  category_id: string | null;
  category_name: string | null;
  matches: {
    rule_id: string;
    rule_revision: number;
    name: string;
    priority: number;
    field: string;
    operator: string;
    category_id: string;
    category_name: string;
    matched_at_priority: boolean;
  }[];
  outcome: null | {
    decision: string;
    reason: string;
    actor_id: string;
    created_at: string;
    result_classification_revision: number;
  };
};
export const quoted = (revision: number | string) =>
  typeof revision === 'string' && /^"[^"]+"$/.test(revision)
    ? revision
    : '"' + String(revision) + '"';

/** An explicit negative zero offset means the source's local offset is unknown (RFC 3339). */
export function sourceOffset(
  precision: string | undefined,
  offset: string | null | undefined,
) {
  if (precision !== 'timestamp') return 'Not provided';
  if (offset === '-00:00') return '-00:00 (local offset unknown)';
  return offset && /^(?:Z|[+-](?:[01][0-9]|2[0-3]):[0-5][0-9])$/.test(offset)
    ? offset
    : 'Not provided';
}

/** A derived date anchor is not an observed intraday timestamp. */
export function sourceEffective(
  when: string | null | undefined,
  lineage: Lineage | null | undefined,
  origin?: string,
) {
  // The compensation is a separate dated ledger movement, never backdated to a provider revision.
  if (origin === 'provider_reversal')
    return when
      ? when + ' · correction posting time'
      : 'Correction posting time not reported';
  if (origin === 'provider' && !lineage)
    return (
      'Ledger effective: ' +
      (when || 'not reported') +
      ' · bank time not reported'
    );
  if (lineage?.precision === 'date_only')
    return (
      (lineage.date || 'Date not reported') +
      ' · date only; intraday order unknown'
    );
  if (lineage?.precision === 'unknown') return 'Effective time not reported';
  if (when && lineage?.precision === 'timestamp' && lineage.source_utc_offset)
    return (
      when +
      ' · source UTC offset: ' +
      sourceOffset(lineage.precision, lineage.source_utc_offset)
    );

  return when || 'Effective time not reported';
}
export function validDecision(
  item: Pick<EventDetail, 'allowed_actions' | 'candidates'> &
    Partial<Pick<EventDetail, 'compensation_preview'>>,
  action: Decision | '',
  target: string,
) {
  if (
    !action ||
    !Object.hasOwn(decisionNames, action) ||
    !item.allowed_actions.includes(action)
  )
    return false;
  if (
    action === 'compensate' &&
    (!item.compensation_preview ||
      !uuid.test(item.compensation_preview.movement_id) ||
      !/^[A-Z]{3}$/.test(item.compensation_preview.currency) ||
      !/^-?\d+(?:\.\d+)?$/.test(item.compensation_preview.amount) ||
      !/[1-9]/.test(item.compensation_preview.amount))
  )
    return false;
  return action === 'duplicate'
    ? item.candidates.some((c) => c.id === target && c.status === 'posted')
    : !target;
}

export function canReconnect(
  c: Pick<Connection, 'mode' | 'state' | 'remote_revocation'>,
) {
  if (c.mode !== 'synthetic_test' && c.mode !== 'plaid_sandbox') return false;
  if (
    c.remote_revocation === 'pending' ||
    c.remote_revocation === 'unconfirmed'
  )
    return false;
  return (
    c.state === 'degraded' ||
    c.state === 'reconnect_required' ||
    (c.mode === 'synthetic_test' &&
      c.state === 'revoked' &&
      c.remote_revocation === 'confirmed')
  );
}

/** Fail closed if the server-issued Link session does not match the flow the owner reviewed. */
export function expectedLinkMode(
  a: Pick<Consent, 'mode' | 'link_mode'>,
  c?: Pick<Connection, 'mode' | 'state' | 'remote_revocation'>,
) {
  if (c && (c.mode !== a.mode || !canReconnect(c))) return false;
  return a.mode === 'synthetic_test'
    ? a.link_mode === 'create'
    : a.mode === 'plaid_sandbox' && a.link_mode === (c ? 'update' : 'create');
}
export type ConsentBody =
  | {
      attempt_id: string;
      state: string;
      public_token: string;
      link_session_id?: never;
    }
  | {
      attempt_id: string;
      state: string;
      link_session_id: string;
      public_token?: never;
    };

/** Only the minimum proof goes back to Finora. Never forward Link's account/institution metadata.
 * Update is a server-verifiable handoff on an existing item; it never exchanges a public token. */
export function consentBody(
  a: Consent,
  publicToken: unknown,
  session: unknown,
): ConsentBody | null {
  const base = { attempt_id: a.id, state: a.state };
  if (
    a.mode === 'synthetic_test' &&
    a.link_mode === 'create' &&
    publicToken &&
    publicToken === a.link_token
  )
    return { ...base, public_token: a.link_token };
  if (
    a.mode !== 'plaid_sandbox' ||
    !/^link-sandbox-[A-Za-z0-9_-]+$/.test(a.link_token) ||
    a.link_token.length > 256
  )
    return null;
  if (a.link_mode === 'update')
    return typeof session === 'string' &&
      /^[A-Za-z0-9._:+/=-]{1,256}$/.test(session)
      ? { ...base, link_session_id: session }
      : null;
  if (
    a.link_mode === 'create' &&
    typeof publicToken === 'string' &&
    /^public-sandbox-[A-Za-z0-9_-]+$/.test(publicToken) &&
    publicToken.length <= 256
  )
    return { ...base, public_token: publicToken };
  return null;
}

/** Earliest permitted retry is never before the server's Retry-After. No automatic request. */
export function retryTime(value: string | null | undefined, now: number) {
  if (value && /^[0-9]+$/.test(value))
    return Math.min(8.64e15, now + Number(value) * 1000);
  const date = value ? Date.parse(value) : NaN;
  return Number.isFinite(date) ? Math.max(now, date) : now + 5_000;
}

/** Single ephemeral command: retries cannot alter the callback result, allocate another exchange,
 * exceed the provider wait/owner session, or run indefinitely. Never persist this object. */
export function consentVerification(
  body: ConsentBody,
  key: string,
  expires: number,
) {
  const request = Object.freeze({ key, body: Object.freeze({ ...body }) });
  let tries = 0,
    notBefore = 0;
  return {
    get tries() {
      return tries;
    },
    defer(until: number) {
      notBefore = Math.max(notBefore, until);
    },
    take(now: number) {
      if (
        !Number.isFinite(expires) ||
        !Number.isFinite(now) ||
        now < notBefore ||
        now >= expires ||
        tries >= 5
      )
        return null;
      tries++;
      return request;
    },
  };
}
