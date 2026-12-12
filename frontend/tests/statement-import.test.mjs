import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import ts from 'typescript';
const src = readFileSync(
  new URL('../src/lib/imports.ts', import.meta.url),
  'utf8',
);
const js = ts.transpileModule(src, {
  compilerOptions: {
    target: ts.ScriptTarget.ES2022,
    module: ts.ModuleKind.ESNext,
  },
}).outputText;
const { approval, active } = await import(
  'data:text/javascript;base64,' + Buffer.from(js).toString('base64')
);
const base = {
  status: 'previewed',
  digest: 'a'.repeat(64),
  job: { phase: 'done' },
  counts: { possible: 0, blocked: 1, ready: 7, net: '9999999999999999.99' },
};
test('confirmation requires explicit blocked-row acknowledgement and passes server identity unchanged', () => {
  assert.equal(approval(base, false), null);
  assert.deepEqual(approval(base, true), {
    digest: base.digest,
    expected_rows: 7,
    accept_errors: true,
  });
});
test('ambiguous rows, pending work and expired previews cannot be sent', () => {
  for (const value of [
    { ...base, counts: { ...base.counts, possible: 1 } },
    { ...base, job: { phase: 'running' } },
    { ...base, status: 'failed' },
    { ...base, digest: null },
  ])
    assert.equal(approval(value, true), null);
  assert.equal(active({ ...base, job: { phase: 'queued' } }), true);
});
test('a reviewed replay may have zero new postings; missing counts are not coerced to zero', () => {
  assert.equal(
    approval({ ...base, counts: { possible: 0, ready: 0 } }, false)
      .expected_rows,
    0,
  );
  assert.equal(approval({ ...base, counts: { possible: 0 } }, true), null);
});
