import { FinanceList } from '@/components/finance-list';
export default async function Page({ params }: { params: Promise<{ orgId: string }> }) {
  const { orgId } = await params;
  return <FinanceList key={orgId} org={orgId} />;
}
