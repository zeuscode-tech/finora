import {Suspense} from 'react';
import {AppShell} from '@/components/app-shell';
import {Dashboard, OverviewPending} from '@/components/dashboard/overview';

export default async function Page({params}: {params:Promise<{orgId:string}>}) {
  const {orgId} = await params;
  return <AppShell orgId={orgId}>
    <Suspense fallback={<OverviewPending/>}><Dashboard key={orgId} org={orgId}/></Suspense>
  </AppShell>;
}
