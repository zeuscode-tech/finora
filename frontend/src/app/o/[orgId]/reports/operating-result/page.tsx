import {ReportPage} from '@/components/report-page';
export default async function Page({params,searchParams}:{params:Promise<{orgId:string}>;searchParams:Promise<Record<string,string|string[]|undefined>>}){
 const [{orgId},raw]=await Promise.all([params,searchParams]);
 const q=new URLSearchParams();for(const [k,v] of Object.entries(raw))if(v!==undefined)for(const value of ([] as string[]).concat(v))q.append(k,value);
 const search=q.toString();return <ReportPage key={JSON.stringify([orgId,search])} orgId={orgId} kind="operating-result" search={search}/>;
}
