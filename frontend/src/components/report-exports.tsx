'use client';
import {useCallback,useEffect,useRef,useState} from 'react';
import {useRouter} from 'next/navigation';
import Link from 'next/link';
import {api,ApiFailure} from '@/lib/api';
import {jobDownloadPath,reportHref,reportsApi,reviewedQueryPath,uuidPattern} from '@/lib/report-query';
import {exportPayload,retryEligible,type Review} from '@/lib/report-review';
import {reportTitles} from '@/lib/report-display';
import type {ExportHistory,ExportJob,FrozenReport,ReportKind} from '@/lib/report-wire';
import {usePrivateGet,failureText,isDenied,isStale} from './report-resource';
import {AppShell} from './app-shell';
import {Modal} from './finance-shared';
import {Pill} from './report-sections';
import './reporting.css';

export function ExportReview({orgId,review,format,onClose,onStale,onDenied}:{orgId:string;review:Review;format:'csv'|'pdf';onClose:()=>void;onStale:()=>void;onDenied:()=>void}){
 const [consent,ack]=useState(false),[busy,pending]=useState(false),[error,fail]=useState<Error|null>(null);
 const key=useRef<string|null>(null),active=useRef<AbortController|null>(null);
 const router=useRouter(),doc=review.mode==='current'?review.doc:review.snapshot.projection;
 const incomplete=doc.status!=='complete';
 useEffect(()=>()=>{active.current?.abort()},[]);
 async function submit(){
  if(active.current||(incomplete&&!consent))return;
  const controller=new AbortController();active.current=controller;
  key.current??=crypto.randomUUID();pending(true);fail(null);
  try{
   const job=await api<ExportJob>(reportsApi(orgId)+'/exports',{method:'POST',signal:controller.signal,headers:{'Idempotency-Key':key.current},body:JSON.stringify(exportPayload(review,format,consent))});
   if(controller.signal.aborted)return;
   if(!uuidPattern.test(job.id)||job.type!==doc.report_type||job.format!==format||job.fingerprint!==doc.fingerprint||job.expected_data_revision!==doc.scope.data_revision)throw Error('The job identity does not match this review. Check your export history before retrying.');
   // A queue receipt is not an artifact. The detail route reads the actual persisted state.
   router.push('/o/'+orgId+'/reports/exports/'+job.id);
  }catch(e){if(!controller.signal.aborted){if(isDenied(e)){onDenied();return;}fail(e instanceof Error?e:new Error('Export request failed.'));}}
  finally{if(!controller.signal.aborted){active.current=null;pending(false);}}
 }
 return <Modal title="Review export" onClose={onClose}><div className="r-export-review">
  <p><b>{reportTitles[doc.report_type]} · {format.toUpperCase()}</b></p><p>{doc.scope.organization_name} · {doc.report_type==='obligations'?'As of '+doc.scope.as_of:doc.scope.from+' inclusive to '+doc.scope.to_exclusive+' exclusive'} · {doc.scope.timezone}</p>
  <p>{doc.report_type==='obligations'?'Organization-wide commitments':doc.scope.account_ids.length+' selected accounts'} · revision {doc.scope.data_revision} · <Pill value={doc.status}/></p>
  <p className="r-small">Fingerprint <span className="r-code">{doc.fingerprint}</span></p>
  {review.mode==='snapshot'&&<p className="r-hint">Exporting the snapshot captured at {review.snapshot.captured_at}, not the current workspace.</p>}
  <p>{format==='csv'?'CSV includes the reviewed report and its source evidence.':'PDF is a paginated business summary of this report.'} The job is private and must finish before download.</p>
  {incomplete&&<><p className="alert">This view contains known subtotals or unresolved evidence: {doc.issues.join(', ')||doc.status}.</p>
   <label className="r-check"><input type="checkbox" checked={consent} onChange={e=>ack(e.target.checked)} disabled={busy}/>I understand this export contains an incomplete report and known subtotals.</label></>}
  {error&&<div role="alert" className="alert">{failureText(error)}{!isStale(error)&&!(error instanceof ApiFailure&&error.status<500)&&<p>The outcome is unconfirmed. Check recent exports; an explicit retry here reuses the same request identity.</p>}</div>}
  {isStale(error)?<button className="btn btn-secondary" onClick={onStale}>Refresh report</button>:
   <button className="btn btn-primary" disabled={busy||(incomplete&&!consent)} onClick={submit}>{busy?'Requesting export…':'Queue export'}</button>}
 </div></Modal>;
}
export function RecentExports({orgId,onDenied}:{orgId:string;onDenied:()=>void}){
 const [open,toggle]=useState(false),[cursor,setCursor]=useState<string|null>(null);
 const url=reportsApi(orgId)+'/exports'+(cursor?'?cursor='+encodeURIComponent(cursor):'');
 const {data,error,refresh}=usePrivateGet<ExportHistory>(open?url:null);
 const denied=isDenied(error);
 useEffect(()=>{if(denied)onDenied()},[denied,onDenied]);
 return <details className="r-panel r-expand" open={open} onToggle={e=>toggle(e.currentTarget.open)}>
  <summary>Recent exports</summary>{open&&<>{error?<p role="alert">{failureText(error)} <button className="r-text-action" onClick={refresh}>Retry</button></p>:
   data?<>{data.items.length?<ul className="r-list">{data.items.map(row=><li key={row.id}><Link className="r-link" href={'/o/'+orgId+'/reports/exports/'+row.id}>{reportTitles[row.type]} · {row.format.toUpperCase()}</Link>{' '}<Pill value={row.status}/> · {row.created_at}</li>)}</ul>:<p>No export requests on this page.</p>}
    <div className="r-actions">{cursor&&<button className="r-text-action" onClick={()=>setCursor(null)}>First export page</button>}{data.next_cursor&&<button className="r-text-action" onClick={()=>setCursor(data.next_cursor)}>Next exports</button>}<button className="r-text-action" onClick={refresh}>Refresh history</button></div></>:<p role="status">Loading your exports…</p>}</>}
 </details>;
}
function StatusCopy({job}:{job:ExportJob}){
 switch(job.status){
 case 'queued':return <p role="status">Queued. The worker has not started rendering this file.</p>;
 case 'processing':return <p role="status">Processing the captured report. Attempt {job.attempt}. This page checks the actual job status.</p>;
 case 'ready':return <p role="status">Ready. Download is checked against your current workspace access.</p>;
 case 'expired':return <p role="status">Expired. This file is no longer available. Review the current report to request a new export.</p>;
 case 'failed':return <p role="alert">The export failed. No download is available. {job.error_code?'Reason: '+job.error_code+'.':''}</p>;
 }
}
const nextPoll=(job:ExportJob|null)=>{
 if(!job)return 0;
 if(job.status==='queued'||job.status==='processing')return 2500;
 if(job.status==='ready')return Math.min(30000,Math.max(3000,Date.parse(job.expires_at)-Date.now()+500));
 return 0;
};
export function ExportJobView({orgId,id}:{orgId:string;id:string}){
 const path=uuidPattern.test(id)?reportsApi(orgId)+'/exports/'+id:null;
 const {data:job,error,refresh}=usePrivateGet<ExportJob>(path,nextPoll);
 const [accessLost,deny]=useState(false),[downloadError,fail]=useState(''),[isDownloading,startDownload]=useState(false);
 const [retrySnap,setRetry]=useState<FrozenReport|null>(null),[loadingSnap,loadSnap]=useState(false);
 const dl=useRef<AbortController|null>(null),snapshotRequest=useRef<AbortController|null>(null),objectUrl=useRef<string|null>(null);
 const onDenied=useCallback(()=>{dl.current?.abort();snapshotRequest.current?.abort();if(objectUrl.current){URL.revokeObjectURL(objectUrl.current);objectUrl.current=null}deny(true);setRetry(null)},[]);
 useEffect(()=>()=>{dl.current?.abort();snapshotRequest.current?.abort();if(objectUrl.current)URL.revokeObjectURL(objectUrl.current)},[]);
 const downloadPath=job&&jobDownloadPath(orgId,job);
 async function download(){
  if(!downloadPath||!job||dl.current)return;
  const c=new AbortController();dl.current=c;startDownload(true);fail('');
  try{
   const response=await fetch(downloadPath,{credentials:'same-origin',cache:'no-store',redirect:'error',signal:c.signal});
   if([401,403,404].includes(response.status)){onDenied();return;}
   if(!response.ok){
    if(response.status===410||response.status===409||response.status===412)refresh();
    throw Error('Download unavailable. Check the current export status.');
   }
   const mime=response.headers.get('Content-Type')?.split(';')[0].trim();
   if(mime!==(job.format==='csv'?'text/csv':'application/pdf')||!Number.isSafeInteger(job.size_bytes)||job.size_bytes===null||job.size_bytes<=0||!job.sha256||!/^[a-f0-9]{64}$/i.test(job.sha256))throw Error('Invalid artifact metadata; nothing downloaded.');
   const blob=await response.blob();
   if(blob.size!==job.size_bytes)throw Error('The file size does not match the verified artifact.');
   const digest=Array.from(new Uint8Array(await crypto.subtle.digest('SHA-256',await blob.arrayBuffer())),b=>b.toString(16).padStart(2,'0')).join('');
   if(digest!==job.sha256.toLowerCase())throw Error('The file checksum does not match the reviewed artifact.');
   if(c.signal.aborted)return;
   if(objectUrl.current)URL.revokeObjectURL(objectUrl.current);
   const url=URL.createObjectURL(blob);objectUrl.current=url;
   const link=document.createElement('a');link.href=url;link.download='Finora-'+job.type+'-'+job.id+'.'+job.format;
   document.body.appendChild(link);link.click();link.remove();
   window.setTimeout(()=>{URL.revokeObjectURL(url);if(objectUrl.current===url)objectUrl.current=null;},1200);
  }catch(e){if(!c.signal.aborted)fail(e instanceof Error?e.message:'Download failed.');}
  finally{if(!c.signal.aborted){dl.current=null;startDownload(false);}}
 }
 async function loadRetrySnapshot(){
  if(!job||!retryEligible(job)||snapshotRequest.current)return;
  const c=new AbortController();snapshotRequest.current=c;loadSnap(true);fail('');
  try{
   const snap=await api<FrozenReport>(reportsApi(orgId)+'/snapshots/'+job.snapshot_id,{signal:c.signal});
   if(!c.signal.aborted){
    if(snap.id!==job.snapshot_id||snap.data_revision!==job.expected_data_revision||snap.fingerprint!==job.fingerprint||snap.type!==job.type)throw Error('The captured report does not match this job.');
    setRetry(snap);
   }
  }catch(e){if(!c.signal.aborted){if(isDenied(e)){onDenied();return;}fail(e instanceof Error?e.message:'Snapshot unavailable.');}}
  finally{if(!c.signal.aborted){snapshotRequest.current=null;loadSnap(false);}}
 }
 const forbidden=accessLost||isDenied(error);
 return <AppShell orgId={orgId}><main className="page r-page"><div className="r-eyebrow">Workspace / Reports</div><h1>Report export</h1>
  {forbidden?<p className="alert" role="alert">Permission denied or export unavailable. No file or report details are available to this account.</p>:
  (!path||!!job&&job.id!==id)?<p role="alert">Invalid export reference.</p>:
  error?<p className="alert" role="alert">{failureText(error)} <button className="r-text-action" onClick={refresh}>Retry status</button></p>:
  !job?<p role="status">Loading private export…</p>:
  <div className="r-panels"><section className="r-panel">
   <div className="r-panel-head"><div><div className="r-eyebrow">Private export</div><h2>{reportTitles[job.type]} · {job.format.toUpperCase()}</h2></div><Pill value={job.status}/></div>
   <StatusCopy job={job}/>
   <p><b>Report state at capture:</b> {job.complete?'Complete':'Incomplete · known subtotals'}. {job.status==='ready'?'Available until '+job.expires_at+'.':''}</p>
   {downloadError&&<p role="alert" className="alert">{downloadError}</p>}
   <div className="r-actions">{downloadPath&&<button className="btn btn-primary" onClick={download} disabled={isDownloading}>{isDownloading?'Checking download…':'Download '+job.format.toUpperCase()}</button>}
    {retryEligible(job)&&<button className="btn btn-secondary" onClick={loadRetrySnapshot} disabled={loadingSnap}>Review and retry</button>}
    <button className="btn btn-secondary" onClick={refresh}>Refresh status</button>
   </div>
   <details className="r-expand"><summary>Export scope and technical details</summary>
   <dl className="r-pairs"><dt>Created</dt><dd>{job.created_at}</dd>
    <dt>Access expires</dt><dd>{job.expires_at}</dd><dt>Filter scope</dt><dd>{Object.entries(job.query).length?Object.entries(job.query).map(([k,v])=>k+': '+([] as string[]).concat(v).join(', ')).join(' · '):'Workspace default at capture'}</dd>
    <dt>Source revision</dt><dd>{job.expected_data_revision}</dd><dt>Snapshot</dt><dd className="r-code">{job.snapshot_id}</dd><dt>Fingerprint</dt><dd className="r-code">{job.fingerprint}</dd>
    {job.status==='ready'&&<><dt>Ready since</dt><dd>{job.ready_at}</dd><dt>File size</dt><dd>{job.size_bytes} bytes</dd></>}
   </dl>
   </details>
  </section>
  <nav className="r-link-row" aria-label="Return to report"><Link className="r-link" href={reviewedQueryPath(orgId,job.type,job.query)}>Open current report</Link>
   {job.status!=='expired'&&<Link className="r-link" href={reportHref(orgId,job.type as ReportKind)+'?snapshot='+job.snapshot_id}>View captured report</Link>}</nav>
  {retrySnap&&<ExportReview orgId={orgId} review={{mode:'snapshot',snapshot:retrySnap}} format={job.format} onClose={()=>setRetry(null)} onStale={()=>{setRetry(null);refresh()}} onDenied={onDenied}/>}
  </div>}</main></AppShell>;
}
