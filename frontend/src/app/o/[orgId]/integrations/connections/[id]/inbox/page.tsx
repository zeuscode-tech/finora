import { BankReviewInbox } from '@/components/banking/inbox';
import { uuid } from '@/lib/banking';
export default async function Page({
  params,
  searchParams,
}: {
  params: Promise<{ orgId: string; id: string }>;
  searchParams: Promise<{ account_id?: string }>;
}) {
  const [{ orgId, id }, q] = await Promise.all([params, searchParams]);
  const raw = q.account_id;
  // Do not silently widen a malformed account filter.
  if (raw !== undefined && (typeof raw !== 'string' || !uuid.test(raw)))
    return (
      <main className="page">
        <h1>Invalid account filter</h1>
      </main>
    );
  return (
    <BankReviewInbox
      org={orgId}
      id={id}
      account={raw || ''}
      key={[orgId, id, raw].join(':')}
    />
  );
}
