import { ImportNew } from '@/components/import-list';
export default async function Page({
  params,
  searchParams,
}: {
  params: Promise<{ orgId: string }>;
  searchParams: Promise<{ account_id?: string }>;
}) {
  const [{ orgId }, q] = await Promise.all([params, searchParams]);
  return <ImportNew org={orgId} initial={q.account_id} key={orgId} />;
}
