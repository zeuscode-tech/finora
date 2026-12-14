import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import ts from 'typescript';

const src = readFileSync(
  new URL('../src/lib/reconciliation.ts', import.meta.url),
  'utf8',
);
const js = ts.transpileModule(src, {
  compilerOptions: {
    target: ts.ScriptTarget.ES2022,
    module: ts.ModuleKind.ESNext,
  },
}).outputText;
const {
  direction,
  nativeAmount,
  dayInZone,
  periodIssue,
  canWrite,
  canReview,
  isConfirmed,
  scopeParams,
  newCheckUrl,
} = await import(
  'data:text/javascript;base64,' + Buffer.from(js).toString('base64')
);
test('reconciliation renders native decimals wider than a posting, with exact signs and frozen JPY/KWD units', () => {
  assert.equal(
    nativeAmount('10000000000000000988776655443210.01000000', 'USD', 2, true),
    '+USD 10,000,000,000,000,000,988,776,655,443,210.01',
  );
  assert.equal(nativeAmount('-0.001', 'KWD', 3, true), '−KWD 0.001');
  assert.equal(nativeAmount('1.00000000', 'JPY', 0), 'JPY 1');
  assert.equal(direction('-0.001'), 'below');
  assert.equal(direction('0.001'), 'above');
  for (const bad of ['0.001', '+1', '1e3', '1,250', ''])
    assert.throws(() => nativeAmount(bad, 'USD', 2));
});
test('unknown observation, real zero and one minor unit are different', () => {
  assert.equal(nativeAmount(null, 'USD', 2), '—');
  assert.equal(nativeAmount('0', 'USD', 2, true), 'USD 0.00');
  assert.equal(direction(null), 'unknown');
  assert.equal(direction('-0.00000000'), 'equal');
  assert.equal(nativeAmount('-0.01', 'USD', 2, true), '−USD 0.01');
});
test('native review requires an exact matched attestation; no green on stale or incomplete evidence', () => {
  const ready = {
    arithmetic: 'matched',
    coverage: 'attested',
    reviewed: false,
    stale: false,
    report_stale: false,
    variance: '0.00',
    status: 'incomplete',
  };
  const saved = { ...ready, status: 'reconciled', reviewed: true };
  assert.ok(canReview(ready));
  assert.ok(!canReview({ ...ready, report_stale: true }));
  assert.ok(!isConfirmed(ready));
  assert.ok(isConfirmed(saved));
  assert.ok(!canReview(saved));
  for (const patch of [
    { stale: true },
    { arithmetic: 'variance' },
    { arithmetic: 'unknown' },
    { coverage: 'not_assessed' },
    { coverage: 'partial' },
    { variance: null },
    { variance: '-0.01' },
    { variance: '0.01' },
  ]) {
    assert.ok(!canReview({ ...ready, ...patch }));
    assert.ok(!isConfirmed({ ...saved, ...patch }));
  }
  assert.ok(!isConfirmed({ ...saved, reviewed: false }));
  assert.ok(
    isConfirmed({
      ...saved,
      report_stale: true,
      report_reasons: ['FX_MISSING'],
    }),
  );
});
test('only active owner and editor may submit; loading, Viewer and revoked roles fail closed', () => {
  assert.ok(!canWrite(null));
  for (const role of ['owner', 'editor', 'viewer', 'other']) {
    assert.equal(
      canWrite({ state: 'active', role }),
      ['owner', 'editor'].includes(role),
    );
    assert.ok(!canWrite({ state: 'revoked', role }));
  }
});
test('reporting day follows organization midnight across UTC and DST, not browser timezone', () => {
  assert.equal(
    dayInZone('Asia/Bishkek', new Date('2024-03-31T18:00:00Z')),
    '2024-04-01',
  );
  assert.equal(
    dayInZone('America/New_York', new Date('2024-03-10T04:59:59Z')),
    '2024-03-09',
  );
  assert.equal(
    dayInZone('America/New_York', new Date('2024-03-11T04:00:00Z')),
    '2024-03-11',
  );
  for (const h of ['05', '06'])
    assert.equal(
      dayInZone('America/New_York', new Date('2024-11-03T' + h + ':30:00Z')),
      '2024-11-03',
    );
});
test('date-only interval keeps exact local endpoints through preview and fresh-check links', () => {
  const start = '2024-03-10',
    end = '2024-03-11';
  assert.equal(periodIssue(start, end, start, end), '');
  for (const pair of [
    [start, start],
    [end, start],
    ['2024-02-31', end],
    ['2024-03-09', end],
    [start, '2024-03-12'],
  ])
    assert.ok(periodIssue(...pair, start, end));
  assert.equal(
    scopeParams({
      account_id: 'A',
      period_start: start,
      period_end: end,
    }).toString(),
    'account_id=A&period_start=2024-03-10&period_end=2024-03-11',
  );
  assert.equal(
    newCheckUrl('O', 'A', start, end),
    '/o/O/reconciliation?new=1&account_id=A&from=2024-03-10&to_exclusive=2024-03-11',
  );
});
