import test from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import ts from 'typescript';

function moduleURL(name,deps={}) {
 const source=readFileSync(new URL('../src/lib/'+name+'.ts',import.meta.url),'utf8');
 let js=ts.transpileModule(source,{compilerOptions:{target:ts.ScriptTarget.ES2022,module:ts.ModuleKind.ESNext}}).outputText;
 for(const [name,url] of Object.entries(deps))js=js.replaceAll("'./"+name+"'",JSON.stringify(url));
 return 'data:text/javascript;base64,'+Buffer.from(js).toString('base64');
}
const {accountAvailability,reportMoney,marginText,issueInfo}=await import(moduleURL('report-display',{reconciliation:moduleURL('reconciliation')}));
const {chartUnits}=await import(moduleURL('report-chart'));
const {queryToSearch,evidenceSearch,jobDownloadPath,reviewedQueryPath,reportRangeIssue}=await import(moduleURL('report-query'));
const {capturePayload,exportPayload,retryEligible}=await import(moduleURL('report-review'));
const fp='a'.repeat(64),org='a0000000-0000-4000-a000-000000000001',id='b0000000-0000-4000-a000-000000000002';
const query={account_id:['account-b','account-c'],display:'base_flow',from:'2024-03-10',to_exclusive:'2024-03-11'};
const doc={report_type:'cash-flow',query,report_token:'signed-review',scope:{data_revision:42},fingerprint:fp,status:'complete'};
test('report labels preserve exact wide native amounts, minor units and true unknowns',()=>{
 assert.equal(reportMoney(null,'USD',2),'—');assert.equal(reportMoney('0','USD',2),'USD 0.00');
 assert.equal(reportMoney('-0.001','KWD',3),'−KWD 0.001');
 assert.equal(reportMoney('123456789012345678901234567890','JPY',0),'JPY 123,456,789,012,345,678,901,234,567,890');
 assert.throws(()=>reportMoney('0.001','USD',2));
});
test('plot coordinates have an exact, signed, bounded minor-unit conversion separate from labels',()=>{
 assert.equal(chartUnits('-0.001',3),-1);assert.equal(chartUnits('1.10',2),110);assert.equal(chartUnits(null,2),null);
 assert.equal(chartUnits('90071992547409.91',2),Number.MAX_SAFE_INTEGER);
 for(const [v,u] of [['90071992547409.92',2],['-9007199254740992',0],['0.001',2],['1e2',2],['1',9]])assert.equal(chartUnits(v,u),'unsafe');
});
test('only the server margin for complete positive cash-basis revenue is displayed',()=>{
 const metric=(revenue,complete=true,margin_percent='37.50')=>({operating_known:{revenue,complete,margin_percent}});
 assert.equal(marginText(metric('0.01'),'complete'),'37.50%');
 for(const v of ['0','0.000','-0.01',null])assert.equal(marginText(metric(v),'complete'),'Not available');
 assert.equal(marginText(metric('1',true,null),'complete'),'Not available');
 assert.equal(marginText(metric('1',false),'complete'),'Not available');
 assert.equal(marginText(metric('1'),'incomplete'),'Not available');assert.equal(marginText(metric('1'),'unreconciled'),'Not available');
});
test('local day labels validate both endpoints and allow exactly 366 days without fixed local-duration arithmetic',()=>{
 for(const [a,b] of [['',''],['2024-03-10','2024-03-11'],['2024-11-03','2024-11-04'],['2024-01-01','2025-01-01']])assert.equal(reportRangeIssue(a,b),'');
 for(const [a,b] of [['','2024-03-11'],['2025-02-29','2025-03-01'],['2024-01-01','2025-01-02'],['2024-03-11','2024-03-11'],['2024-03-12','2024-03-11']])assert.ok(reportRangeIssue(a,b));
});
test('query echo keeps repeated IDs and the correct date-only scope on return to the report',()=>{
 const s=queryToSearch(query);assert.deepEqual(s.getAll('account_id'),['account-b','account-c']);
 const url=new URL(reviewedQueryPath(org,'cash-flow',query),'https://example.test');
 assert.deepEqual(url.searchParams.getAll('account_id'),s.getAll('account_id'));assert.equal(url.searchParams.get('from'),query.from);
 assert.equal(reviewedQueryPath(org,'obligations',{as_of:'2024-03-10'}),'/o/'+org+'/reports/obligations?as_of=2024-03-10');
});
test('every evidence page repeats the full compound selector and only a supplied next cursor',()=>{
 const selector={period:'current',bucket:'2024-03-10',currency:'USD',category_id:'uncategorized',kind:'refund_revenue'};
 const p=evidenceSearch(selector,null),n=evidenceSearch(selector,'opaque +/=');
 assert.equal(p.has('cursor'),false);assert.equal(n.get('cursor'),'opaque +/=');
 for(const [k,v] of Object.entries(selector))assert.equal(n.get(k),v);assert.equal(n.get('limit'),'25');n.delete('cursor');assert.equal(n.toString(),p.toString());
});
test('capture and current export use the exact reviewed query, signed revision and fingerprint',()=>{
 const body={type:'cash-flow',query,report_token:'signed-review',expected_data_revision:42,expected_fingerprint:fp};
 assert.deepEqual(capturePayload(doc),body);
 assert.deepEqual(exportPayload({mode:'current',doc},'csv',true),{...body,format:'csv',acknowledge_incomplete:false});
});
test('no unacknowledged incomplete export, no dashboard work-around; consent bound to current review',()=>{
 for(const status of ['incomplete','unreconciled']){
  const review={mode:'current',doc:{...doc,status}};assert.throws(()=>exportPayload(review,'pdf',false),/Acknowledge/);
  assert.equal(exportPayload(review,'pdf',true).acknowledge_incomplete,true);
 }
 assert.throws(()=>exportPayload({mode:'current',doc:{...doc,report_type:'dashboard'}},'pdf',true),/financial report/);
});
test('historical export does not issue a current query or forward a reusable current token',()=>{
 const snapshot={id,type:'cash-flow',data_revision:7,fingerprint:'b'.repeat(64),projection:{...doc,status:'incomplete'}};
 const b=exportPayload({mode:'snapshot',snapshot},'pdf',true);
 assert.deepEqual(b,{type:snapshot.type,snapshot_id:id,expected_data_revision:7,expected_fingerprint:snapshot.fingerprint,format:'pdf',acknowledge_incomplete:true});
 assert.equal('query' in b||'report_token' in b,false);
});
test('only a ready private download route for the current workspace and exact job is eligible',()=>{
 const p='/api/v1/organizations/'+org+'/reports/exports/'+id+'/download',job={id,status:'ready',download_path:p};
 assert.equal(jobDownloadPath(org,job),p);assert.equal(jobDownloadPath(org,{...job,download_path:p.slice(7)}),p);
 for(const status of ['queued','processing','failed','expired'])assert.equal(jobDownloadPath(org,{...job,status}),null);
 for(const download_path of [null,'https://example.test'+p,p+'?token=foo',p.replace(org,id),p.replace(id,org)])assert.equal(jobDownloadPath(org,{...job,download_path}),null);
});
test('only transient terminal failures permit a manually reviewed retry on a live snapshot',()=>{
 const future=new Date(Date.now()+60000).toISOString(),past=new Date(Date.now()-60000).toISOString();
 for(const code of ['storage_unavailable','worker_interrupted'])assert.equal(retryEligible({status:'failed',snapshot_id:id,expires_at:future,error_code:code}),true);
 const job={status:'failed',snapshot_id:id,expires_at:future,error_code:'storage_unavailable'};
 for(const patch of [{status:'ready'},{status:'queued'},{snapshot_id:''},{expires_at:past},{expires_at:'not-a-date'},{error_code:'integrity_error'},{error_code:'access_revoked'}])assert.equal(retryEligible({...job,...patch}),false);
});
test('known reason codes have scoped corrective routes; unknown reasons are not misclassified',()=>{
 for(const [code,route] of [['SOURCE_GAP','reconciliation'],['PROVIDER_GAP','integrations'],['PROVIDER_REVIEW_REQUIRED','integrations'],['PROVIDER_CORRECTION_PENDING','integrations'],['FX_MISSING','exchange-rates'],['TRANSFER_UNMATCHED','transfers'],['UNCLASSIFIED','transactions'],['ACCOUNT_SELECTION_REQUIRED','accounts']])assert.equal(issueInfo(code,org).href,'/o/'+org+'/'+route);
 for(const unknown of ['NEW_REASON','constructor','toString'])assert.deepEqual(issueInfo(unknown,org),{label:'Additional evidence needs review.',href:null});
});

