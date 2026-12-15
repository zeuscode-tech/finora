import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import ts from 'typescript';
const src = readFileSync(
  new URL('../src/lib/banking.ts', import.meta.url),
  'utf8',
);
const js = ts.transpileModule(src, {
  compilerOptions: {
    target: ts.ScriptTarget.ES2022,
    module: ts.ModuleKind.ESNext,
  },
}).outputText;
const {
  nativeValue,
  availableConsent,
  sameNativeAccount,
  pageQuery,
  lineageHref,
  validDecision,
  expectedLinkMode,
  consentBody,
  retryTime,
  consentVerification,
  sourceEffective,
  sourceOffset,
  quoted,
} = await import(
  'data:text/javascript;base64,' + Buffer.from(js).toString('base64')
);
test('unknown evidence is not zero; signed large native amounts are never converted or rounded', () => {
  for (const [code, amount, label] of [
    ['JPY', '0', 'JPY 0'],
    ['KWD', '-0.001', 'KWD -0.001'],
    ['USD', '999999999999999999999.99', 'USD 999999999999999999999.99'],
    ['EUR', null, 'Not provided'],
    [null, '12', 'Not provided'],
    ['USD', '1e3', 'Not provided'],
  ])
    assert.equal(nativeValue(code, amount), label);
});
test('only a configured exact test environment allows the owner to initiate consent', () => {
  for (const mode of ['production', 'disabled', 'unknown'])
    assert.equal(availableConsent({ mode, available: true }, 'owner'), false);
  for (const mode of ['synthetic_test', 'plaid_sandbox']) {
    assert.equal(availableConsent({ mode, available: true }, 'owner'), true);
    for (const role of ['editor', 'viewer', ''])
      assert.equal(availableConsent({ mode, available: true }, role), false);
    assert.equal(availableConsent({ mode, available: false }, 'owner'), false);
  }
});
test('mapping choices require same native currency, eligible and active external account, active domestic ledger bank account', () => {
  const ext = { supported: true, active: true, currency: 'EUR' },
    target = { state: 'active', type: 'bank', currency: 'EUR' };
  assert.ok(sameNativeAccount(ext, target));
  for (const patch of [
    { state: 'archived' },
    { type: 'processor' },
    { type: 'cash' },
    { currency: 'USD' },
  ])
    assert.ok(!sameNativeAccount(ext, { ...target, ...patch }));
  for (const patch of [
    { active: false },
    { currency: null },
    { supported: false },
  ])
    assert.ok(!sameNativeAccount({ ...ext, ...patch }, target));
});
test('date-only provider evidence never shows midnight as an observed transaction time', () => {
  assert.equal(
    sourceEffective('2026-01-02T00:00:00Z', {
      precision: 'date_only',
      date: '2026-01-01',
    }),
    '2026-01-01 · date only; intraday order unknown',
  );
  assert.equal(
    sourceEffective('2026-01-02T00:00:00Z', { precision: 'unknown' }),
    'Effective time not reported',
  );
  assert.equal(
    sourceEffective('2026-01-02T08:12:01Z', { precision: 'timestamp' }),
    '2026-01-02T08:12:01Z',
  );
});
test('compensation and historical bank revisions retain their distinct dates, including missing precision on older captures', () => {
  const original = { precision: 'date_only', date: '2025-01-05' };
  assert.equal(
    sourceEffective('2026-02-02T10:11:12Z', original, 'provider_reversal'),
    '2026-02-02T10:11:12Z · correction posting time',
  );
  assert.equal(
    sourceEffective('2025-01-05T00:00:00Z', null, 'provider'),
    'Ledger effective: 2025-01-05T00:00:00Z · bank time not reported',
  );
});
test('provider lineage links require both internal UUIDs and stay in the viewing organization', () => {
  const conn = 'f0907796-5bb8-4be3-b365-ed5d31de93df',
    event = 'c9b6aa9d-7a50-4d30-a382-eed15ff55c1f';
  assert.equal(
    lineageHref('organization-a', { connection_id: conn, event_id: event }),
    '/o/organization-a/integrations/connections/' + conn + '/inbox/' + event,
  );
  for (const value of [
    null,
    {},
    'id',
    { connection_id: conn, event_id: 'prior event' },
    { connection_id: '../../org-b', event_id: event },
  ])
    assert.equal(lineageHref('organization-a', value), null);
});
test('inbox pagination preserves the reviewed account/status filter and does not interpret opaque cursor', () => {
  const q = new URLSearchParams(
    pageQuery('opaque/+==', {
      status: 'needs_review',
      account_id: 'account-a',
      blank: '',
    }),
  );
  assert.deepEqual(
    [...q],
    [
      ['limit', '25'],
      ['cursor', 'opaque/+=='],
      ['status', 'needs_review'],
      ['account_id', 'account-a'],
    ],
  );
});
test('a skip must target a specific still-posted candidate; never silently post an ambiguous row', () => {
  const r = {
    allowed_actions: ['distinct', 'duplicate', 'exclude'],
    candidates: [
      { id: 'first', status: 'posted' },
      { id: 'old', status: 'voided' },
    ],
  };
  assert.ok(validDecision(r, 'duplicate', 'first'));
  assert.ok(validDecision(r, 'distinct', ''));
  for (const [act, id] of [
    ['approve', ''],
    ['duplicate', ''],
    ['duplicate', 'old'],
    ['duplicate', 'foreign'],
    ['distinct', 'first'],
    ['', ''],
  ])
    assert.ok(!validDecision(r, act, id));
  assert.equal(quoted(0), '"0"');
  assert.equal(quoted('"fingerprint"'), '"fingerprint"');
});
test('revocation pending or unconfirmed never offers reconnect; terminal verified revocation requires explicit new consent', async () => {
  const { canReconnect } = await import(
    'data:text/javascript;base64,' + Buffer.from(js).toString('base64')
  );
  for (const r of ['pending', 'unconfirmed', 'not_requested'])
    assert.equal(
      canReconnect({
        mode: 'synthetic_test',
        state: 'revoked',
        remote_revocation: r,
      }),
      false,
    );
  assert.equal(
    canReconnect({
      mode: 'synthetic_test',
      state: 'revoked',
      remote_revocation: 'confirmed',
    }),
    true,
  );
  assert.equal(
    canReconnect({
      mode: 'synthetic_test',
      state: 'degraded',
      remote_revocation: 'not_requested',
    }),
    true,
  );
  assert.equal(
    canReconnect({
      mode: 'synthetic_test',
      state: 'active',
      remote_revocation: 'confirmed',
    }),
    false,
  );
});
test('compensation requires the exact signed amount and anchor for the original owned ledger posting, not a provider replacement amount', () => {
  const record = {
    allowed_actions: ['compensate'],
    candidates: [],
    amount: '180.00',
    currency: 'USD',
  };
  const preview = {
    movement_id: 'e9284724-cc48-45d4-815f-182a3455ec18',
    amount: '-200.00',
    currency: 'USD',
  };
  assert.ok(!validDecision(record, 'compensate', ''));
  for (const changed of [
    { amount: '0.00' },
    { amount: '1e2' },
    { currency: '' },
    { movement_id: 'unknown' },
  ])
    assert.ok(
      !validDecision(
        { ...record, compensation_preview: { ...preview, ...changed } },
        'compensate',
        '',
      ),
    );
  assert.ok(
    validDecision(
      { ...record, compensation_preview: preview },
      'compensate',
      '',
    ),
  );
});

