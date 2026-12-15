'use client';

import {useRef,useState} from 'react';
import type {FormEvent} from 'react';
import {api,ApiFailure,post} from '@/lib/api';
import {formatTestCents,formatUtcDeadline} from '@/lib/billing-format';

type Review={review:string;revision:number;plan:string;plan_version:number;monthly_price_cents:number;currency:string;interval:string;expires_in_seconds:number};
type Intent={id:string;status:string;expires_at:string;simulated:boolean};
const states:Record<string,string>={pending:'Pending synthetic evidence',paid:'Simulated payment verified',failed:'Simulated payment failed',canceled:'Canceled',expired:'Expired'};

export function LocalBillingCheckout({orgId}:{orgId:string}){
  const path=`/organizations/${orgId}/billing/checkout`;
  const [review,setReview]=useState<Review|null>(null),[intent,setIntent]=useState<Intent|null>(null);
  const [busy,setBusy]=useState(false),[error,setError]=useState('');
  const key=useRef(''),pending=useRef(false);
  const run=async(action:()=>Promise<void>)=>{
    if(pending.current)return;
    pending.current=true;setBusy(true);setError('');
    try{await action()}catch(e){setError(e instanceof ApiFailure ? e.message : 'Unable to read the test checkout. Retry safely.')}
    finally{pending.current=false;setBusy(false)}
  };
  const preview=()=>void run(async()=>{
    const result=await post<Review>(path+'/preview',{});
    key.current=crypto.randomUUID();
    setReview(result);setIntent(null);
  });
  const confirm=(e:FormEvent<HTMLFormElement>)=>{
    e.preventDefault();
    if(!review||pending.current)return;
    const form=e.currentTarget;
    const password=new FormData(form).get('password');
    form.reset();
    if(typeof password!=='string'||!password)return;
    void run(async()=>{
      const result=await api<Intent>(path,{
        method:'POST',headers:{'Idempotency-Key':key.current,'If-Match':`"${review.revision}"`},
        body:JSON.stringify({review:review.review,password}),
      });
      setIntent(result);setReview(null);
    });
  };
  return <section className="billing-panel" aria-label="Local test checkout">
    <h2>Local test checkout</h2>
    <p>Simulation only. No card information or real charge.</p>
    {error&&<p role="alert" className="billing-alert">{error}</p>}
    {!review&&!intent&&<button type="button" className="btn btn-secondary" disabled={busy} onClick={preview}>
      {busy?'Preparing review…':'Review local checkout'}
    </button>}
    {review&&<form onSubmit={confirm} aria-label="Confirm local checkout" className="billing-review">
      <p>{review.plan} v{review.plan_version}: {formatTestCents(review.monthly_price_cents,review.currency)} / {review.interval} · simulated</p>
      <p>This quote expires in {Math.ceil(review.expires_in_seconds/60)} minutes. It does not activate access.</p>
      <p><label htmlFor="local-checkout-password">Confirm with your account password</label><br/>
      <input id="local-checkout-password" name="password" type="password" autoComplete="current-password" required maxLength={1024} disabled={busy}/></p>
      <button className="btn" disabled={busy}>{busy?'Confirming…':'Confirm local test intent'}</button>{' '}
      <button type="button" className="btn btn-secondary" disabled={busy} onClick={()=>{setReview(null);setError('')}}>Back without confirming</button>
    </form>}
    {intent&&<div className="billing-review">
      <p role="status">{states[intent.status]??'Verification required'}</p>
      {intent.status==='pending'&&<p>Expires {formatUtcDeadline(intent.expires_at)}. No access was granted by this confirmation.</p>}
      <button type="button" className="btn btn-secondary" disabled={busy} onClick={()=>void run(async()=>setIntent(await api<Intent>(path+'/'+intent.id)))}>Refresh test status</button>
      {intent.status!=='pending'&&<button type="button" className="btn btn-secondary" disabled={busy} onClick={preview}>Review another intent</button>}
    </div>}
  </section>;
}
