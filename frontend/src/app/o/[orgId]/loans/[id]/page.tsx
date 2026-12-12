import { LoanView } from '@/components/relationship-loans';
export default async function Page({
  params,
}: {
  params: Promise<{ orgId: string; id: string }>;
}) {
  const { orgId, id } = await params;
  return <LoanView key={orgId + id} org={orgId} id={id} />;
}
