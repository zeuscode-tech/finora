import { BillingWorkspace } from '@/components/billing-workspace';
export default async function Page({params}:{params:Promise<{orgId:string}>}) {
 const {orgId}=await params;
 return <BillingWorkspace key={orgId} orgId={orgId}/>;
}
