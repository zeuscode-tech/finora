'use client';
import {useEffect,useRef,useState} from 'react';
import Link from 'next/link';
import {api} from '@/lib/api';
import {evidenceSearch,reportHref,reportsApi} from '@/lib/report-query';
import {allocationMatch} from '@/lib/report-allocation';
import {human,reportMoney} from '@/lib/report-display';
import {capturePayload,type Review} from '@/lib/report-review';
import type {EvidencePage,EvidenceRow,EvidenceSelector,FrozenReport,Projection,ReportKind} from '@/lib/report-wire';
import {sourceEffective} from '@/lib/banking';
import {ProviderSourceLink} from './banking/source-link';
import {Modal} from './finance-shared';
import {failureText,isDenied,isStale,usePrivateGet} from './report-resource';
function Pairs({items}:{items:[string,string|number|null|undefined][]}){
 return <dl className="r-pairs">{items.map(([label,v])=>v===undefined?null:<div key={label} style={{display:'contents'}}><dt>{label}</dt><dd>{v===null?'Not available':String(v)}</dd></div>)}</dl>
}
function SourceRow({row,doc,orgId,selector}:{row:EvidenceRow;doc:Projection;orgId:string;selector:EvidenceSelector}){
 const code=row.currency||row.native_currency;
 const units=(code?doc.native[code]?.minor_units:undefined)??doc.accounts.find(a=>a.account_id===row.account_id)?.minor_units;
 const native=(value:string|null|undefined)=>value==null?'—':units===undefined?((code?code+' ':'')+value):reportMoney(value,code||'',units);
 const checkId=row.check_id||row.check?.id;
 const rid=row.id||row.transaction_id||row.obligation_id||row.opening_id||checkId;
 const opening=row.type==='opening_stock',stock=opening||row.type.startsWith('obligation'),baseCurrency=doc.scope.base_currency;
 const obId=row.obligation_id||(row.type==='obligation'?row.id:undefined);
 return <li><div className="r-panel-head"><div><b>{human(row.type)}</b> · {human(row.period||'current')}
    {row.status?' · '+human(row.status):''}</div><span className="r-money">{row.native_amount!==undefined?native(row.native_amount):row.outstanding_amount!==undefined?native(row.outstanding_amount):opening?native(row.amount):null}</span></div>
  {(row.effective_at||row.business_date||row.counterparty)&&<p>{row.counterparty||''} {(row.provider_lineage||row.source_type?.startsWith('provider'))?sourceEffective(row.effective_at??row.business_date,row.provider_lineage,row.source_type):row.effective_at||row.business_date}</p>}
  {stock&&<small className="muted">{opening?'Opening stock, not a period inflow.':'Informational commitment or lifecycle evidence; not another cash movement.'}</small>}
  {row.type==='settlement'&&<small className="muted">Existing posting linked to a commitment; no extra cash.</small>}
  <div className="r-link-row"><ProviderSourceLink org={orgId} lineage={row.provider_lineage}/>{row.transaction_id&&<Link className="r-link" href={'/o/'+orgId+'/transactions/'+row.transaction_id}>Open current posting</Link>}
   {obId&&<Link className="r-link" href={'/o/'+orgId+'/obligations/'+obId}>Open commitment</Link>}
   {row.import?.batch_id&&<Link className="r-link" href={'/o/'+orgId+'/imports/'+row.import.batch_id}>Source import</Link>}
   {checkId&&<Link className="r-link" href={'/o/'+orgId+'/reconciliation/'+checkId}>Saved reconciliation</Link>}
  </div>
  <details className="r-expand"><summary>Captured source and allocations</summary>
   <Pairs items={[['Manifest position',row.position],['Evidence ID',rid],['Source event ID',row.event_id],['Source ID',row.source_id],['Source kind',row.source_type],['Account ID',row.account_id],
    ['Classification revision',row.classification_revision],['Posting ID',row.transaction_id],['Reverses posting',row.reverses_id],
    ['Captured native amount',row.native_amount!==undefined?native(row.native_amount):undefined],
    ['Captured base flow',row.base_amount!==undefined?reportMoney(row.base_amount,baseCurrency,doc.scope.base_minor_units):undefined],
    ['Valuation ID',row.valuation?.id||row.valuation_id],['Valuation revision',row.valuation?.revision??row.valuation_revision],['Frozen FX source',row.valuation?.kind],['Frozen FX rate',row.valuation?.rate],
    ['Valuation date',row.valuation?.business_date],['Valuation policy',row.valuation?.policy],['Missing reason',row.valuation?.reason],
    ['Transfer evidence',row.transfer?.id],['Both transfer legs in this scope',row.transfer?(row.transfer.both_legs_in_scope?'Yes':'No; one leg is external to scope'):undefined],
    ['Refund kind',row.refund?.kind],['Original refunded posting',row.refund?.original_id],['Import record',row.import?.record_id],
    ['Commitment ID',obId],['Direction',row.direction],['Due date',row.due_on],['Face',row.total_amount],['Settled',row.settled_amount],['Outstanding',row.outstanding_amount],
    ['Allocation to commitment',row.obligation_amount==null?row.obligation_amount:(row.obligation_currency||'')+' '+row.obligation_amount],
    ['Actual execution rate (commitment units per native unit)',row.actual_rate??row.obligation_per_native],['Execution kind',row.execution_kind],['Execution on',row.execution_on],
    ['Check ID',checkId],['Native review',row.check?.status],['Observed native closing',row.check?native(row.check.observed_closing):undefined],['Signed variance at capture',row.check?native(row.check.variance):undefined],['Coverage window',row.coverage_detail?row.coverage_detail.period_start+' to '+row.coverage_detail.period_end:undefined],
    ['Allocation ID',row.component_id],['Settlement ID',row.settlement_id],['Release ID',row.release_id],['Event kind',row.kind],['Captured revision',row.revision]]}/>
   {row.components?.length?<ol className="r-list">{row.components.map(c=><li key={c.id}>{allocationMatch(c,selector)!=='posting'&&<small className="r-match">{allocationMatch(c,selector)==='match'?'Matches selected allocation':'Other allocation on the same original posting'}</small>}<b>{human(c.kind)}</b> · {human(c.nature)}
    <br/>{native(c.native_amount)} · historical base {reportMoney(c.base_amount,baseCurrency,doc.scope.base_minor_units)}
    <small> · component #{c.component_no} · {c.id}{c.category_id?' · category '+(c.category_name||c.category_id)+' ('+c.category_id+', revision '+(c.category_revision??'not captured')+')':''}{c.loan_id?' · loan '+c.loan_id:''}</small></li>)}</ol>:null}
   {row.issues?.length?<p className="r-hint">{row.issues.join(' · ')}</p>:null}
  </details></li>
}
function Pages({orgId,snap,selector,onDenied}:{orgId:string;snap:FrozenReport;selector:EvidenceSelector;onDenied:()=>void}){
 const [cursors,pages]=useState<(string|null)[]>([null]),[page,setPage]=useState(0);
 const {data,error,loading,refresh}=usePrivateGet<EvidencePage>(reportsApi(orgId)+'/snapshots/'+snap.id+'/evidence?'+evidenceSearch(selector,cursors[page]).toString());
 const denied=isDenied(error);
 useEffect(()=>{if(denied)onDenied();},[denied,onDenied]);
 if(loading)return <p role="status">Loading captured evidence…</p>;
 if(error)return <p role="alert">{failureText(error)} <button type="button" className="r-text-action" onClick={refresh}>Retry evidence</button></p>;
 if(!data)return null;
 if(data.fingerprint!==snap.fingerprint||data.data_revision!==snap.data_revision)return <p role="alert">Evidence does not match this reviewed snapshot. Return to the report and refresh.</p>;
 const next=data.next_cursor;
 return <><p role="status">Page {page+1} · {data.items.length} shown · {data.total} matching of {data.evidence_count} evidence positions.</p>
  {!data.total?<p>No evidence matches this selection.</p>:<ul className="r-evidence">{data.items.map((row,i)=><SourceRow key={i} row={row} orgId={orgId} selector={selector} doc={snap.projection}/>)}</ul>}
  <div className="r-actions">{page>0&&<button type="button" className="btn btn-secondary" onClick={()=>setPage(i=>i-1)}>Previous evidence page</button>}
  {next&&<button type="button" className="btn btn-secondary" onClick={()=>{pages(c=>[...c.slice(0,page+1),next]);setPage(i=>i+1)}}>Next evidence page</button>}</div></>;
}
export function EvidenceModal({review,orgId,selector,label,onClose,onDenied,onStale}:{review:Review;orgId:string;selector:EvidenceSelector;label:string;onClose:()=>void;onDenied:()=>void;onStale:()=>void}){
 const [snap,setSnap]=useState<FrozenReport|null>(review.mode==='snapshot'?review.snapshot:null);
 const [busy,setBusy]=useState(false),[err,setErr]=useState<Error|null>(null);
 const inFlight=useRef<AbortController|null>(null);
 useEffect(()=>()=>{inFlight.current?.abort()},[]);
 async function capture(){
  if(review.mode!=='current'||inFlight.current)return;
  const ctrl=new AbortController();inFlight.current=ctrl;setBusy(true);setErr(null);
  try{
   const value=await api<FrozenReport>(reportsApi(orgId)+'/snapshots',{method:'POST',signal:ctrl.signal,body:JSON.stringify(capturePayload(review.doc))});
   if(ctrl.signal.aborted)return;
   if(value.fingerprint!==review.doc.fingerprint||value.data_revision!==review.doc.scope.data_revision)throw Error('The returned capture did not match the reviewed report.');
   setSnap(value);
  }catch(e){if(!ctrl.signal.aborted){if(isDenied(e)){onDenied();return;}setErr(e instanceof Error?e:new Error('Capture failed.'));}}
  finally{if(!ctrl.signal.aborted){inFlight.current=null;setBusy(false)}}
 }
 const projection=review.mode==='current'?review.doc:review.snapshot.projection;
 return <Modal title="Source evidence" onClose={onClose}><div className="r-evidence-modal">
  <div className="r-evidence-head"><p><b>{label}</b> · {projection.evidence_count} positions in the full report.</p><button type="button" className="btn btn-secondary" onClick={onClose}>Close evidence</button></div>
  {snap?<><p className="r-small">Snapshot captured at {snap.captured_at} · data revision {snap.data_revision}.</p>
    {snap.current_revision_changed&&<p className="alert">Current evidence has changed. These are the immutable source facts at capture.</p>}
    {snap.type!=='dashboard'&&<Link className="r-link" href={reportHref(orgId,snap.type as ReportKind)+'?snapshot='+snap.id}>Open this captured report</Link>}
    <Pages key={snap.id+JSON.stringify(selector)} orgId={orgId} snap={snap} selector={selector} onDenied={onDenied}/></>:
    <><p>Capture this reviewed view to inspect its full paginated evidence. No ledger records or cash amounts are changed.</p>
      {err&&<p role="alert" className="alert">{failureText(err)}</p>}
      {isStale(err)?<button className="btn btn-secondary" onClick={onStale}>Refresh report</button>:
       <button className="btn btn-primary" disabled={busy} onClick={capture}>{busy?'Capturing…':'Capture and inspect'}</button>}</>}
 </div></Modal>
}
