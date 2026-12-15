import { ConnectionDetail } from '@/components/banking/detail';
export default async function Page({
  params,
}: {
  params: Promise<{ orgId: string; id: string }>;
}) {
  const { orgId, id } = await params;
  return <ConnectionDetail org={orgId} id={id} key={orgId + ':' + id} />;
}
