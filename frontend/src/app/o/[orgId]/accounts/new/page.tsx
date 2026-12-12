import { FinanceCreate } from '@/components/finance-create';
export default async function Page({ params }: { params: Promise<{ orgId: string }> }) {
  const { orgId } = await params;
  return <FinanceCreate key={orgId} org={orgId} />;
}
