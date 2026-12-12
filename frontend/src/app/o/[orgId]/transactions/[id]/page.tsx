import { TxDetail } from '@/components/txn-detail';
export default async function Page({ params }: { params: Promise<{ orgId: string; id: string }> }) {
  const p = await params;
  return <TxDetail key={p.orgId + p.id} org={p.orgId} id={p.id} />;
}
