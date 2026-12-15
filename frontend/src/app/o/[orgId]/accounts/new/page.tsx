import {uuid} from '@/lib/banking';
import { FinanceCreate } from '@/components/finance-create';
export default async function Page({ params,searchParams }: { params: Promise<{ orgId: string }>;searchParams:Promise<{from_connection?:string}> }) {
  const { orgId } = await params;
  const from=(await searchParams).from_connection; const valid=typeof from==='string'&&uuid.test(from)?from:undefined;
  return <FinanceCreate key={orgId+':'+(valid||'')} org={orgId} fromConnection={valid} />;
}