const {allocationMatch}=await import(moduleURL('report-allocation'));
test('metric drill explicitly separates captured sibling component context, never recomputing a financial allocation',()=>{
 const inc={category_id:null,kind:'operating_revenue',nature:'operating',metric_ids:['external_inflows','surplus','revenue']};
 const fee={category_id:'fee',kind:'processor_fee',nature:'operating',metric_ids:['external_outflows','surplus','expense']};
 assert.equal(allocationMatch(inc,{currency:'USD',metric:'gross_inflows'}),'posting');
 assert.equal(allocationMatch(inc,{category_id:'uncategorized',kind:'operating_revenue',metric:'revenue'}),'match');
 assert.equal(allocationMatch(fee,{category_id:'uncategorized',kind:'operating_revenue',metric:'revenue'}),'context');
 assert.equal(allocationMatch(inc,{metric:'external_outflows'}),'context');
 assert.equal(allocationMatch(fee,{metric:'external_outflows'}),'match');
});

test('start stock contribution and actual opening instant cannot be mistaken for a pre-opening zero balance',()=>{
 assert.equal(accountAvailability({applicable_from:null}), 'Not applicable: not yet open.');
 assert.equal(accountAvailability({applicable_from:'2024-04-01T00:00:00Z',opened_during_period:false}),null);
 const note=accountAvailability({applicable_from:'2024-04-15T04:00:00Z',opened_during_period:true});
 assert.match(note,/2024-04-15T04:00:00Z/);assert.match(note,/not an observation before opening/);
});
