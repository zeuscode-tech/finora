import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import ts from 'typescript';
function moduleUrl(file, dependency = '') {
  const source = readFileSync(
    new URL('../src/lib/' + file + '.ts', import.meta.url),
    'utf8',
  );
  const js = ts
    .transpileModule(source, {
      compilerOptions: {
        target: ts.ScriptTarget.ES2022,
        module: ts.ModuleKind.ESNext,
      },
    })
    .outputText.replaceAll('./transaction-money', dependency);
  return 'data:text/javascript;base64,' + Buffer.from(js).toString('base64');
}
const { difference, minor } = await import(
  moduleUrl('relationships', moduleUrl('transaction-money'))
);
test('remaining refund preview with large USD, JPY and KWD uses exact integers', () => {
  for (const [eligible, remaining, previous] of [
    ['-9999999999999999.99', '9999999999999999.98', '0.01'],
    ['10', '7', '3'],
    ['-2.000', '1.999', '0.001'],
  ])
    assert.equal(difference(eligible, remaining), previous);
});
test('excess amounts are detected without coercion to Number', () => {
  assert.ok(minor('9999999999999999.99', 2) > minor('9999999999999999.98', 2));
  assert.throws(() => minor('1.001', 2));
  assert.throws(() => minor('1e5', 2));
});
