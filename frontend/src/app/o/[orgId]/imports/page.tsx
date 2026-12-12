import { ImportHistory } from '@/components/import-list';
export default async function Page({
  params,
}: {
  params: Promise<{ orgId: string }>;
}) {
  const { orgId } = await params;
  return <ImportHistory org={orgId} key={orgId} />;
}
