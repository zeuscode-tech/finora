import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import ts from 'typescript';
const src = readFileSync(new URL('../src/lib/fx.ts', import.meta.url), 'utf8');
const js = ts.transpileModule(src, {
  compilerOptions: {
    target: ts.ScriptTarget.ES2022,
    module: ts.ModuleKind.ESNext,
  },
}).outputText;
const { previewFx: p } = await import(
  'data:text/javascript;base64,' + Buffer.from(js).toString('base64')
);
test('half-even is symmetric at JPY, USD, KWD precision', () => {
  for (const [a, r, u, v] of [
    ['-.05', '1.1', 2, '-0.06'],
    ['1', '150.5', 0, '150'],
    ['1', '151.5', 0, '152'],
    ['1', '0.3055', 3, '0.306'],
  ])
    assert.equal(p(a.replace('-.', '-0.'), r, u, null).amount, v);
});
test('manual correction delta is exact and never treats missing as zero', () => {
  assert.deepEqual(p('100', '1.12', 2, '110.00'), {
    amount: '112.00',
    difference: '2.00',
  });
  assert.equal(p('100', '1.10', 2, null).difference, null);
});
test('14 places and safe large amounts without Number arithmetic', () => {
  assert.equal(
    p('9999999999999999', '1.00000000000000', 0, null).amount,
    '9999999999999999',
  );
  for (const r of [
    '0',
    '-1',
    'NaN',
    'Infinity',
    '1e3',
    '1,2',
    ' 1',
    '1.000000000000001',
  ])
    assert.throws(() => p('1', r, 2, null));
  assert.throws(() => p('9999999999999999', '2', 0, null));
});
