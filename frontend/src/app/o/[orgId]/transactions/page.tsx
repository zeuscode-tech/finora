import {TxList} from '@/components/txn-list';
export default async function Page({params,searchParams}:{params:Promise<{orgId:string}>;searchParams:Promise<{account_id?:string}>}){const [{orgId},{account_id}]=await Promise.all([params,searchParams]);return <TxList key={orgId+account_id} org={orgId} accountId={account_id}/>;}
