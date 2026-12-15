'use client';
import {useState} from 'react';
import {Line,LineChart,ResponsiveContainer,Tooltip,XAxis,YAxis,CartesianGrid} from 'recharts';
import {chartUnits} from '@/lib/report-chart';
import {reportMoney} from '@/lib/report-display';
import type {Drill,Flow,Projection} from '@/lib/report-wire';
import './reporting.css';

function exactCoordinate(units:number,places:number):string{
 if(!Number.isSafeInteger(units))return '';
 const raw=BigInt(Math.abs(units)).toString().padStart(places+1,'0');
 return (units<0?'−':'')+(places?raw.slice(0,-places)+'.'+raw.slice(-places):raw);
}
const series=[
 {key:'inflows',name:'Gross inflows',ink:'#0f766e'}, {key:'outflows',name:'Gross outflows',ink:'#a65009'}, {key:'net',name:'Net movement',ink:'#344054'},
] as const;
const opSeries=[
 {key:'revenue',name:'Cash-basis revenue',ink:'#0f766e'}, {key:'expense',name:'Cash-basis expense',ink:'#a65009'}, {key:'surplus',name:'Operating surplus',ink:'#344054'},
] as const;
type Metric='inflows'|'outflows'|'net'|'revenue'|'expense'|'surplus';
function amount(flow:Flow|undefined|null,key:Metric) {
 if(!flow)return null;return key==='revenue'||key==='expense'||key==='surplus'?flow.operating_known[key]:flow[key];
}
export function ReportTrend({doc,onDrill}:{doc:Projection;onDrill?:Drill}){
 const base=doc.scope.display==='base_flow',operating=doc.report_type==='operating-result';
 const currencies=base?[doc.scope.base_currency]:Object.keys(doc.native);
 const [choice,setChoice]=useState('');
 const currency=currencies.includes(choice)?choice:currencies[0];
 const unit=base?doc.scope.base_minor_units:doc.native[currency]?.minor_units;
 const lines=operating?opSeries:series;
 if(!currency||unit===undefined||doc.buckets.length===0)return <p className="muted">There are no applicable trend buckets for this scope.</p>;

 const rows=doc.buckets.map(b=>{
   const flow=base?b.base_flow:b.native[currency]||null;
   const points:Partial<Record<Metric,number|null>>={};
   let rangeInvalid=false;
   for(const line of lines){
     const point=chartUnits(amount(flow,line.key),unit);
     if(point==='unsafe'){rangeInvalid=true;points[line.key]=null;}
     else points[line.key]=!flow||flow.missing_count>0?null:point;
   }
   return {bucket:b,flow,label:b.from,rangeInvalid,...points};
 });
 const all=rows.flatMap(r=>lines.map(s=>r[s.key]).filter((p):p is number=>typeof p==='number'));
 const unsafe=rows.some(r=>r.rangeInvalid)||(all.length>0&&Math.max(...all)-Math.min(...all)>Number.MAX_SAFE_INTEGER);
 const some=all.length>0;
 return <section className="r-panel r-trend" aria-label="Report trend">
  <div className="r-panel-head"><div><div className="r-eyebrow">Over time</div><h2>{operating?'Operating trend':'Cash movement trend'}</h2></div>
   {!base&&currencies.length>1&&<label>Chart currency<select className="input" value={currency} onChange={e=>setChoice(e.target.value)}>{currencies.map(c=><option key={c}>{c}</option>)}</select></label>}
  </div>
  <p className="muted">{currency} · {base?'Frozen base-valued flows':'Native currency only'} · {doc.scope.bucket} buckets. A gap indicates unavailable valuation; incomplete points are known subtotals. Coverage is based on the full period, not a separate bank check for each bucket.</p>
  {unsafe?<p className="alert">Values exceed the safe chart range. Use the exact table below.</p>:
   !some?<p className="alert">No fully valued trend points. Available subtotals appear in the table.</p>:
   <div className="r-chart" aria-hidden="true"><ResponsiveContainer width="100%" height="100%" minWidth={1}>
    <LineChart accessibilityLayer={false} data={rows} margin={{top:14,right:12,bottom:8,left:4}}>
     <CartesianGrid vertical={false} stroke="#e2e8f0"/><XAxis dataKey="label" minTickGap={28} tick={{fontSize:11,fill:'#475467'}}/>
     <YAxis allowDecimals={false} width={80} tick={{fontSize:11,fill:'#475467'}} tickFormatter={n=>exactCoordinate(Number(n),unit)}/>
     <Tooltip isAnimationActive={false} content={({active,payload})=>{
       const row=payload?.[0]?.payload as (typeof rows)[number]|undefined;
       return active&&row?<div className="r-tooltip"><b>{row.label}</b><br/>{row.bucket.status}<br/>
        {lines.map(s=><span key={s.key}>{s.name}: {reportMoney(amount(row.flow,s.key),currency,unit)}<br/></span>)}</div>:null;}}/>
     {lines.map(s=><Line key={s.key} dataKey={s.key} name={s.name} stroke={s.ink} strokeWidth={2} dot={rows.length<35} type="linear" connectNulls={false} isAnimationActive={false}/>)}
    </LineChart></ResponsiveContainer></div>}
  <div className="r-legend">{lines.map(s=><span key={s.key}><i style={{background:s.ink}}/>{s.name}</span>)}</div>
  <details className="r-expand" open={unsafe||!some||undefined}><summary>Exact chart values</summary>
   <div className="r-scroll" tabIndex={0} aria-label="Exact chart values"><table><caption>{currency} · exact values and completeness by interval</caption><thead><tr>
    <th scope="col">Period</th>{lines.map(s=><th scope="col" key={s.key}>{s.name}</th>)}<th scope="col">Evidence state</th>
   </tr></thead><tbody>{rows.map(row=><tr key={row.bucket.key}>
    <th scope="row">{onDrill?<button className="r-text-action" onClick={()=>onDrill({bucket:row.bucket.key,period:'current',...(!base?{currency}:{})},'Bucket from '+row.label)}>{row.label}</button>:row.label}<small>Until {row.bucket.to_exclusive} (exclusive)</small></th>
    {lines.map(s=><td className="r-money" key={s.key}>{reportMoney(amount(row.flow,s.key),currency,unit)}</td>)}
    <td>{row.bucket.status}{row.flow?.missing_count?' · '+row.flow.missing_count+' missing FX':''}</td>
   </tr>)}</tbody></table></div></details></section>;
}
