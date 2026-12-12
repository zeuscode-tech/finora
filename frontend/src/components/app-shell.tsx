'use client';
import {useEffect,useState} from 'react';
import {usePathname,useRouter} from 'next/navigation';
import Link from 'next/link';
import {Building2,ChartNoAxesCombined,Users,Settings,ScrollText,LogOut,Menu,Landmark,List,Tags,ArrowLeftRight,Undo2,HandCoins,Coins,Upload} from 'lucide-react';
import {api,Organization,post} from '@/lib/api';
export function AppShell({children,orgId}:{children:React.ReactNode;orgId?:string}){
 const router=useRouter(),path=usePathname(),[orgs,setOrgs]=useState<Organization[]>([]),[mobile,setMobile]=useState(false),[role,setRole]=useState<'owner'|'editor'|'viewer'|null>(null);
 useEffect(()=>{api<{items:Organization[]}>('/organizations').then(p=>setOrgs(p.items)).catch(()=>router.replace('/login'))},[router]);
 useEffect(()=>{if(orgId)api<{role:'owner'|'editor'|'viewer'}>(`/organizations/${orgId}/my-membership`).then(m=>setRole(m.role)).catch(()=>router.replace('/organizations'))},[orgId,router]);
 const current=orgs.find(o=>o.id===orgId);
 const nav=[['Overview',`/o/${orgId}/overview`,ChartNoAxesCombined],['Accounts',`/o/${orgId}/accounts`,Landmark],['Imports',`/o/${orgId}/imports`,Upload],['Transactions',`/o/${orgId}/transactions`,List],['Categories',`/o/${orgId}/categories`,Tags],['Transfers',`/o/${orgId}/transfers`,ArrowLeftRight],['Refunds',`/o/${orgId}/refunds`,Undo2],['Loans',`/o/${orgId}/loans`,HandCoins],['Exchange rates',`/o/${orgId}/exchange-rates`,Coins],['Team',`/o/${orgId}/team`,Users],['Audit log',`/o/${orgId}/audit`,ScrollText],['Settings',`/o/${orgId}/settings`,Settings]] as const;
 const links=<><Link className="navlink" href="/organizations"><Building2 size={18}/> All organizations</Link>{orgId&&<div className="navgroup"><h2>Workspace</h2>{nav.filter(([label])=>current?.id&& ((label==='Imports'||label==='Overview'||label==='Accounts'||label==='Transactions'||label==='Categories'||label==='Transfers'||label==='Refunds'||label==='Loans'||label==='Exchange rates')||role==='owner')).map(([label,url,Icon])=><Link key={label} className={`navlink ${(path===url||path.startsWith(url+'/'))?'active':''}`} href={url}><Icon size={18}/>{label}</Link>)}</div>}</>;
 return <div className="shell"><aside className="sidebar"><Link className="brand" href="/organizations">◇ Finora</Link>{orgId&&<select aria-label="Switch organization" className="input" value={orgId} onChange={e=>router.push(`/o/${e.target.value}/overview`)}>{orgs.map(o=><option key={o.id} value={o.id}>{o.name}</option>)}</select>}{links}<button className="btn btn-secondary" onClick={async()=>{await post('/auth/logout',{});router.replace('/login')}}><LogOut size={16}/> Log out</button></aside><div className="main"><nav className="mobile-nav"><button aria-label="Toggle menu" className="btn btn-secondary" onClick={()=>setMobile(!mobile)}><Menu size={18}/></button><Link className="brand" href="/organizations">◇ Finora</Link></nav>{mobile&&<nav className="mobile-nav">{links}</nav>}{children}</div></div>
}
