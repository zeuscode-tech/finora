'use client';

import {useEffect, useState} from 'react';
import {usePathname, useRouter, useSearchParams} from 'next/navigation';
import Link from 'next/link';
import {ArrowUpRight, CircleCheck, CircleHelp, Landmark, Plus, Upload} from 'lucide-react';
import {api, ApiFailure} from '@/lib/api';
import type {Role} from '@/lib/accounts';
import {localInstant} from '@/lib/dashboard-present';
import type {ReportDocument} from '@/lib/report-wire';
import {ReportFilters} from '@/components/report-filters';
import {useReportResource} from '@/components/report-resource';
import {ReportTrend} from '@/components/report-trend';
import {BaseMovement, Commitments, Comparison, NativeCash, Operating, OperatingContributions, RecentActivity} from './panels';
import {Quality} from './quality';
import styles from './overview.module.css';

type Access = {org:string;role:Role|null;error:Error|null};

/** Current membership controls affordances, never replaces server-side authorization. */
function useAccess(org:string, attempt:number) {
  const [state,setState] = useState<Access|null>(null);
  useEffect(() => {
    let alive = true;
    let request: AbortController | null = null;
    const load = async () => {
      request?.abort();
      const current = new AbortController();
      request = current;
      try {
        const member = await api<{role:Role;state:string}>('/organizations/' + org + '/my-membership', {signal:current.signal});
        if (alive && !current.signal.aborted) setState({org,role:member.state === 'active' ? member.role : null,
          error:member.state === 'active' ? null : new ApiFailure(403, {message:'Active membership is required.'})});
      } catch(error) {
        if(alive && !current.signal.aborted) setState({org,role:null,error:error instanceof Error ? error : new Error('Membership check failed.')});
      }
    };
    const visible = () => {
      if(document.visibilityState === 'hidden'){ request?.abort(); setState(null); }
      else void load();
    };
    void load();
    const timer = window.setInterval(() => {if(document.visibilityState === 'visible') void load();}, 45_000);
    document.addEventListener('visibilitychange', visible);
    window.addEventListener('focus', visible);
    return () => {alive=false;request?.abort();window.clearInterval(timer);
      document.removeEventListener('visibilitychange', visible);window.removeEventListener('focus',visible);};
  },[org,attempt]);
  return state?.org === org ? state : null;
}

export function OverviewPending() {
  return <main className={styles.page} aria-busy="true" aria-label="Loading dashboard"><p className={styles.kicker}>Workspace overview</p>
    <h1>Loading dashboard</h1><p role="status" className={styles.sub}>Checking your access and reading scoped financial evidence…</p>
    <div className={styles.skeleton} aria-hidden="true"><span/><span/><span/></div></main>;
}

/** Keep the first native figure in reach on a phone; retain every real route and role boundary. */
function Actions({org,role,mode}: {org:string;role:Role;mode:'empty'|'primary'|'secondary'}) {
  const edit = role === 'owner' || role === 'editor';
  const root = '/o/' + org;
  if(mode === 'primary') return <nav className={styles.primary} aria-label="Primary dashboard action">
    {edit ? <Link className="btn btn-primary" href={root + '/transactions/new'}><Plus size={16} aria-hidden/>Record transaction</Link> :
      <Link className={styles.link} href={root + '/accounts'}>View financial accounts</Link>}
  </nav>;
  return <nav className={mode === 'empty' ? styles.actions : styles.tools} aria-label="Dashboard quick actions">
    {edit && (mode === 'empty' ?
      <Link className="btn btn-primary" href={root + '/accounts/new'}><Plus size={16} aria-hidden/>Add first account</Link> :
      <><Link className="btn btn-secondary" href={root + '/imports/new'}><Upload size={16} aria-hidden/>Import statement</Link>
        <Link className="btn btn-secondary" href={root + '/accounts/new'}><Landmark size={16} aria-hidden/>Add account</Link></>)}
    {(edit || mode === 'empty') && <Link className={styles.link} href={root + '/accounts'}>View financial accounts</Link>}
    <Link className={styles.link} href={root + '/obligations'}>View obligations</Link>
    <Link className={styles.link} href={root + '/reconciliation'}>Reconciliation</Link>
    <Link className={styles.link} href={root + '/exchange-rates'}>Exchange rates</Link>
  </nav>;
}

