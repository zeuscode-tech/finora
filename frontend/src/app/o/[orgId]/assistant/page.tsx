import { AssistantWorkspace } from "@/components/assistant/workspace";
export default async function Page({
  params,
}: {
  params: Promise<{ orgId: string }>;
}) {
  const { orgId } = await params;
  return <AssistantWorkspace key={orgId} org={orgId} />;
}
