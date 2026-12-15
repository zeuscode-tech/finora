import test from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import ts from 'typescript';

const source = readFileSync(new URL('../src/lib/dashboard-present.ts', import.meta.url), 'utf8');
const code = ts.transpileModule(source, {compilerOptions: {target:ts.ScriptTarget.ES2022, module:ts.ModuleKind.ESNext}}).outputText;
const {coverageReason, dashboardReportUrl, localInstant, operatingLabel} = await import('data:text/javascript;base64,' + Buffer.from(code).toString('base64'));

test('cash and operating links preserve repeated explicit accounts and financial filters but not read credentials', () => {
  for(const kind of ['cash-flow','operating-result']) {
    const url = new URL(dashboardReportUrl('own',kind,{
      from:'2026-01-01',to_exclusive:'2026-02-01',account_id:['a','b'],
      comparison:'previous',bucket:'week',display:'base_flow',report_token:'not-linkable',
    },'2026-01-31'),'http://localhost');
    assert.equal(url.pathname,'/o/own/reports/'+kind);
    assert.deepEqual(url.searchParams.getAll('account_id'),['a','b']);
    assert.equal(url.searchParams.get('comparison'),'previous');
    assert.equal(url.searchParams.get('to_exclusive'),'2026-02-01');
    assert.ok(!url.searchParams.has('report_token'));
  }
});
test('obligation link uses organization-wide as-of date, never a cash account or stale snapshot reference',()=>{
  const url = dashboardReportUrl('own','obligations',{account_id:['a','b'],known_at:'2026-01-01T10:00:00Z',comparison:'previous'},'2026-01-30');
  assert.equal(url,'/o/own/reports/obligations?as_of=2026-01-30');
});
test('activity timestamps use the workspace zone and distinguish DST fold instants',()=>{
  assert.match(localInstant('2024-11-03T05:30:00Z','America/New_York'), /01:30 GMT-4/);
  assert.match(localInstant('2024-11-03T06:30:00Z','America/New_York'), /01:30 GMT-5/);
  assert.equal(localInstant('bad time','UTC'),'Time unavailable');
});
test('visible category breakdown retains supported refund labels and never classifies transfers or arbitrary names as operating',()=>{
  assert.equal(operatingLabel('refund_revenue'),'Customer refund');
  assert.equal(operatingLabel('refund_expense'),'Supplier refund');
  for(const name of ['unclassified','transfer','loan_principal','constructor','toString']) assert.equal(operatingLabel(name),null);
});

test('recorded source reasons point to the reviewed check or import register; unrecognized codes never imply a corrective action',()=>{
  assert.equal(coverageReason('SOURCE_GAP')[1],'check');
  assert.equal(coverageReason('DATE_ONLY_BOUNDARY')[1],'check');
  assert.equal(coverageReason('INVALID_ROWS')[1],'imports');
  for(const code of ['PROVIDER_GAP','PROVIDER_REVIEW_REQUIRED','PROVIDER_CORRECTION_PENDING'])assert.equal(coverageReason(code)[1],'check');
  for(const code of ['unknown','constructor','toString']) assert.deepEqual(coverageReason(code),['Additional recorded coverage issue.',null]);
});
