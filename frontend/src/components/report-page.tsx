'use client';
import Link from 'next/link';
import {useCallback,useState} from 'react';
import {useRouter} from 'next/navigation';
import {ApiFailure} from '@/lib/api';
import {reportHref,reportsApi,uuidPattern} from '@/lib/report-query';
import {reportTitles} from '@/lib/report-display';
import type {Drill,EvidenceSelector,FrozenReport,ReportKind} from '@/lib/report-wire';
import type {Review} from '@/lib/report-review';
import {AppShell} from './app-shell';
import {ReportFilters} from './report-filters';
import {failureText,isDenied,usePrivateGet,useReportResource} from './report-resource';
import {CashSections,ObligationSections,OperatingSections,QualityPanel,ScopeBar} from './report-sections';
import {EvidenceModal} from './report-evidence';
import {ExportReview,RecentExports} from './report-exports';
import './reporting.css';
const descriptions:Record<ReportKind,string>={
 'cash-flow':'Follow cash from opening stock to closing cash. Native balances and historical base-valued flows are kept separate.',
 'operating-result':'Understand classified receipts, payments and verified refunds. This cash-basis management view is not accrual profit or a tax statement.',
 obligations:'Review outstanding commitments and due dates by direction and native currency. Linking a payment does not create another posting.',
};
type Dialog={mode:'evidence';selector:EvidenceSelector;label:string}|{mode:'export';format:'csv'|'pdf'};
function Content({orgId,kind,review,refresh,onDeny}:{orgId:string;kind:ReportKind;review:Review;refresh:()=>void;onDeny:()=>void}){
 const [dialog,open]=useState<Dialog|null>(null);
 const doc=review.mode==='current'?review.doc:review.snapshot.projection;
 const drill:Drill=(selector,label)=>open({mode:'evidence',selector,label});
 const stale=()=>{open(null);refresh()};
 const quality=<QualityPanel orgId={orgId} doc={doc}/>;
 const noAccount=doc.issues.includes('NO_ACCOUNTS');
 const noApplicable=doc.issues.includes('NO_APPLICABLE_ACCOUNT');
 const noMovements=kind!=='obligations'&&!noAccount&&!noApplicable&&doc.accounts.length>0&&doc.accounts.every(a=>a.applicable_from===null||a.count===0);
 return <div className="r-panels">
  {review.mode==='snapshot'&&<aside role="status" className={review.snapshot.current_revision_changed?'alert':'r-hint'}><b>Captured report · {review.snapshot.captured_at}</b><p>{review.snapshot.current_revision_changed?'Current financial evidence changed. The figures below remain exactly as captured.':'Showing the saved evidence, not a reconstructed past query.'}</p><Link className="r-link" href={reportHref(orgId,kind)+(Object.keys(review.snapshot.query).length?'?'+new URLSearchParams(Object.entries(review.snapshot.query).flatMap(([key,v])=>([] as string[]).concat(v).map(val=>[key,val]))).toString():'')}>Open current report</Link></aside>}
  <ScopeBar doc={doc} capturedAt={review.mode==='snapshot'?review.snapshot.captured_at:undefined}/>
  <div className="r-actions" aria-label="Reviewed report actions">
   <button className="btn btn-secondary" onClick={()=>drill({},'Complete report evidence')}>Inspect evidence</button>
   <button className="btn btn-primary" onClick={()=>open({mode:'export',format:'csv'})}>Export CSV</button>
   <button className="btn btn-secondary" onClick={()=>open({mode:'export',format:'pdf'})}>Export PDF</button>
   {review.mode==='current'&&<button className="r-text-action" onClick={refresh}>Refresh report</button>}
  </div>
  {noAccount?<section className="r-panel"><h2>No financial accounts</h2><p>Open the accounts register to set up the first native balance. This report has no cash results.</p><Link className="r-link" href={'/o/'+orgId+'/accounts'}>View financial accounts</Link></section>:
   noApplicable?<p className="r-hint">No applicable accounts were open in the selected window. Choose a later period or a different account scope.</p>:
   noMovements?<p className="r-hint">No recorded movements in this period. A zero movement is not proof of complete source coverage.</p>:null}
  {kind==='cash-flow'?<CashSections doc={doc} drill={drill} quality={quality}/>:kind==='operating-result'?<OperatingSections doc={doc} drill={drill} quality={quality}/>:<ObligationSections doc={doc} orgId={orgId} drill={drill} quality={quality}/> }
  <RecentExports orgId={orgId} onDenied={onDeny}/>
  {dialog?.mode==='evidence'&&<EvidenceModal review={review} orgId={orgId} selector={dialog.selector} label={dialog.label} onClose={()=>open(null)} onDenied={onDeny} onStale={stale}/>}
  {dialog?.mode==='export'&&<ExportReview review={review} orgId={orgId} format={dialog.format} onClose={()=>open(null)} onDenied={onDeny} onStale={stale}/>}
 </div>;
}
const frozenPoll=(snap:FrozenReport|null)=>snap?Math.min(30000,Math.max(1000,Date.parse(snap.expires_at)-Date.now()+300)):0;
export function ReportPage({orgId,kind,search}:{orgId:string;kind:ReportKind;search:string}){
 const router=useRouter(),params=new URLSearchParams(search),ids=params.getAll('snapshot'),snapshot=ids[0];
 const historical=params.has('snapshot'),validSnapshot=ids.length===1&&uuidPattern.test(snapshot||'')&&params.size===1;
 const [accessLost,deny]=useState(false);
 const onDeny=useCallback(()=>deny(true),[]);
 const member=usePrivateGet<{state:string;role:string}>('/organizations/'+encodeURIComponent(orgId)+'/my-membership',30000);
 const current=useReportResource(orgId,kind,search,!historical&&!accessLost);
 const pinned=usePrivateGet<FrozenReport>(historical&&validSnapshot&&!accessLost?reportsApi(orgId)+'/snapshots/'+snapshot:null,frozenPoll);
 const readError=historical?pinned.error:current.error;
 const denied=accessLost||isDenied(member.error)||isDenied(readError)||!!(member.data&&member.data.state!=='active');
 const wrongSnapshot=!!pinned.data&&(pinned.data.type!==kind||pinned.data.projection.scope.organization_id!==orgId);
 const wrongReport=!!current.data&&(current.data.report_type!==kind||current.data.scope.organization_id!==orgId);
 const review:Review|null=historical?pinned.data&&!wrongSnapshot?{mode:'snapshot',snapshot:pinned.data}:null:
  current.data&&!wrongReport?{mode:'current',doc:current.data}:null;
 const refresh=historical?pinned.refresh:current.refresh;
 const nav=(next:ReportKind)=>{
  const q=new URLSearchParams();
  if(!historical&&kind!=='obligations'&&next!=='obligations')params.forEach((v,k)=>{if(['from','to_exclusive','account_id','display','bucket','comparison'].includes(k))q.append(k,v)});
  return reportHref(orgId,next)+(q.size?'?'+q.toString():'');
 };
 const doc=review?(review.mode==='current'?review.doc:review.snapshot.projection):null;
 return <AppShell orgId={orgId}><main className="page r-page">
   <header><div className="r-eyebrow">Workspace / Reports</div><h1>{reportTitles[kind]}</h1><p className="r-description">{descriptions[kind]}</p></header>
   <nav className="r-report-tabs" aria-label="Financial reports">{(['cash-flow','operating-result','obligations'] as const).map(k=><Link key={k} href={nav(k)} aria-current={kind===k?'page':undefined}>{reportTitles[k]}</Link>)}</nav>
   {denied?<div className="alert" role="alert"><b>Permission denied or report unavailable.</b><p>No private report data is displayed. Return to your workspaces to check access.</p><Link className="r-link" href="/organizations">Workspaces</Link></div>:
    historical&&(!validSnapshot||wrongSnapshot)||wrongReport?<p className="alert" role="alert">This report reference is not valid for the requested scope.</p>:
    member.error?<div className="alert" role="alert">Workspace access could not be verified. <button className="r-text-action" onClick={member.refresh}>Retry access</button></div>:
    !member.data?<p role="status">Checking workspace access…</p>:
    <>
     {!historical&&(doc||readError)&&<ReportFilters orgId={orgId} kind={kind} doc={doc} currentQuery={search} onApply={q=>router.push(reportHref(orgId,kind)+(q.size?'?'+q.toString():''))}/>}
     {readError?<section className="r-panel" role="alert"><h2>{readError instanceof ApiFailure&&readError.status===410?'Snapshot expired':'Report unavailable'}</h2>
      <p>{failureText(readError)}</p>{!historical?<p>Check the date range and select at most 50 accounts. All dates use the workspace timezone.</p>:<Link className="r-link" href={reportHref(orgId,kind)}>Open current report</Link>}
      <button className="btn btn-secondary" onClick={refresh}>Retry report</button></section>:
      review&&doc?<Content key={doc.fingerprint+(historical?':saved':':current')} orgId={orgId} review={review} kind={kind} refresh={refresh} onDeny={onDeny}/>:
       <section className="r-panel r-loading" role="status" aria-busy="true"><h2>Loading report…</h2><p>Reading current scope and evidence.</p></section>}
    </>}
 </main></AppShell>;
}
