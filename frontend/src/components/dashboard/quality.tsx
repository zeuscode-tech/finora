import Link from 'next/link';
import type {AccountRow, ReportDocument} from '@/lib/report-wire';
import {issueInfo, reportMoney} from '@/lib/report-display';
import {coverageReason, localInstant} from '@/lib/dashboard-present';
import styles from './overview.module.css';

function Review({row, org, zone}: {row: AccountRow; org: string; zone: string}) {
  const url = '/o/' + org + '/reconciliation' + (row.check ? '/' + row.check.id : '');
  return <article className={styles.checkCard}>
    <div className={styles.checkTitle}><h3>{row.name}</h3><span className={styles.currency}>{row.currency}</span></div>
    {row.applicable_from === null ? <p className={styles.note}>This account had not opened in the selected period.</p> : <>
      {!row.check ? <p className={styles.note}>No saved native check for this exact interval. A recorded balance is not an independent observation.</p> :
        <><p className={styles.note}>{row.check.stale ? 'Saved native check is stale; its difference is not a current variance.' :
          row.check.report_stale ? 'Native arithmetic and reporting evidence are separate. Report evidence has changed since this check.' :
          row.check.reviewed ? 'Saved native check was explicitly reviewed.' : 'Saved native check has not been reviewed.'}</p>
          {!row.check.stale && <p className={styles.small}>
            {row.check.variance === null ? 'No independent closing observation.' :
              'Signed native variance: ' + reportMoney(row.check.variance, row.currency, row.minor_units) + '. Not an operating expense.'}
          </p>}
        </>}
      {row.coverage_detail && <div className={styles.coverage}>
        <p>Recorded source coverage: <strong>{({
          attested: 'Attested in a saved check', partial: 'Partial', not_assessed: 'Not assessed',
        } as Record<string,string>)[row.coverage_detail.state ?? ''] ?? 'Unrecognized state'}</strong>.</p>
        {row.coverage_detail.known_at && <p>Check recorded <time dateTime={row.coverage_detail.known_at}
          title={row.coverage_detail.known_at}>{localInstant(row.coverage_detail.known_at, zone)}</time>.</p>}
        {row.coverage_detail.reviewed_at && <p>Reviewed <time dateTime={row.coverage_detail.reviewed_at}
          title={row.coverage_detail.reviewed_at}>{localInstant(row.coverage_detail.reviewed_at, zone)}</time>.</p>}
        {row.coverage_detail.period_start && row.coverage_detail.period_end && <p>
          Coverage window: {localInstant(row.coverage_detail.period_start, zone)} inclusive
          {' to '}{localInstant(row.coverage_detail.period_end, zone)} exclusive.</p>}
        {typeof row.coverage_detail.gap_count === 'number' ? <p>
          {row.coverage_detail.gap_count} recorded gap{row.coverage_detail.gap_count === 1 ? '' : 's'}
          {row.coverage_detail.gaps?.length && row.coverage_detail.gap_count > row.coverage_detail.gaps.length
            ? ' (showing first ' + row.coverage_detail.gaps.length + ')' : ''}.
        </p> : <p>Gap count unknown; no saved coverage assessment.</p>}
        {row.coverage_detail.reason_codes.length > 0 && <ul aria-label="Recorded coverage reasons">{row.coverage_detail.reason_codes.map(code => {
          const [label,target] = coverageReason(code);
          return <li key={code}>{target ? <Link className={styles.link} href={target === 'check' ? url : '/o/' + org + '/imports'}>{label}</Link> : label}
            {' '}<code className={styles.issueCode}>{code}</code></li>;
        })}</ul>}
        {!!row.coverage_detail.gaps?.length && <ul>{row.coverage_detail.gaps.map(gap =>
          <li key={gap.period_start + gap.period_end}>
            <time dateTime={gap.period_start} title={gap.period_start}>{localInstant(gap.period_start, zone)}</time>
            {' to '}<time dateTime={gap.period_end} title={gap.period_end}>{localInstant(gap.period_end, zone)}</time> exclusive
          </li>)}</ul>}
      </div>}
      {!!Object.keys(row.affected_postings ?? {}).length && <ul className={styles.compactList}>
        {Object.entries(row.affected_postings ?? {}).map(([code,count]) => <li key={code}>
          {issueInfo(code,org).label}: {count} affected posting{count === 1 ? '' : 's'}</li>)}
      </ul>}
      <Link className={styles.link} href={url}>{row.check ? 'Inspect saved check' : 'Inspect reconciliation'}</Link>
    </>}
  </article>;
}

export function Quality({doc,org}: {doc: ReportDocument;org:string}) {
  const unresolved = doc.issues.length > 0 || doc.status !== 'complete';
  return <section className={styles.panel} aria-labelledby="dash-quality" data-testid="dashboard-quality">
    <div className={styles.panelHeading}><div><p className={styles.kicker}>Evidence</p><h2 id="dash-quality">Data quality</h2></div>
      <span className={unresolved ? styles.warn : styles.good}>
        {unresolved ? doc.status === 'unreconciled' ? 'Unreconciled' : 'Incomplete' : 'Complete for scope'}
      </span>
    </div>
    <p className={styles.sub}>{doc.status === 'unreconciled'
      ? 'A recorded closing balance differs from its observation. No adjustment is posted.'
      : unresolved ? 'Known amounts are still visible. Resolve the evidence below before treating the result as final.'
      : 'The selected scope is reviewed with no outstanding reporting issues. This is not a claim about other dates or accounts.'}</p>
    {doc.issues.length > 0 && <ul className={styles.issues}>
      {doc.issues.map(code => {
        const issue = issueInfo(code, org);
        return <li key={code}>{issue.href ? <Link className={styles.link} href={issue.href}>{issue.label}</Link> : <strong>{issue.label}</strong>}
          <span className={styles.issueCode}>{code}</span></li>;
      })}
    </ul>}
    {!!doc.accounts.length && <details className={styles.disclosure}><summary>Account checks and source gaps ({doc.accounts.length})</summary>
      <div className={styles.checkGrid}>{doc.accounts.map(row =>
        <Review key={row.account_id} row={row} org={org} zone={doc.scope.timezone}/>)}</div>
    </details>}
  </section>;
}
