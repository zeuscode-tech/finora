import { ObligationCreate } from '@/components/obligation-create';
export default async function Page({
  params,
}: {
  params: Promise<{ orgId: string }>;
}) {
  const { orgId } = await params;
  return <ObligationCreate key={orgId} org={orgId} />;
}
