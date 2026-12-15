'use client';
import {useEffect,useState} from 'react';
import {useParams,useRouter} from 'next/navigation';
import Link from 'next/link';
import {api,post,patch,del,Organization,Member} from '@/lib/api';
import {AppShell} from './app-shell';
import {Alert,Button,Dialog,Field} from './ui';

type MemberMode='invite'|'role'|'revoke'|'transfer';
function useOrg(){const params=useParams<{orgId:string}>();return params.orgId}
function useDetail(orgId:string){const [org,setOrg]=useState<Organization|null>(null),[error,setError]=useState('');useEffect(()=>{api<Organization>(`/organizations/${orgId}`).then(setOrg).catch(()=>setError('Organization unavailable or access denied.'))},[orgId]);return {org,error,setOrg}}
export function OrganizationsPage(){const [orgs,setOrgs]=useState<Organization[]>([]),[error,setError]=useState('');useEffect(()=>{api<{items:Organization[]}>('/organizations').then(p=>setOrgs(p.items)).catch(()=>setError('Please log in.'))},[]);return <AppShell><main className="page"><div className="pagehead"><div><h1>Your companies</h1><p className="muted">Choose an organization. Access is checked for each request.</p></div><Link className="btn btn-primary" href="/onboarding">Create company</Link></div>{error&&<Alert>{error}</Alert>}<div className="grid">{orgs.map(o=><Link className="card" key={o.id} href={`/o/${o.id}/overview`}><h2>{o.name}</h2><p className="muted">{o.base_currency} · {o.timezone}</p><span className="pill">Open workspace</span></Link>)}</div>{!orgs.length&&!error&&<div className="card">No companies yet. Create one to begin.</div>}</main></AppShell>}
export function OnboardingPage(){const router=useRouter();const [name,setName]=useState(''),[currency,setCurrency]=useState('USD'),[timezone,setTimezone]=useState('UTC'),[start,setStart]=useState(new Date().toISOString().slice(0,10)),[error,setError]=useState(''),[busy,setBusy]=useState(false);async function submit(e:React.FormEvent){e.preventDefault();setBusy(true);setError('');try{const o=await post<Organization>('/organizations',{name,base_currency:currency,timezone,reporting_start:start});router.push(`/o/${o.id}/overview`)}catch(x){setError(String(x))}finally{setBusy(false)}}return <AppShell><main className="page"><div className="card auth-card"><h1>Create your company</h1><p className="muted">Set the reporting context. Add your first financial account after company setup.</p><form className="stack" onSubmit={submit}><Field id="company" label="Company name" required value={name} onChange={e=>setName(e.target.value)}/><div className="field"><label htmlFor="currency">Base currency</label><select id="currency" className="input" value={currency} onChange={e=>setCurrency(e.target.value)}><option>USD</option><option>EUR</option><option>GBP</option></select><small className="muted">Locked for now; future posting rules prohibit changing after transactions.</small></div><Field id="timezone" label="IANA timezone" required value={timezone} onChange={e=>setTimezone(e.target.value)}/><Field id="start" label="Reporting start date" type="date" required value={start} onChange={e=>setStart(e.target.value)}/>{error&&<p className="error" role="alert">{error}</p>}<Button disabled={busy}>{busy?'Creating…':'Create company'}</Button></form></div></main></AppShell>}
export function TeamPage(){const orgId=useOrg(),{org,error:orgError}=useDetail(orgId),[members,setMembers]=useState<Member[]>([]),[invites,setInvites]=useState<{id:string;email:string;role:string;state:string}[]>([]),[error,setError]=useState(''),[mode,setMode]=useState<MemberMode|null>(null),[target,setTarget]=useState<Member|null>(null),[email,setEmail]=useState(''),[role,setRole]=useState<'editor'|'viewer'>('viewer'),[password,setPassword]=useState('');function refresh(){api<{items:Member[]}>(`/organizations/${orgId}/memberships`).then(p=>setMembers(p.items)).catch(()=>setError('Owner access required.'));api<{items:typeof invites}>(`/organizations/${orgId}/invitations`).then(p=>setInvites(p.items)).catch(()=>{})}useEffect(()=>{api<{items:Member[]}>(`/organizations/${orgId}/memberships`).then(p=>setMembers(p.items)).catch(()=>setError('Owner access required.'));api<{items:typeof invites}>(`/organizations/${orgId}/invitations`).then(p=>setInvites(p.items)).catch(()=>{})},[orgId]);async function act(e:React.FormEvent){e.preventDefault();setError('');try{if(mode==='invite')await post(`/organizations/${orgId}/invitations`,{email,role});if(mode==='role'&&target)await patch(`/organizations/${orgId}/memberships/${target.id}`,{role});if(mode==='revoke'&&target)await patch(`/organizations/${orgId}/memberships/${target.id}`,{revoke:true});if(mode==='transfer'&&target)await post(`/organizations/${orgId}/ownership-transfer`,{target_membership_id:target.id,password,confirmation:'TRANSFER'});setMode(null);refresh()}catch(x){setError(String(x))}}return <AppShell orgId={orgId}><main className="page"><div className="pagehead"><div><p className="muted">{org?.name} / Administration</p><h1>Team</h1></div><Button onClick={()=>{setMode('invite');setTarget(null)}}>Invite employee</Button></div>{(error||orgError)&&<Alert>{error||orgError}</Alert>}<div className="table-wrap team-table"><table><thead><tr><th>Member</th><th>Role</th><th>Status</th><th>Actions</th></tr></thead><tbody>{members.map(m=><tr key={m.id}><td data-label="Member">{m.email}</td><td data-label="Role">{m.role}</td><td data-label="Status">{m.state}</td><td data-label="Actions"><div className="actions">{m.state==='active'&&m.role!=='owner'&&<><button className="btn btn-secondary" onClick={()=>{setTarget(m);setRole(m.role==='owner'?'editor':m.role);setMode('role')}}>Change role</button><button className="btn btn-secondary" onClick={()=>{setTarget(m);setMode('revoke')}}>Revoke</button><button className="btn btn-secondary" onClick={()=>{setTarget(m);setMode('transfer')}}>Make owner</button></>}</div></td></tr>)}</tbody></table></div><h2 className="spaced">Invitations</h2>{invites.length?<div className="table-wrap team-table"><table><thead><tr><th>Email</th><th>Role</th><th>Status</th><th>Action</th></tr></thead><tbody>{invites.map(i=><tr key={i.id}><td data-label="Email">{i.email}</td><td data-label="Role">{i.role}</td><td data-label="Status">{i.state}</td><td data-label="Action">{i.state==='pending'&&<button className="btn btn-secondary" onClick={async()=>{await del(`/organizations/${orgId}/invitations/${i.id}`);refresh()}}>Revoke invitation</button>}</td></tr>)}</tbody></table></div>:<p className="muted">No invitations yet.</p>}{mode&&<Dialog title={{invite:'Invite employee',role:'Change role',revoke:'Revoke access',transfer:'Transfer ownership'}[mode]} onClose={()=>setMode(null)}><form className="stack" onSubmit={act}>{mode==='invite'&&<Field id="invite-email" label="Email" type="email" required value={email} onChange={e=>setEmail(e.target.value)}/>} {['invite','role'].includes(mode)&&<div className="field"><label htmlFor="member-role">Role</label><select id="member-role" className="input" value={role} onChange={e=>setRole(e.target.value as 'editor'|'viewer')}><option value="editor">Editor</option><option value="viewer">Viewer</option></select></div>}{mode==='revoke'&&<p>Revoke {target?.email}? Organization access ends immediately.</p>}{mode==='transfer'&&<Field id="password" label="Confirm password" type="password" required value={password} onChange={e=>setPassword(e.target.value)}/>}<Button variant={mode==='revoke'?'danger':'primary'}>Confirm</Button></form></Dialog>}</main></AppShell>}
export function SettingsPage(){const orgId=useOrg(),{org,error,setOrg}=useDetail(orgId);return <AppShell orgId={orgId}><main className="page"><h1>Organization settings</h1>{error&&<Alert>{error}</Alert>}{org&&<SettingsEditor key={org.id} org={org} orgId={orgId} onSaved={setOrg}/>}</main></AppShell>}
function SettingsEditor({org,orgId,onSaved}:{org:Organization;orgId:string;onSaved:(org:Organization)=>void}){const [name,setName]=useState(org.name),[timezone,setTimezone]=useState(org.timezone),[message,setMessage]=useState('');async function save(e:React.FormEvent){e.preventDefault();try{const updated=await patch<Organization>(`/organizations/${orgId}`,{name,timezone});onSaved(updated);setMessage('Saved.')}catch(x){setMessage(String(x))}}return <form className="card auth-card stack" onSubmit={save}><Field id="name" label="Company name" value={name} onChange={e=>setName(e.target.value)}/><Field id="timezone" label="IANA timezone" value={timezone} onChange={e=>setTimezone(e.target.value)}/><p className="muted">Base currency: {org.base_currency} · Reporting start: {org.reporting_start}. Base currency changes are unavailable in Stage 04.</p>{message&&<Alert>{message}</Alert>}<Button>Save settings</Button></form>}
export function AuditPage(){
 const orgId=useOrg(),{error:orgError}=useDetail(orgId);
 type AuditEvent={id:string;action:string;subject_type:string;occurred_at:string;request_id:string;event_hash:string};
 const [result,setResult]=useState<{orgId:string;events:AuditEvent[];error?:string}|null>(null);
 useEffect(()=>{
  let active=true;
  api<{items:AuditEvent[]}>(`/organizations/${orgId}/audit-events`)
   .then(data=>{if(active)setResult({orgId,events:data.items})})
   .catch(()=>{if(active)setResult({orgId,events:[],error:'Owner access required.'})});
  return ()=>{active=false};
 },[orgId]);
 const current=result?.orgId===orgId?result:null;
 const error=current?.error||orgError;
 const events=current?.events??[];
 const time=(x:AuditEvent)=><time dateTime={x.occurred_at}>{new Date(x.occurred_at).toLocaleString()}</time>;
 const request=(x:AuditEvent)=><span title={x.event_hash}>{x.request_id.slice(0,8)}…</span>;
 return <AppShell orgId={orgId}><main className="page">
  <h1>Audit history</h1>
  {error?<Alert>{error}</Alert>:!current?<p role="status" className="muted">Loading audit history…</p>:events.length===0?
   <p className="muted">No audit events recorded.</p>:<>
    <div className="table-wrap audit-table">
     <table aria-label="Audit events"><thead><tr><th scope="col">Time</th><th scope="col">Action</th><th scope="col">Subject</th><th scope="col">Request</th></tr></thead>
     <tbody>{events.map(x=><tr key={x.id}><td>{time(x)}</td><td>{x.action}</td><td>{x.subject_type}</td><td>{request(x)}</td></tr>)}</tbody></table>
    </div>
    <ul className="audit-cards" role="list" aria-label="Audit events">
     {events.map(x=><li className="card" key={x.id}><dl>
      <div><dt>Time</dt><dd>{time(x)}</dd></div>
      <div><dt>Action</dt><dd>{x.action}</dd></div>
      <div><dt>Subject</dt><dd>{x.subject_type}</dd></div>
      <div><dt>Request</dt><dd>{request(x)}</dd></div>
     </dl></li>)}
    </ul>
   </>}
 </main></AppShell>;
}

