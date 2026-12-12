import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import ts from 'typescript';
const source = readFileSync(new URL('../src/lib/transaction-money.ts', import.meta.url), 'utf8');
const js = ts.transpileModule(source, {
  compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.ESNext },
}).outputText;
const { minor, decimal, allocationPreview } = await import(
  'data:text/javascript;base64,' + Buffer.from(js).toString('base64')
);
test('large signed JPY, USD and KWD round-trip exactly', () => {
  for (const [s, u] of [
    ['-9999999999999999.999', 3],
    ['9999999999999999', 0],
    ['0.01', 2],
  ])
    assert.equal(decimal(minor(s, u), u), s);
});
test('minor-unit precision and exponent rejection', () => {
  for (const [s, u] of [
    ['1.0', 0],
    ['1.001', 2],
    ['1e3', 2],
  ])
    assert.throws(() => minor(s, u));
});
test('signed split preview sums exactly', () => {
  assert.deepEqual(allocationPreview('-55', ['-50', '-5'], 2), {
    remaining: '0.00',
    allocated: '-55.00',
    complete: true,
  });
  assert.equal(allocationPreview('1', ['0.99'], 2).remaining, '0.01');
});
test('mixed signs and zero are not valid components', () => {
  for (const p of [
    ['-2', '1'],
    ['-1', '0'],
  ])
    assert.throws(() => allocationPreview('-1', p, 2));
});
