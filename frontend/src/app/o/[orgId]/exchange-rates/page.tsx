import { FxRegister } from '@/components/fx-register';
export default async function Page({
  params,
}: {
  params: Promise<{ orgId: string }>;
}) {
  const { orgId } = await params;
  return <FxRegister key={orgId} org={orgId} />;
}
