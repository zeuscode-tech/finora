import {ExportJobView} from '@/components/report-exports';
export default async function Page({params}:{params:Promise<{orgId:string;id:string}>}){
 const {orgId,id}=await params;return <ExportJobView key={JSON.stringify([orgId,id])} orgId={orgId} id={id}/>;
}
