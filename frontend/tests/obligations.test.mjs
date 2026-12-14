import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import ts from 'typescript';
async function load(name) {
  const src = readFileSync(
    new URL('../src/lib/' + name + '.ts', import.meta.url),
    'utf8',
  );
  const js = ts.transpileModule(src, {
    compilerOptions: {
      target: ts.ScriptTarget.ES2022,
      module: ts.ModuleKind.ESNext,
    },
  }).outputText;
  return import(
    'data:text/javascript;base64,' + Buffer.from(js).toString('base64')
  );
}
const { positiveMinor, withinCapacity, nativeDisplay } =
  await load('obligation-money');
const { permitted } = await load('obligations');
const { operationKey } = await load('obligation-intent');
test('commitments never pass signs, zero, exponents, excess precision or range', () => {
  for (const raw of [
    '0',
    '0.00',
    '-1.00',
    '+1',
    '1e3',
    '1,000',
    'NaN',
    'Infinity',
    '10000000000000000',
    ' 2',
    '1.000',
  ])
    assert.throws(() => positiveMinor(raw, 2));
  assert.throws(() => positiveMinor('20.0', 0));
  assert.equal(positiveMinor('9999999999999999.999', 3), 9999999999999999999n);
});
test('native and commitment caps are independent exact magnitudes at JPY/KWD precision', () => {
  assert.equal(withinCapacity('10', '10.00000000', 0), 10n);
  assert.throws(() => withinCapacity('11', '10.00000000', 0));
  assert.equal(withinCapacity('0.001', '0.00100000', 3), 1n);
  assert.throws(() => withinCapacity('0.002', '0.00100000', 3));
  assert.throws(() => withinCapacity('0.01', '0.00000000', 2));
  assert.equal(nativeDisplay('-20.30000000', 2), '-20.30');
  assert.throws(() => nativeDisplay('1.001', 2));
});
test('source directions respect backend eligibility and split components, including expense/asset', () => {
  const c = (kind, amount, eligible = true) => ({ kind, amount, eligible });
  assert.ok(permitted('receivable', c('operating_revenue', '70.00')));
  assert.ok(!permitted('receivable', c('owner_equity', '30.00')));
  assert.ok(!permitted('receivable', c('operating_revenue', '-1')));
  assert.ok(!permitted('payable', c('operating_expense', '-100', false)));
  assert.ok(permitted('payable', c('asset_purchase', '-2')));
});
test('review identity survives tab refresh; actor, org, revision, request and inputs independently bind keys', async () => {
  const data = new Map(),
    store = {
      getItem: (k) => data.get(k) ?? null,
      setItem: (k, v) => data.set(k, v),
      removeItem: (k) => data.delete(k),
    };
  const cmd = {
    url: '/organizations/demo/obligations/abc/settlements',
    method: 'POST',
    revision: 1,
    body: { amount_native: '14.00', reason: 'SYNTHETIC_MARKER' },
  };
  const original = await operationKey(store, 'a', cmd);
  assert.equal((await operationKey(store, 'a', { ...cmd })).key, original.key);
  for (const [actor, detail] of [
    ['b', cmd],
    ['a', { ...cmd, url: '/organizations/second/obligations/abc/settlements' }],
    ['a', { ...cmd, revision: 2 }],
    ['a', { ...cmd, body: { amount_native: '15.00' } }],
    ['a', { ...cmd, method: 'PATCH' }],
  ])
    assert.notEqual(
      (await operationKey(store, actor, detail)).key,
      original.key,
    );
  assert.ok(!JSON.stringify([...data]).includes('SYNTHETIC_MARKER'));
  original.clear();
  assert.notEqual((await operationKey(store, 'a', cmd)).key, original.key);
});
