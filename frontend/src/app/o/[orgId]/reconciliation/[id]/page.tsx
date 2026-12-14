import { ReconciliationDetail } from '@/components/reconciliation-detail';

export default async function Page({
  params,
}: {
  params: Promise<{ orgId: string; id: string }>;
}) {
  const { orgId, id } = await params;
  return <ReconciliationDetail key={orgId + id} org={orgId} id={id} />;
}
