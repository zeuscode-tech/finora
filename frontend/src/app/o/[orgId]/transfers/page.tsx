import { RelationshipLinks } from '@/components/relationship-links';
export default async function Page({
  params,
}: {
  params: Promise<{ orgId: string }>;
}) {
  const { orgId } = await params;
  return <RelationshipLinks key={orgId} org={orgId} scope="transfers" />;
}
