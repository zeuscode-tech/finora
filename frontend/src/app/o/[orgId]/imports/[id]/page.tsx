import { ImportDetail } from '@/components/import-detail';
export default async function Page({
  params,
}: {
  params: Promise<{ orgId: string; id: string }>;
}) {
  const { orgId, id } = await params;
  return <ImportDetail org={orgId} id={id} key={orgId + id} />;
}
