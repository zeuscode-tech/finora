import { AutomationRules } from '@/components/banking/rules';
export default async function Page({
  params,
}: {
  params: Promise<{ orgId: string }>;
}) {
  const { orgId } = await params;
  return <AutomationRules org={orgId} key={orgId} />;
}
