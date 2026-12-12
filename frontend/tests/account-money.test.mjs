import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import ts from 'typescript';
const checked = async (name) => {
  const src = readFileSync(new URL('../src/lib/' + name + '.ts', import.meta.url), 'utf8');
  const es = ts.transpileModule(src, {
    compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.ESNext },
  }).outputText;
  return import('data:text/javascript;base64,' + Buffer.from(es).toString('base64'));
};
const { amountError } = await checked('money-input'),
  { formatCurrencyDecimal } = await checked('format');
test('display preserves integer and fraction above JS safe-integer range', () => {
  assert.equal(
    formatCurrencyDecimal('9999999999999999.123', 'KWD'),
    'KWD 9,999,999,999,999,999.123',
  );
  assert.equal(formatCurrencyDecimal('-0.01', 'USD'), '−USD 0.01');
});
test('currency precision is checked without rounding entered text', () => {
  for (const [v, u] of [
    ['1.0', 0],
    ['1.230', 2],
    ['3.1428', 3],
    ['1e2', 2],
    ['1,000', 2],
    ['99999999999999999', 2],
  ])
    assert.ok(amountError(v, u, true));
  for (const [v, u] of [
    ['0', 0],
    ['001.23', 2],
    ['-3.142', 3],
    ['9999999999999999.99', 2],
  ])
    assert.equal(amountError(v, u, true), '');
});
test('cash restriction and negative zero', () => {
  assert.ok(amountError('-5', 2, false));
  assert.equal(amountError('-0.00', 2, false), '');
  assert.equal(amountError('-00.00', 2, false), '');
});
