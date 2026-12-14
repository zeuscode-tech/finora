import { ObligationDetail } from '@/components/obligation-detail';
export default async function Page({
  params,
  searchParams,
}: {
  params: Promise<{ orgId: string; id: string }>;
  searchParams: Promise<Record<string, string | string[] | undefined>>;
}) {
  const { orgId, id } = await params,
    input = await searchParams;
  const q = new URLSearchParams();
  for (const k of ['as_of', 'known_at'])
    if (typeof input[k] === 'string') q.set(k, input[k]);
  return (
    <ObligationDetail
      key={orgId + id + q}
      org={orgId}
      id={id}
      cutoff={q.toString()}
    />
  );
}