test('server-issued flow must match the explicitly reviewed provider and existing item; remote-removed Plaid item cannot reconnect', () => {
  const s = 'plaid_sandbox',
    y = 'synthetic_test',
    c = {
      mode: s,
      state: 'reconnect_required',
      remote_revocation: 'not_requested',
    };
  const attempt = (mode, link_mode) => ({ mode, link_mode });
  assert.ok(expectedLinkMode(attempt(s, 'update'), c));
  assert.ok(expectedLinkMode(attempt(s, 'create')));
  assert.ok(expectedLinkMode(attempt(y, 'create'), { ...c, mode: y }));
  assert.ok(!expectedLinkMode(attempt(s, 'update')));
  assert.ok(!expectedLinkMode(attempt(s, 'create'), c));
  assert.ok(
    !expectedLinkMode(attempt(s, 'update'), {
      ...c,
      state: 'revoked',
      remote_revocation: 'confirmed',
    }),
  );
  assert.ok(
    !expectedLinkMode(attempt(s, 'create'), {
      ...c,
      state: 'revoked',
      remote_revocation: 'confirmed',
    }),
  );
  assert.ok(!expectedLinkMode(attempt(s, 'update'), { ...c, mode: y }));
  assert.ok(!expectedLinkMode(attempt(y, 'update')));
  assert.ok(!expectedLinkMode(attempt('disabled', 'create')));
});
test('Plaid update callback forwards only its Link session ID, with no public token or accounts; create and synthetic remain separate', () => {
  const a = {
      mode: 'plaid_sandbox',
      link_mode: 'update',
      link_token: 'link-sandbox-test-item',
      id: 'test-attempt',
      state: 'local-nonce',
    },
    session = '4ed45df3-c6b7-4111-9be8-9f0f52290ff2',
    pub = 'public-sandbox-local-test-fixture',
    base = { attempt_id: a.id, state: a.state };
  assert.deepEqual(consentBody(a, null, session), {
    ...base,
    link_session_id: session,
  });
  assert.deepEqual(consentBody(a, pub, session), {
    ...base,
    link_session_id: session,
  });
  assert.equal(consentBody(a, pub, null), null);
  assert.equal(
    consentBody(a, pub, { link_session_id: session, accounts: [] }),
    null,
  );
  assert.deepEqual(consentBody(a, null, 'opaque_sbox-session:01'), {
    ...base,
    link_session_id: 'opaque_sbox-session:01',
  });
  assert.equal(consentBody(a, pub, 'not a Link session!'), null);
  assert.equal(consentBody(a, pub, 'x'.repeat(257)), null);
  assert.deepEqual(consentBody({ ...a, link_mode: 'create' }, pub, session), {
    ...base,
    public_token: pub,
  });
  assert.equal(consentBody({ ...a, link_mode: 'create' }, null, session), null);
  assert.equal(
    consentBody({ ...a, link_token: 'not-sandbox' }, pub, session),
    null,
  );
  assert.equal(
    consentBody({ ...a, mode: 'synthetic_test' }, null, session),
    null,
  );
  const syn = {
    ...a,
    mode: 'synthetic_test',
    link_mode: 'create',
    link_token: 'self-contained-synthetic-proof',
  };
  assert.deepEqual(consentBody(syn, syn.link_token, session), {
    ...base,
    public_token: syn.link_token,
  });
  assert.equal(consentBody(syn, pub, session), null);
});
test('pending consent verification obeys Retry-After, resends the *same* command and body, never reopens session and stops at 5 checks or expiry', () => {
  const now = Date.parse('2026-01-01T00:00:00Z'),
    session = '59ffd772-3c39-4fd6-befb-c7d4e1462d87',
    body = { attempt_id: 'attempt', state: 'nonce', link_session_id: session },
    sameKey = 'one-request-only',
    v = consentVerification(body, sameKey, now + 600_000);
  const first = v.take(now);
  assert.deepEqual(first, { key: sameKey, body: { ...body } });
  body.link_session_id = 'changed';
  assert.equal(first.body.link_session_id, session);
  assert.ok(Object.isFrozen(first.body));
  v.defer(retryTime('7', now));
  assert.equal(v.take(now + 6999), null);
  assert.equal(v.take(now + 7000), first);
  v.defer(retryTime('Thu, 01 Jan 2026 00:00:17 GMT', now));
  assert.equal(v.take(now + 16999), null);
  assert.equal(v.take(now + 17000), first);
  assert.equal(v.take(now + 17001), first);
  assert.equal(v.take(now + 17002), first);
  assert.equal(v.take(now + 17003), null);
  assert.equal(v.tries, 5);
  assert.equal(
    consentVerification(body, sameKey, now + 100).take(now + 100),
    null,
  );
  assert.equal(retryTime(null, now), now + 5000);
  assert.equal(retryTime('invalid', now), now + 5000);
});