export function ProfilePage(){
 const [me,setMe]=useState<{email:string;locale:string;timezone:string}|null>(null);
 const [message,setMessage]=useState('');
 const [timezoneInput,setTimezoneInput]=useState('');
 useEffect(()=>{api<{email:string;locale:string;timezone:string}>('/me').then(data=>{setMe(data);setTimezoneInput(data.timezone)}).catch(()=>setMessage('Please log in.'))},[]);
 async function save(data:{locale?:string;timezone?:string}){
  try{const updated=await patch<{email:string;locale:string;timezone:string}>('/me',data);setMe(updated);setMessage('Saved.')}
  catch(error){setMessage(error instanceof Error?error.message:'Update failed')}
 }
 return <AppShell><main className="page"><h1>Personal profile</h1>{me&&<div className="card auth-card stack"><p>{me.email}</p><div className="field"><label htmlFor="locale">Language</label><select id="locale" className="input" value={me.locale} onChange={e=>void save({locale:e.target.value})}><option value="en">English</option><option value="ru">Русский</option></select></div><form className="stack" onSubmit={e=>{e.preventDefault();void save({timezone:timezoneInput})}}><Field id="personal-timezone" label="IANA timezone" required value={timezoneInput} onChange={e=>setTimezoneInput(e.target.value)}/><Button>Save timezone</Button></form>{message&&<Alert>{message}</Alert>}</div>}</main></AppShell>
}
