import type {Kind,ReportKind,CanonicalQuery,EvidenceSelector,ExportJob} from './report-wire';
export const reportApi=(orgId:string,kind:Kind)=>'/organizations/'+encodeURIComponent(orgId)+(kind==='dashboard'?'/dashboard':'/reports/'+kind);
export const reportsApi=(orgId:string)=>'/organizations/'+encodeURIComponent(orgId)+'/reports';
export const reportHref=(orgId:string,kind:Kind)=>'/o/'+encodeURIComponent(orgId)+(kind==='dashboard'?'/overview':'/reports/'+kind);
export const uuidPattern=/^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;
export function queryToSearch(query:CanonicalQuery):URLSearchParams{
 const params=new URLSearchParams();
 for(const key of Object.keys(query).sort()) for(const value of ([] as string[]).concat(query[key])) params.append(key,value);
 return params;
}
export function evidenceSearch(selector:EvidenceSelector,cursor:string|null) {
 const params=new URLSearchParams({limit:'25'});
 Object.entries(selector).sort(([a],[b])=>a.localeCompare(b)).forEach(([name,value])=>{if(value!=null) params.set(name,value)});
 if(cursor) params.set('cursor',cursor);
 return params;
}
export function reportRangeIssue(start:string,end:string) {
 if(!start&&!end) return '';
 if(!start||!end) return 'Supply both period dates or leave both blank for the workspace default.';
 const calendarDay=(label:string)=>{
   if(!/^\d{4}-\d{2}-\d{2}$/.test(label))return null;
   const date=new Date(label+'T00:00:00Z');
   return Number.isNaN(date.valueOf())||date.toISOString().slice(0,10)!==label?null:date.valueOf()/86400000;
 };
 const a=calendarDay(start),b=calendarDay(end);
 if(a===null||b===null)return 'Use valid calendar dates.';
 if(a>=b)return 'The exclusive end date must follow the start date.';
 if(b-a>366)return 'Select at most 366 calendar days.';
 return '';
}
export function reviewedQueryPath(orgId:string, type:ReportKind, query:CanonicalQuery){
 const search=queryToSearch(query).toString();return reportHref(orgId,type)+(search?'?'+search:'');
}
export function jobDownloadPath(orgId:string,job:ExportJob):string|null{
 if(job.status!=='ready'||!uuidPattern.test(job.id)||!uuidPattern.test(orgId))return null;
 const expected='/api/v1'+reportsApi(orgId)+'/exports/'+job.id+'/download';
 return job.download_path===expected || job.download_path===expected.slice(7)?expected:null;
}
