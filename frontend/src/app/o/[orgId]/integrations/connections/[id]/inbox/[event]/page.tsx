import { BankSourceEvidence } from '@/components/banking/inbox';
export default async function Page({
  params,
}: {
  params: Promise<{ orgId: string; id: string; event: string }>;
}) {
  const { orgId, id, event } = await params;
  return (
    <BankSourceEvidence
      org={orgId}
      id={id}
      event={event}
      key={orgId + ':' + id + ':' + event}
    />
  );
}
