import { BankConnections } from '@/components/banking/connections';
export default async function Page({
  params,
}: {
  params: Promise<{ orgId: string }>;
}) {
  const { orgId } = await params;
  return <BankConnections org={orgId} key={orgId} />;
}
