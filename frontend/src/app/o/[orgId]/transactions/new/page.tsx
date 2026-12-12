import { TxCreate } from '@/components/txn-create';
export default async function Page({ params }: { params: Promise<{ orgId: string }> }) {
  const p = await params;
  return <TxCreate key={p.orgId} org={p.orgId} />;
}