test('source UTC offset and normalized instant are separate: preserve exact offset, unknown local offset and date-only evidence', () => {
  const instant = '2026-02-01T18:15:00+00:00',
    date = '2026-02-02';
  for (const offset of ['+05:45', 'Z', '+00:00', '-04:30']) {
    assert.equal(sourceOffset('timestamp', offset), offset);
    assert.equal(
      sourceEffective(
        instant,
        { date, precision: 'timestamp', source_utc_offset: offset },
        'provider',
      ),
      instant + ' · source UTC offset: ' + offset,
    );
  }
  assert.equal(
    sourceOffset('timestamp', '-00:00'),
    '-00:00 (local offset unknown)',
  );
  for (const [precision, offset] of [
    ['date_only', '+05:45'],
    ['unknown', null],
    ['timestamp', null],
    ['timestamp', 'UTC+6'],
    ['timestamp', '+25:00'],
  ])
    assert.equal(sourceOffset(precision, offset), 'Not provided');
  assert.equal(
    sourceEffective(
      instant,
      { date, precision: 'date_only', source_utc_offset: null },
      'provider',
    ),
    date + ' · date only; intraday order unknown',
  );
  assert.equal(
    sourceEffective(
      instant,
      { date, precision: 'timestamp', source_utc_offset: '+05:45' },
      'provider_reversal',
    ),
    instant + ' · correction posting time',
  );
});
