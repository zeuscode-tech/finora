'use client';
import {useCallback,useEffect,useState} from 'react';
import {api,ApiFailure} from '@/lib/api';
import {reportApi} from '@/lib/report-query';
import type {Kind,ReportDocument} from '@/lib/report-wire';

/** Keying the data, as well as aborting fetch, prevents even one frame of cross-workspace content. */
export function usePrivateGet<T>(path:string|null, intervalMs:number|((value:T|null)=>number)=0) {
 const [generation,advance]=useState(0);
 const key=path===null?null:JSON.stringify([path,generation]);
 const [result,store]=useState<{key:string,data:T|null,error:Error|null}|null>(null);
 const refresh=useCallback(()=>advance((n)=>n+1),[]);
 useEffect(()=>{
   if(!path||key===null)return;
   let live=true,pending=false,timer=0;
   let last:T|null=null;
   const controller=new AbortController();
   const load=async()=>{
     if(!live||pending)return;
     pending=true;
     try{
       const data=await api<T>(path,{signal:controller.signal});
       last=data;
       if(live)store({key,data,error:null});
     }catch(e){
       last=null;
       if(live)store({key,data:null,error:e instanceof Error?e:new Error('Report unavailable.')});
     }finally{pending=false;if(live){window.clearTimeout(timer);const delay=typeof intervalMs==='function'?intervalMs(last):intervalMs;
       if(delay>0)timer=window.setTimeout(whenVisible,delay);}}
   };
   void load();
   const whenVisible=()=>{if(document.visibilityState==='visible')void load();};
   window.addEventListener('focus',whenVisible);document.addEventListener('visibilitychange',whenVisible);

   return ()=>{live=false;controller.abort();if(timer)window.clearTimeout(timer);
    window.removeEventListener('focus',whenVisible);document.removeEventListener('visibilitychange',whenVisible);};
 },[path,key,intervalMs]);
 const fresh=key!==null&&result?.key===key?result:null;
 return {data:fresh?.data??null,error:fresh?.error??null,loading:!!path&&!fresh,refresh};
}
export function useReportResource(orgId:string,kind:Kind,search:string,active=true){
 return usePrivateGet<ReportDocument>(active?reportApi(orgId,kind)+(search?'?'+search.replace(/^\?/,''):''):null);
}
export function isDenied(error:unknown){return error instanceof ApiFailure&&[401,403,404].includes(error.status);}
export function isStale(error:unknown){return error instanceof ApiFailure&&[409,412].includes(error.status);}
export function failureText(error:Error|null) {
 if(isDenied(error))return 'You do not have access to this resource in this workspace.';
 if(isStale(error))return 'The reviewed financial data changed. Refresh and review before continuing.';
 return error?.message||'The request could not be completed.';
}
