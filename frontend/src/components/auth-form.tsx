'use client';
import {useState} from 'react';
import Link from 'next/link';
import {useRouter,useSearchParams} from 'next/navigation';
import {api,post} from '@/lib/api';
import {Alert,Button,Field} from './ui';
type Mode='register'|'login'|'verify-email'|'forgot-password'|'reset-password'|'invitation';
const titles:Record<Mode,string>={register:'Create your account',login:'Welcome back','verify-email':'Verify your email','forgot-password':'Reset your password','reset-password':'Set a new password',invitation:'Accept invitation'};
export function AuthForm({mode}:{mode:Mode}){
 const router=useRouter(),query=useSearchParams();const [email,setEmail]=useState(''),[password,setPassword]=useState(''),[token,setToken]=useState(query.get('token')??''),[error,setError]=useState(''),[success,setSuccess]=useState(''),[busy,setBusy]=useState(false);
 async function submit(e:React.FormEvent){e.preventDefault();setBusy(true);setError('');try{
  if(mode==='register'){await post('/auth/register',{email,password});setSuccess('Check your email for a verification link.');}
  if(mode==='login'){await post('/auth/login',{email,password});router.push('/onboarding');router.refresh();}
  if(mode==='verify-email'){await post('/auth/verify-email',{token});router.push('/verification-success');}
  if(mode==='forgot-password'){await post('/auth/password/request',{email});setSuccess('If the account is eligible, a reset email has been sent.');}
  if(mode==='reset-password'){await post('/auth/password/reset',{token,new_password:password});router.push('/reset-success');}
  if(mode==='invitation'){await post('/invitations/accept',{token});router.push('/organizations');}
 }catch(e){setError(e instanceof Error?e.message:'Request failed');}finally{setBusy(false)}}
 return <div className="auth-wrap"><main className="card auth-card stack"><Link className="brand" href="/">◇ Finora</Link><div><h1>{titles[mode]}</h1><p className="muted">Your financial workspace starts with a secure account.</p></div>{success?<Alert>{success}</Alert>:<form className="stack" onSubmit={submit}>{['register','login','forgot-password','verify-email'].includes(mode)&&<Field id="email" label="Work email" type="email" autoComplete="email" required={mode!=='verify-email'} value={email} onChange={e=>setEmail(e.target.value)}/>} {['register','login','reset-password'].includes(mode)&&<Field id="password" label="Password" type="password" minLength={mode==='login'?1:12} autoComplete={mode==='login'?'current-password':'new-password'} required value={password} onChange={e=>setPassword(e.target.value)}/>} {['verify-email','reset-password','invitation'].includes(mode)&&!query.get('token')&&<Field id="token" label="Token from email" required value={token} onChange={e=>setToken(e.target.value)}/>} {error&&<p className="error" role="alert">{error}</p>}<Button disabled={busy}>{busy?'Please wait…':titles[mode]}</Button></form>}<div className="actions"><Link href="/login">Log in</Link><Link href="/forgot-password">Forgot password?</Link></div>{mode==='verify-email'&&<button className="btn btn-secondary" disabled={!email||busy} onClick={async()=>{setBusy(true);setError('');try{await post('/auth/verify-email/resend',{email});setSuccess('If eligible, a new email was sent.')}catch(e){setError(e instanceof Error?e.message:'Request failed')}finally{setBusy(false)}}}>Resend verification</button>}</main></div>
}
