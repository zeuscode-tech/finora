import { TxCategories } from '@/components/txn-categories';
export default async function Page({ params }: { params: Promise<{ orgId: string }> }) {
  const p = await params;
  return <TxCategories key={p.orgId} org={p.orgId} />;
}