function Hero({doc,role,org,first}: {doc:ReportDocument;role:Role;org:string;first:boolean}) {
  const valid = doc.status === 'complete';
  return <header className={styles.hero}>
    <div className={styles.heroTop}><p className={styles.kicker}>Overview / {doc.scope.organization_name}</p>
      {!first && <span className={valid ? styles.good : styles.warn}>{valid ? <CircleCheck size={15} aria-hidden/> : <CircleHelp size={15} aria-hidden/>}
        {doc.status === 'unreconciled' ? 'Unreconciled' : valid ? 'Complete for scope' : 'Incomplete'}</span>}</div>
    <h1>{first ? 'Welcome to Finora' : 'Financial overview'}</h1>
    <p className={styles.lead}>{first ? 'Start with an account and its opening balance. Posted transactions will appear here when they exist.'
      : 'Recorded cash, cash-basis performance and commitments in one workspace.'}</p>
    {!first && <div className={styles.period}>
      <span>Local dates <strong>{doc.scope.from}</strong> inclusive to <strong>{doc.scope.to_exclusive}</strong> exclusive</span>
      <span>{doc.scope.timezone}</span>{doc.scope.partial_day && <span className={styles.warn}>Partial day</span>}
    </div>}
    {!first && <details className={styles.exact}><summary>Exact reporting window and data revision</summary>
      <p>From <time dateTime={doc.scope.start}>{doc.scope.start}</time> inclusive to <time dateTime={doc.scope.end_exclusive}>
        {doc.scope.end_exclusive}</time> exclusive.</p>
      <p>Known at <time dateTime={doc.scope.known_at}>{doc.scope.known_at}</time> · Revision {doc.scope.data_revision} · {doc.scope.policy}</p>
    </details>}
    <Actions org={org} role={role} mode={first ? 'empty' : 'primary'}/>
  </header>;
}

export function Dashboard({org}: {org:string}) {
  const pathname = usePathname(), router = useRouter(), params = useSearchParams();
  const [attempt,setAttempt] = useState(0);
  const search = params.toString();
  const {data, error, loading, refresh} = useReportResource(org, 'dashboard', search);
  const access = useAccess(org,attempt);
  const apply = (next:URLSearchParams) => {
    const q = next.toString();
    if(q === search) refresh();
    else router.push(pathname + (q ? '?' + q : ''),{scroll:false});
  };
  const retry = () => {setAttempt(value => value+1);refresh();};
  const failure = access?.error ?? error;
  const blocked = failure instanceof ApiFailure && [401,403,404].includes(failure.status);
  if(blocked) return <main className={styles.page}><p className={styles.kicker}>Workspace overview</p><h1>Dashboard access unavailable</h1>
    <div className={styles.panel} role="alert"><p>This workspace or report is unavailable to your current account.</p>
      <Link className={styles.link} href="/organizations">Choose an available company</Link></div></main>;
  if(failure) return <main className={styles.page}><p className={styles.kicker}>Workspace overview</p><h1>Dashboard unavailable</h1>
    <div className={styles.notice} role="alert"><p>{failure.message}</p>
      <p>Check the reporting period and account selection, then try again.</p></div>
    {!!access?.role && <ReportFilters orgId={org} kind="dashboard" doc={null} onApply={apply} currentQuery={search}/>}
    <button type="button" className="btn btn-secondary" onClick={retry}>Try again</button></main>;
  if(loading || !data || data.scope.organization_id !== org || !access?.role) return <OverviewPending/>;
  const first = data.issues.includes('NO_ACCOUNTS') && !data.scope.account_options.length;
  const noMovements = data.accounts.some(row => row.applicable_from !== null) &&
    data.accounts.every(row => row.applicable_from === null || row.count === 0);
  return <main className={styles.page} data-testid="financial-dashboard">
    <Hero doc={data} role={access.role} first={first} org={org}/>
    {first ? <>
      <section className={styles.panel} aria-labelledby="dash-onboard"><p className={styles.kicker}>First steps</p><h2 id="dash-onboard">Build your cash register</h2>
        <p className={styles.sub}>No consolidated financial results are available. No accounts have been added; no cash balances or example transactions are shown.</p>
        <p className={styles.note}>{access.role === 'viewer' ? 'Ask an Owner or Editor to add the first financial account.' : 'Choose a real account currency and opening date before recording movements.'}</p>
        {access.role === 'owner' && <Link className={styles.link} href={'/o/' + org + '/team'}>Manage team <ArrowUpRight size={14} aria-hidden/></Link>}
      </section>
      {data.obligations && data.obligations.groups.length > 0 && <Commitments doc={data} org={org}/>}
    </> : <>
      <ReportFilters orgId={org} kind="dashboard" doc={data} onApply={apply} currentQuery={search}/>
      {data.issues.includes('NO_APPLICABLE_ACCOUNT') && <p className={styles.notice} role="status">No selected account had opened in this period. Change the dates or account filter. This is not a zero cash balance.</p>}
      {noMovements && <p className={styles.notice}>No posted movements in this period. Opening stock, observations and source coverage are separate.</p>}
      <NativeCash doc={data} org={org}/>
      <Actions org={org} role={access.role} mode="secondary"/>
      <div className={styles.two}><BaseMovement doc={data}/><Operating doc={data} org={org}/></div>
      <Quality doc={data} org={org}/>
      {data.scope.comparison === 'previous' && <Comparison doc={data}/>}
      {!!data.buckets.length && <section className={styles.panel} aria-label="Cash movement trend"><p className={styles.kicker}>Period history</p>
        <ReportTrend doc={data}/></section>}
      <Commitments doc={data} org={org}/>
      <div className={styles.two}><OperatingContributions doc={data} org={org}/><RecentActivity doc={data} org={org}/></div>
      <p className={styles.footer}>Current read at {localInstant(data.scope.known_at,data.scope.timezone)}. Linked reports recheck access and facts.</p>
    </>}
  </main>;
}
