import {test} from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';

test('API client avoids browser storage and sends CSRF',()=>{
  const source=readFileSync(new URL('../src/lib/api.ts',import.meta.url),'utf8');
  assert.doesNotMatch(source,/localStorage|sessionStorage/);
  assert.match(source,/X-CSRFToken/);
});
