import { Reconciliation } from '@/components/reconciliation-register';

export default async function Page({
  params,
  searchParams,
}: {
  params: Promise<{ orgId: string }>;
  searchParams: Promise<Record<string, string | string[] | undefined>>;
}) {
  const [{ orgId }, q] = await Promise.all([params, searchParams]);
  const field = (name: string) => (typeof q[name] === 'string' ? q[name] : '');
  const scope = {
    account_id: field('account_id'),
    period_start: field('from'),
    period_end: field('to_exclusive'),
  };
  return (
    <Reconciliation
      key={JSON.stringify([orgId, scope, q.new])}
      org={orgId}
      initial={scope}
      create={q.new === '1'}
    />
  );
}
