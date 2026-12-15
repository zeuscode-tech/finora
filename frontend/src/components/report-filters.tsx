'use client';
import {useState,type FormEvent} from 'react';
import {reportRangeIssue,queryToSearch} from '@/lib/report-query';
import type {Kind,Projection,CanonicalQuery,AccountOption} from '@/lib/report-wire';
import type {List} from '@/lib/accounts';
import {failureText,usePrivateGet} from './report-resource';
import './reporting.css';

function AccountPicker({orgId,options,needsCatalog,selected,change}:{orgId:string;options:AccountOption[];needsCatalog:boolean;selected:string[];change:(ids:string[])=>void}){
 const [cursor,setCursor]=useState<string|null>(null),[query,setQuery]=useState(''),[search,applySearch]=useState('');
 const params=new URLSearchParams({limit:'50'});if(cursor)params.set('cursor',cursor);if(search)params.set('q',search);
 const page=usePrivateGet<List>(needsCatalog?'/organizations/'+encodeURIComponent(orgId)+'/accounts?'+params.toString():null);
 const list=needsCatalog?page.data?.items||[]:options;
 return <fieldset className="r-account-set"><legend>Financial accounts</legend>
  <p className="muted">No selection requests all accounts, including archived history. Select at most 50. No extra accounts are silently dropped.</p>
  {needsCatalog&&<div className="r-inline"><label>Find an account<input className="input" value={query} maxLength={160} onChange={e=>setQuery(e.target.value)}/></label>
   <button type="button" className="btn btn-secondary" onClick={()=>{setCursor(null);applySearch(query)}}>Search accounts</button></div>}
  {page.loading&&<p role="status">Loading accounts…</p>}{page.error&&<p role="alert">{failureText(page.error)}</p>}
  <div className="r-checks">{list.map(a=><label key={a.id}><input type="checkbox" checked={selected.includes(a.id)}
   disabled={!selected.includes(a.id)&&selected.length>=50} onChange={e=>change(e.target.checked?[...selected,a.id]:selected.filter(x=>x!==a.id))}/>
   <span>{a.name} <small>{a.currency}{a.state==='archived'?' · archived':''}</small></span></label>)}</div>
  <div className="r-inline"><span>{selected.length?selected.length+' selected':'All accounts'}</span>
   {!!selected.length&&<button type="button" className="r-text-action" onClick={()=>change([])}>Clear selection</button>}
   {needsCatalog&&cursor&&<button type="button" className="r-text-action" onClick={()=>setCursor(null)}>First account page</button>}
   {needsCatalog&&page.data?.meta.next_cursor&&<button type="button" className="r-text-action" onClick={()=>setCursor(page.data!.meta.next_cursor!)}>Next account page</button>}
  </div></fieldset>;
}
function Form({orgId,kind,doc,initial,onApply}:{orgId:string;kind:Kind;doc:Projection|null;initial:URLSearchParams;onApply:(q:URLSearchParams)=>void}){
 const obligation=kind==='obligations';
 const [from,setFrom]=useState(initial.get('from')||''),[to,setTo]=useState(initial.get('to_exclusive')||'');
 const [asOf,setAsOf]=useState(initial.get('as_of')||''),[accounts,setAccounts]=useState(initial.getAll('account_id'));
 const [display,setDisplay]=useState(initial.get('display')||doc?.scope.display||'native'),[bucket,setBucket]=useState(initial.get('bucket')||doc?.scope.bucket||'day');
 const [comparison,setComparison]=useState(initial.get('comparison')||doc?.scope.comparison||'none'),[error,setError]=useState('');
 const [open,setOpen]=useState(!doc||doc.scope.account_scope==='selection_required');
 function apply(e:FormEvent){e.preventDefault();
   if(!obligation){const err=reportRangeIssue(from,to);if(err){setError(err);return;}}
   if(accounts.length>50){setError('Select at most 50 accounts.');return;}
   const q=new URLSearchParams();
   if(obligation){if(asOf)q.set('as_of',asOf);}
   else{
    if(from&&to){q.set('from',from);q.set('to_exclusive',to);}
    for(const id of Array.from(new Set(accounts)).sort())q.append('account_id',id);
    q.set('display',display);q.set('bucket',bucket);q.set('comparison',comparison);
   }
   setError('');setOpen(false);onApply(q);
 }
 return <details className="r-filters" open={open} onToggle={e=>setOpen(e.currentTarget.open)}><summary>Report filters</summary>
  {open&&<form onSubmit={apply} className="r-filter-form" aria-label="Report filters">
   {obligation?<><label>As of<input className="input" type="date" value={asOf} onChange={e=>setAsOf(e.target.value)}/></label>
     <p className="muted">Commitments are organization-wide stocks on the local as-of date. They cannot be filtered to a cash account.</p></>:<>
    <div className="r-form-grid">
     <label>From (inclusive)<input className="input" type="date" value={from} onChange={e=>setFrom(e.target.value)}/></label>
     <label>To (exclusive)<input className="input" type="date" value={to} onChange={e=>setTo(e.target.value)}/></label>
     <label>Display<select aria-label="Display" className="input" value={display} onChange={e=>setDisplay(e.target.value)}><option value="native">Native currency groups</option><option value="base_flow">Historical base flows</option></select></label>
     <label>Bucket<select aria-label="Bucket" className="input" value={bucket} onChange={e=>setBucket(e.target.value)}><option value="day">Day</option><option value="week">Week</option><option value="month">Month</option></select></label>
     <label>Comparison<select aria-label="Comparison" className="input" value={comparison} onChange={e=>setComparison(e.target.value)}><option value="none">No comparison</option><option value="previous">Previous period</option></select></label>
    </div>
    <p className="muted">Leave both dates blank to use the workspace default. Times follow {doc?.scope.timezone||'the workspace timezone'}, not your device.</p>
    <AccountPicker key={orgId} orgId={orgId} options={doc?.scope.account_options||[]} needsCatalog={!doc||doc.scope.account_options_truncated} selected={accounts} change={setAccounts}/>
   </>}
   {error&&<p role="alert" className="error">{error}</p>}
   <div className="r-inline"><button className="btn btn-primary">Apply filters</button><button type="button" className="btn btn-secondary" onClick={()=>{setError('');setOpen(false);setAccounts([]);setFrom('');setTo('');setAsOf('');setComparison('none');setBucket('day');setDisplay('native');onApply(new URLSearchParams())}}>Reset filters</button></div>
  </form>}</details>;
}
export function ReportFilters({orgId,kind,doc,onApply,currentQuery}:{orgId:string;kind:Kind;doc:Projection|null;onApply:(q:URLSearchParams)=>void;currentQuery?:string}){
 const echo=doc&&'query' in doc?queryToSearch(doc.query as CanonicalQuery).toString():'';
 const search=currentQuery??echo;
 return <Form key={JSON.stringify([orgId,kind,search,!!doc])} orgId={orgId} kind={kind} doc={doc} initial={new URLSearchParams(search)} onApply={onApply}/>;
}
