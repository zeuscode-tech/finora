import { LoanRegister } from '@/components/relationship-loans';
export default async function Page({
  params,
}: {
  params: Promise<{ orgId: string }>;
}) {
  const { orgId } = await params;
  return <LoanRegister key={orgId} org={orgId} />;
}
