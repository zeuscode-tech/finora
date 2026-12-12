import { FinanceDetail } from '@/components/finance-detail';
export default async function Page({ params }: { params: Promise<{ orgId: string; id: string }> }) {
  const { orgId, id } = await params;
  return <FinanceDetail key={orgId + id} org={orgId} id={id} />;
}
