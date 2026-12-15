'use client';
import Link from 'next/link';
import {useState,type ReactNode} from 'react';
import {accountAvailability,agingLabel,human,issueInfo,marginText,reportMoney} from '@/lib/report-display';
import type {Amount,Drill,Flow,Projection} from '@/lib/report-wire';
import {ReportTrend} from './report-trend';

export function Pill({value}:{value:string}){return <span className="r-status" data-status={value}>{human(value)}</span>}
function Kpi({name,value,inspect}:{name:string;value:string;inspect?:()=>void}){
 return <div className="r-kpi"><dt>{name}</dt><dd>{inspect?<button type="button" className="r-text-action" aria-label={name+': '+value+'. Inspect evidence'} onClick={inspect}>{value}</button>:value}</dd></div>
}
function DataTable({caption,heads,children}:{caption:string;heads:string[];children:ReactNode}){
 return <div className="r-scroll" role="region" aria-label={caption} tabIndex={0}><table data-first-column={heads[0]}><caption>{caption}</caption>
  <thead><tr>{heads.map(head=><th key={head} scope="col">{head}</th>)}</tr></thead><tbody>{children}</tbody></table></div>;
}
export function ScopeBar({doc,capturedAt}:{doc:Projection;capturedAt?:string}){
 const s=doc.scope;
 return <section className="r-panel r-scope" aria-label="Report scope"><div className="r-panel-head"><div className="r-eyebrow">{capturedAt?'Captured assessment':'Report scope'}</div><div className="r-scope-state"><Pill value={doc.status}/>{doc.issues.length>0&&<a className="r-link" href="#report-quality">Review {doc.issues.length} issue{doc.issues.length===1?'':'s'}</a>}</div></div>
  <h2>{doc.report_type==='obligations'?'As of '+s.as_of:s.from+' to '+s.to_exclusive+' (exclusive)'}</h2>
  <p>{doc.report_type==='obligations'?'Organization-wide commitments · no account filter':s.account_ids.length+' selected account'+(s.account_ids.length===1?'':'s')+' · '+(s.display==='base_flow'?'Historical base flows':'Native currency groups')} · {s.timezone}</p>
  {s.partial_day&&<p className="r-hint">Partial day: data ends at {s.end_exclusive}, not the following midnight.</p>}
  <details className="r-expand"><summary>Exact scope and provenance</summary><dl className="r-pairs">
   <dt>Workspace</dt><dd>{s.organization_name}</dd><dt>Included from</dt><dd>{s.start}</dd><dt>Excluded from</dt><dd>{s.end_exclusive}</dd>
   <dt>Known at</dt><dd>{s.known_at}</dd><dt>Account scope</dt><dd>{human(s.account_scope)}{s.account_ids.length?' · '+s.account_ids.join(', '):''}</dd>
   <dt>Policy / algorithm</dt><dd>{s.policy} / {s.algorithm}</dd><dt>Data revision</dt><dd>{s.data_revision}</dd><dt>Fingerprint</dt><dd className="r-code">{doc.fingerprint}</dd>
   <dt>Evidence positions</dt><dd>{doc.evidence_count}</dd><dt>Saved checks</dt><dd>{s.check_ids.length?s.check_ids.join(', '):'None'}</dd>
  </dl></details></section>;
}
export function QualityPanel({orgId,doc}:{orgId:string;doc:Projection}){
 if(doc.status==='complete'&&!doc.issues.length)return null;
 return <section className="r-panel" id="report-quality" aria-label="Reporting quality">
  <h2>{doc.status==='unreconciled'?'Closing observation differs':'Incomplete financial evidence'}</h2>
  <p>{doc.report_type==='obligations'?'This assessment covers recorded commitments only. A register cannot establish the absence of unrecorded debts.':doc.report_type==='cash-flow'?'Known movements remain visible; they do not establish that the selected cash flow is complete. No balancing entry is inferred.':'Known subtotals remain visible. They are not complete operating results. No balancing entry is inferred.'}</p>
  <ul className="r-list">{doc.issues.map(code=>{const info=issueInfo(code,orgId);return <li key={code}>{info.label}{' '}
    {info.href&&<Link className="r-link" href={info.href} aria-label={'Review '+human(code)}>Review</Link>}{' '}<small>{code}</small></li>})}</ul>
  {doc.accounts.some(a=>a.issues?.length||a.check)&&<details className="r-expand"><summary>Affected accounts and coverage</summary>
   {doc.accounts.filter(a=>a.issues?.length||a.check).map(a=><article key={a.account_id} className="r-group">
    <h3>{a.name} · {a.currency}</h3><p>{a.issues?.length?a.issues.map(code=>issueInfo(code,orgId).label).join(' '):'No account issue reported.'}</p>
    {a.check?<p>{a.check.reviewed?'Reviewed':'Not reviewed'} · {a.check.stale?'Native evidence changed':human(a.check.status)} · {a.check.report_stale?'Reporting evidence changed. ':''}
      {a.check.stale?'Historical variance (not current)': 'Signed variance'}: {reportMoney(a.check.variance,a.currency,a.minor_units)}.{' '}
      <Link className="r-link" href={'/o/'+orgId+'/reconciliation/'+a.check.id}>Open saved reconciliation</Link></p>:<p>No matching reconciliation for this exact period.</p>}
    {a.coverage_detail&&<p>{human(a.coverage_detail.state)} · {a.coverage_detail.period_start} to {a.coverage_detail.period_end} · {a.coverage_detail.gap_count===null?'Gap count unknown':a.coverage_detail.gap_count+' recorded gaps'}
     {a.coverage_detail.known_at?' · assessed '+a.coverage_detail.known_at:''}{a.coverage_detail.reviewed_at?' · reviewed '+a.coverage_detail.reviewed_at:''}
     {a.coverage_detail.gaps.length>0&&<small> · {a.coverage_detail.gaps.map(g=>g.period_start+' to '+g.period_end).join('; ')}</small>}</p>}
    {Object.entries(a.affected_postings||{}).map(([code,n])=><span key={code}>{code}: {n} affected posting{n===1?'':'s'}. </span>)}
   </article>)}</details>}
 </section>
}
function GroupMovement({currency,flow,base,drill}:{currency:string;flow:Flow;base:boolean;drill:Drill}){
 const select=base?{}:{currency};const money=(value:Amount|undefined)=>reportMoney(value,currency,flow.minor_units);
 return <article className="r-group"><h3>{currency} · {base?'historical base flows only':'native recorded movements'}</h3>
  <p>{flow.known_count} valued movement{flow.known_count===1?'':'s'} · {flow.missing_count} missing{flow.missing_count>0?' · known subtotal only':''}.</p>
  <dl className="r-kpis">{([['Gross inflows','gross_inflows',flow.inflows],['Gross outflows','gross_outflows',flow.outflows],['Net movement','net',flow.net]] as const).map(([name,id,value])=>
   <Kpi key={id} name={name} value={money(value)} inspect={()=>drill({...select,period:'current',metric:id},name+' · '+currency)}/>)}</dl>
  <details className="r-expand"><summary>External, internal and unresolved components</summary>
   <DataTable caption={currency+' · scope-aware movement bridge'} heads={['Component','Signed net or magnitude','Source']}>
    {([['Verified external gross in',flow.external_known.inflows,'external_inflows'],['Verified external gross out',flow.external_known.outflows,'external_outflows'],
       ['Verified external net',flow.external_known.net,'external_known'],['Internal net',flow.internal_net,'internal_net'],['Unresolved net',flow.nature.unresolved,'nature.unresolved']] as const).map(([name,value,id])=>
      <tr key={name}><th scope="row">{name}</th><td className="r-money">{money(value)}</td><td><button className="r-text-action" onClick={()=>drill({...select,period:'current',metric:id},name+' · contributing '+(id==='external_known'?'external ':'')+'components')}>Inspect components</button></td></tr>)}
   </DataTable>
   {base&&<p>Internal transfer translation effect: <button className="r-text-action" onClick={()=>drill({period:'current',metric:'translation_effect'},'Transfer translation effect · '+currency)}>{money(flow.translation_effect)}</button>. Not operating income or a realized accounting gain.</p>}
   <p className="muted">Internal treatment requires both eligible transfer legs in scope. External gross rows are magnitudes; unresolved components are not promoted to verified external flows.</p>
  </details>
  <details className="r-expand"><summary>Cash-flow nature</summary><DataTable caption={currency+' · signed flow by nature'} heads={['Nature','Signed amount','Source']}>
   {Object.entries(flow.nature).map(([nature,value])=><tr key={nature}><th scope="row">{human(nature)}</th><td className="r-money">{money(value)}</td><td><button className="r-text-action" onClick={()=>drill({...select,period:'current',nature},human(nature)+' flow · '+currency)}>Inspect {nature}</button></td></tr>)}
  </DataTable></details></article>
}
export function CashSections({doc,drill,quality}:{doc:Projection;drill:Drill;quality:ReactNode}){
 return <><section className="r-panel"><div className="r-eyebrow">Cash on hand</div><h2>Native balance bridge</h2>
  <p>Closing cash includes opening stock, stock entered on newly opened accounts and signed movements. Stocks in different currencies are never added together.</p>
  {Object.keys(doc.native).length>0?<DataTable caption="Recorded native cash by currency" heads={['Currency','Opening','Stock entered','Gross inflows','Gross outflows','Net','Closing']}>
   {Object.entries(doc.native).map(([code,g])=><tr key={code}><th scope="row">{code}</th>{([['opening',g.opening],['stock_entered',g.stock_entered],['gross_inflows',g.inflows],['gross_outflows',g.outflows],['net',g.net]] as const).map(([metric,v])=><td className="r-money" key={metric}><button className="r-text-action" aria-label={code+' '+human(metric)+': '+reportMoney(v,code,g.minor_units)+'. Inspect evidence'} onClick={()=>drill({period:'current',currency:code,metric},human(metric)+' · '+code)}>{reportMoney(v,code,g.minor_units)}</button></td>)}
    <td><button className="r-text-action r-money" onClick={()=>drill({currency:code,metric:'closing',period:'current'},'Native closing · '+code)}>{reportMoney(g.closing,code,g.minor_units)}</button></td></tr>)}
   </DataTable>:<p>No applicable native balance in this period.</p>}
  <details className="r-expand"><summary>Balances by account ({doc.accounts.length})</summary>
   <DataTable caption="Per-account cash bridge; not yet open is not a zero balance" heads={['Account','Opening','Stock entered','In','Out','Net','Closing']}>
   {doc.accounts.map(a=><tr key={a.account_id}><th scope="row"><button className="r-text-action" onClick={()=>drill({period:'current',account_id:a.account_id},'Account evidence · '+a.name)}>{a.name}</button><small>{a.currency} · {human(a.state)}</small>{a.opened_during_period&&<small>{accountAvailability(a)}</small>}</th>
    {a.applicable_from===null?<td colSpan={6}>{accountAvailability(a)}</td>:([['opening',a.opening],['stock_entered',a.stock_entered],['gross_inflows',a.inflows],['gross_outflows',a.outflows],['net',a.net],['closing',a.closing]] as const).map(([metric,v])=><td key={metric} className="r-money"><button className="r-text-action" onClick={()=>drill({period:'current',account_id:a.account_id,metric},a.name+' · '+human(metric))}>{reportMoney(v,a.currency,a.minor_units)}</button></td>)}</tr>)}</DataTable></details>
  </section>{quality}
  <section className="r-panel"><div className="r-eyebrow">Period flows</div><h2>Recorded and verified movements</h2>
   <NativeGroups preferred={doc.scope.base_currency} groups={Object.keys(doc.native)} label="Additional native movement groups" render={c=><GroupMovement key={c} currency={c} flow={doc.native[c]} base={false} drill={drill}/>}/>
   {doc.base_flow&&<GroupMovement currency={doc.scope.base_currency} flow={doc.base_flow} base drill={drill}/>}
   {!doc.base_flow&&<p>No base-valued flow is available.</p>}
  </section>
  <ReportTrend doc={doc} onDrill={drill}/><Compare doc={doc} drill={drill}/>
 </>;
}
function NativeGroups({groups,label,render,preferred}:{groups:string[];label:string;render:(code:string)=>ReactNode;preferred:string}){
 const sorted=[...groups].sort((a,b)=>a===preferred?-1:b===preferred?1:a.localeCompare(b));
 return <>{sorted.slice(0,1).map(render)}{sorted.length>1&&<details className="r-expand"><summary>{label} ({sorted.length>5?String(sorted.length-1)+' currencies':sorted.slice(1).join(', ')})</summary>{sorted.slice(1).map(render)}</details>}</>;
}
function OperatingGroup({doc,flow,currency,base,drill}:{doc:Projection;flow:Flow;currency:string;base:boolean;drill:Drill}){
 const o=flow.operating_known,partial=doc.status!=='complete'||!o.complete;
 const sel=base?{}:{currency};
 return <article className="r-group"><h3>{currency} · {base?'historical base flow':'native operating components'}</h3>
  <p>{partial?'Known subtotals only. Unresolved or unavailable evidence may change the result.':'Complete for the selected scope.'}</p>
  <dl className="r-kpis">{(['revenue','expense','surplus'] as const).map(key=><Kpi key={key}
   name={(partial?'Known ':'')+human(key)} value={reportMoney(o[key],currency,flow.minor_units)} inspect={()=>drill({...sel,period:'current',metric:key},human(key)+' contributions · '+currency)}/>)}
   <Kpi name="Operating margin" value={marginText(flow,doc.status)}/></dl></article>;
}
export function OperatingSections({doc,drill,quality}:{doc:Projection;drill:Drill;quality:ReactNode}){
 const [kind,setKind]=useState('all'),[page,setPage]=useState(0);
 const groups=doc.categories.filter(x=>x.group===doc.scope.display);
 const kinds=[...new Set(groups.map(g=>g.kind))].sort();
 const rows=groups.filter(x=>kind==='all'||x.kind===kind),take=12,shown=rows.slice(page*take,(page+1)*take);
 return <><section className="r-panel"><div className="r-eyebrow">Management reporting</div><h2>Cash-basis operating result</h2>
  <p>Revenue is net of verified customer refunds. Expense is net of verified supplier refunds. Refunds fall in their own posting periods; a reduction may make a signed total negative.</p>
  <NativeGroups preferred={doc.scope.base_currency} groups={Object.keys(doc.native)} label="Additional native operating groups" render={c=><OperatingGroup key={c} doc={doc} currency={c} flow={doc.native[c]} base={false} drill={drill}/>}/>
  {doc.base_flow?<OperatingGroup doc={doc} currency={doc.scope.base_currency} flow={doc.base_flow} base drill={drill}/>:<p>No applicable base flow.</p>}
  <p className="muted">Loan principal, internal transfers, owner capital and asset purchases are not operating results. Interest and fees require an explicit classification.</p></section>{quality}
  <section className="r-panel"><div className="r-panel-head"><div><div className="r-eyebrow">Allocation detail</div><h2>Category contributions</h2></div>
   {kinds.length>0&&<label>Show classification<select className="input" value={kind} onChange={e=>{setPage(0);setKind(e.target.value)}}><option value="all">All classifications</option>{kinds.map(k=><option key={k} value={k}>{human(k)}</option>)}</select></label>}</div>
  <p>{doc.scope.display==='base_flow'?'Frozen base flow':'Native currency groups'} · signed allocation amounts. A missing category label is not replaced with a current name.</p>
  {rows.length?<DataTable caption={rows.length+' matching category rows; no top-N truncation'} heads={['Category / revision','Classification','Currency','Postings','Missing FX','Signed contribution','Source']}>
    {shown.map((r,i)=><tr key={[r.category_id,r.kind,r.currency,r.revision,i].join('/')}><th scope="row">{r.name||(r.category_id?'Captured category label unavailable':r.kind==='unclassified'?'Unclassified':'Uncategorized explicit classification')}
    <small>{r.category_id||'No category ID'}{r.revision!==null?' · revision '+r.revision:''}</small></th><td>{human(r.kind)}</td><td className="r-iso">{r.currency}</td><td>{r.posting_count}</td><td>{r.missing_count}</td><td className="r-money">{reportMoney(r.signed_amount,r.currency,r.minor_units)}</td>
    <td><button className="r-text-action" onClick={()=>drill({period:'current',kind:r.kind,category_id:r.category_id||'uncategorized',...(r.group==='native'?{currency:r.currency}:{})},'Category · '+(r.name||r.category_id||'uncategorized')+' · '+r.kind)}>Inspect category</button></td></tr>)}</DataTable>:<p>No matching operating allocations. This is not evidence that the books are complete.</p>}
   {rows.length>take&&<nav className="r-actions" aria-label="Category pages"><span>{page*take+1}–{Math.min(rows.length,(page+1)*take)} of {rows.length} category rows</span><button className="btn btn-secondary" disabled={!page} onClick={()=>setPage(page-1)}>Previous categories</button><button className="btn btn-secondary" disabled={(page+1)*take>=rows.length} onClick={()=>setPage(page+1)}>Next categories</button></nav>}</section>
  <ReportTrend doc={doc} onDrill={drill}/><Compare doc={doc} drill={drill}/></>;
}
function Compare({doc,drill}:{doc:Projection;drill:Drill}){
 const c=doc.comparison;
 if(!c)return doc.scope.comparison==='previous'?<p className="alert">The previous period is unavailable for this scope.</p>:null;
 const definitive=doc.status==='complete'&&c.status==='complete';
 return <section className="r-panel"><div className="r-eyebrow">Previous window</div><h2>Period comparison</h2><p>{c.from&&c.to_exclusive?c.from+' inclusive to '+c.to_exclusive+' exclusive':'Previous window unavailable'} · {doc.scope.timezone} · <Pill value={c.status}/></p>
  <p className="r-small">{c.start&&c.end_exclusive?'UTC: '+c.start+' to '+c.end_exclusive+'.':'No comparable elapsed interval.'} {c.issues?.join(' · ')}</p>
  {!definitive&&<p className="alert">At least one period is incomplete or unavailable. Known subtotals are not a definitive trend.</p>}
  {!!c.native&&Object.entries(c.native).map(([code,g])=><p key={code}>Previous native net · <button className="r-text-action" onClick={()=>drill({period:'previous',currency:code,metric:'net'},'Previous period native net · '+code)}>{reportMoney(g.net,code,g.minor_units)}</button></p>)}
  {c.base_flow&&<p>Previous historical base flow · <button className="r-text-action" onClick={()=>drill({period:'previous',metric:'net'},'Previous period base net · '+doc.scope.base_currency)}>{reportMoney(c.base_flow.net,doc.scope.base_currency,doc.scope.base_minor_units)}</button></p>}
  {c.delta&&Object.keys(c.delta).length>0&&<DataTable caption={'Comparable change · '+doc.scope.base_currency+' historical base flow'} heads={['Measure','Change','Percent','Availability']}>
  {Object.entries(c.delta).map(([key,v])=><tr key={key}><th scope="row">{human(key)}</th><td className="r-money">{definitive?reportMoney(v.amount,doc.scope.base_currency,doc.scope.base_minor_units):'—'}</td><td className="r-money">{definitive&&v.percent!==null?v.percent+'%':'—'}</td><td>{v.reason?human(v.reason):(definitive?'Comparable':'Incomplete scope')}</td></tr>)}</DataTable>}
 </section>;
}
export function ObligationSections({orgId,doc,drill,quality}:{orgId:string;doc:Projection;drill:Drill;quality:ReactNode}){
 const ob=doc.obligations;
 if(!ob)return <section className="r-panel"><h2>Commitment status unavailable</h2><p>No organization-wide as-of projection was supplied.</p></section>;
 return <><section className="r-panel"><div className="r-eyebrow">Organization-wide · {ob.as_of}</div><h2>Receivables and payables</h2>
  <p>Outstanding commitments are as-of stocks by direction and native currency, not new cash movements. A cancellation is not a payment. This report covers the recorded register, not the absence of unrecorded debts.</p>
  {!ob.groups.length&&<p>No applicable commitments as of {ob.as_of}.</p>}
  {ob.groups.map(g=><article key={g.direction+g.currency} className="r-group"><h3>{human(g.direction)} · {g.currency}</h3>
   <p>{g.count} commitments in group. Upcoming includes due today through the next 30 local days.</p><dl className="r-kpis">
    {([['Face amount',g.face_amount,'face_amount'],['Active settled',g.settled_amount,'settled_amount'],['Outstanding',g.outstanding_amount,'outstanding_amount'],['Overdue',g.overdue_amount,'overdue_amount'],['Upcoming due (30 days)',g.upcoming_amount,'upcoming_amount'],['Cancelled face',g.cancelled_face_amount,'cancelled_face_amount']] as const).map(([l,v,metric])=><Kpi key={l} name={l} value={reportMoney(v,g.currency,g.minor_units)} inspect={()=>drill({period:'current',type:'obligation',currency:g.currency,direction:g.direction,metric},l+' · '+g.direction+' · '+g.currency)}/>)}</dl>
   <details className="r-expand"><summary>{g.currency} {g.direction} aging</summary>
    <DataTable caption={'Open outstanding commitments · '+g.currency+' · '+g.direction} heads={['Aging band','Count','Outstanding','Source']}>
    {g.aging.map(b=><tr key={b.band}><th scope="row">{agingLabel(b.band)}</th><td>{b.count}</td><td className="r-money">{reportMoney(b.amount,g.currency,g.minor_units)}</td>
     <td><button className="r-text-action" onClick={()=>drill({type:'obligation',period:'current',currency:g.currency,direction:g.direction,aging_band:b.band},g.currency+' '+g.direction+' · '+agingLabel(b.band))}>Inspect commitments</button></td></tr>)}</DataTable></details>
   </article>)}</section>{quality}
   <section className="r-panel"><h2>Commitment detail</h2><p>Due today is not overdue. An absent due date is unscheduled. Current source pages may show subsequent changes.</p>
   {ob.items?.length>0&&<DataTable caption={'Showing '+ob.items.length+' of '+ob.count+' captured commitments; use all evidence for the full register'} heads={['Counterparty','Due date','Direction','Face','Active settled','Outstanding','Status / source']}>
   {ob.items.map(row=><tr key={row.id}><th scope="row">{row.counterparty||'Counterparty not recorded'}<small>{row.id}</small></th><td className="r-date">{row.due_on||'Unscheduled'}</td><td>{human(row.direction)}</td>
    <td className="r-money">{reportMoney(row.total_amount,row.currency,row.minor_units)}</td><td className="r-money">{reportMoney(row.settled_amount,row.currency,row.minor_units)}</td><td className={row.outstanding_amount===null?undefined:'r-money'}>{row.outstanding_amount===null?'Not applicable':reportMoney(row.outstanding_amount,row.currency,row.minor_units)}</td>
    <td>{human(row.status)} · <Link className="r-link" href={'/o/'+orgId+'/obligations/'+row.id}>Open commitment</Link><br/><button className="r-text-action" onClick={()=>drill({period:'current',type:'obligation_event',obligation_id:row.id},'Recorded history · '+row.counterparty)}>Captured history</button></td></tr>)}</DataTable>}
   <div className="r-actions"><button className="btn btn-secondary" onClick={()=>drill({type:'obligation',period:'current'},'All commitments')}>All commitment evidence</button>
   <button className="r-text-action" onClick={()=>drill({type:'obligation_settlement',period:'current'},'Linked settlements')}>Linked settlement evidence</button>
   <Link className="r-link" href={'/o/'+orgId+'/obligations'}>Current obligations register</Link></div></section></>;
}
