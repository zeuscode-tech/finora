'use client';
import {useEffect,useState} from 'react';
import {useParams} from 'next/navigation';
import Link from 'next/link';
import {api} from '@/lib/api';

export function OwnerOnly({children}:{children:React.ReactNode}){
 const {orgId}=useParams<{orgId:string}>();
 const [access,setAccess]=useState<{orgId:string;allowed:boolean}|null>(null);
 useEffect(()=>{
  let active=true;
  api<{role:string}>(`/organizations/${orgId}/my-membership`)
   .then(m=>{if(active)setAccess({orgId,allowed:m.role==='owner'})})
   .catch(()=>{if(active)setAccess({orgId,allowed:false})});
  return()=>{active=false};
 },[orgId]);
 if(access?.orgId!==orgId)return <main className="page" role="status">Checking access…</main>;
 if(!access.allowed)return <main className="page"><h1>Access denied</h1><p>Only company owners can open this page.</p><Link href={`/o/${orgId}/overview`}>Back to overview</Link></main>;
 return <>{children}</>;
}
