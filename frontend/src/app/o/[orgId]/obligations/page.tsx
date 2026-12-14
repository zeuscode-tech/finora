import { ObligationRegister } from '@/components/obligation-register';
export default async function Page({
  params,
}: {
  params: Promise<{ orgId: string }>;
}) {
  const { orgId } = await params;
  return <ObligationRegister key={orgId} org={orgId} />;
}
