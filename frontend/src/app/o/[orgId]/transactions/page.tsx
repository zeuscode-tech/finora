import { TxList } from '@/components/txn-list';
export default async function Page({ params }: { params: Promise<{ orgId: string }> }) {
  const p = await params;
  return <TxList key={p.orgId} org={p.orgId} />;
}
