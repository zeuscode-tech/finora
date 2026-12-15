import Link from 'next/link';
import type {Commitment, ReportDocument} from '@/lib/report-wire';
import {sourceEffective} from '@/lib/banking';
import {marginText, reportMoney} from '@/lib/report-display';
import {dashboardReportUrl, localInstant, operatingLabel} from '@/lib/dashboard-present';
import styles from './overview.module.css';

type Props = {doc: ReportDocument; org: string};
type Datum = {label: string; value: string};

function Metrics({items}: {items: Datum[]}) {
  return <dl className={styles.metrics}>{items.map(({label, value}) =>
    <div key={label}><dt>{label}</dt><dd>{value}</dd></div>)}</dl>;
}

function TableFrame({children, label}: {children: React.ReactNode; label: string}) {
  return <div className={styles.tableFrame} role="region" aria-label={label} tabIndex={0}>{children}</div>;
}

export function NativeCash({doc, org}: Props) {
  const currencies = Object.entries(doc.native).sort(([a], [b]) => a.localeCompare(b));
  const group = ([code, row]: typeof currencies[number]) =>
    <div key={code} className={styles.cashRow} data-currency={code}>
      <div className={styles.cashHead}><span className={styles.currency}>{code}</span>
        <div><span className={styles.label}>Recorded closing</span>
          <strong className={styles.amount} data-metric="native-closing">{reportMoney(row.closing, code, row.minor_units)}</strong></div>
        <span className={styles.meta}>{row.reconciliation_complete ? 'Native check reviewed' : 'Native check incomplete'}</span>
      </div>
      <Metrics items={[
        ['Opening', row.opening], ['Stock entered', row.stock_entered], ['Gross inflows', row.inflows],
        ['Gross outflows', row.outflows], ['Net movement', row.net],
      ].map(([label, amount]) => ({label: label as string, value: reportMoney(amount, code, row.minor_units)}))}/>
    </div>;
  return <section aria-labelledby="dash-cash" className={styles.panel}>
    <div className={styles.panelHeading}><div><p className={styles.kicker}>Cash position</p><h2 id="dash-cash">Native cash balances</h2></div>
      <Link className={styles.link} href={dashboardReportUrl(org, 'cash-flow', doc.query, doc.scope.as_of)}>Open cash-flow report</Link></div>
    <p className={styles.sub}>By currency. Closing includes opening stock and stock entered, not just this period’s movements.</p>
    {currencies.length > 0 ? <div>{currencies.slice(0, 2).map(group)}
      {currencies.length > 2 && <details className={styles.disclosure}>
        <summary>Show {currencies.length - 2} more currencies</summary>{currencies.slice(2).map(group)}
      </details>}</div> : <p className={styles.notice}>No applicable native currency balances for this period.</p>}
    {doc.accounts.length > 0 && <details className={styles.disclosure}><summary>Balances by account ({doc.accounts.length})</summary>
      <TableFrame label="Native account balances"><table><thead><tr>
        <th scope="col">Account</th><th scope="col">Opening</th><th scope="col">Stock entered</th>
        <th scope="col">In</th><th scope="col">Out</th><th scope="col">Net</th><th scope="col">Closing</th>
      </tr></thead><tbody>{doc.accounts.map(row => <tr key={row.account_id}>
        <th scope="row"><Link className={styles.link} href={'/o/' + org + '/accounts/' + row.account_id}>{row.name}</Link>
          <span className={styles.cellMeta}>{row.currency} · {row.state}</span></th>
        {row.applicable_from === null ? <td colSpan={6}>Not yet open in this period</td> :
          [row.opening, row.stock_entered, row.inflows, row.outflows, row.net, row.closing]
            .map((amount, index) => <td key={index}>{reportMoney(amount, row.currency, row.minor_units)}</td>)}
      </tr>)}</tbody></table></TableFrame></details>}
  </section>;
}

export function BaseMovement({doc}: {doc: ReportDocument}) {
  const cash = doc.base_flow;
  const currency = doc.scope.base_currency;
  const units = doc.scope.base_minor_units;
  return <section aria-labelledby="dash-flow" className={styles.panel}>
    <p className={styles.kicker}>Posting values · {currency}</p><h2 id="dash-flow">Base-valued cash movement</h2>
    <p className={styles.sub}>Frozen historical flow values. These are not converted cash balances.</p>
    {cash ? <>
      <p className={styles.meta}>{doc.status !== 'complete' ? 'Known subtotal · ' : ''}{cash.known_count} valued
        {' · '}{cash.missing_count} missing valuation{cash.missing_count === 1 ? '' : 's'}</p>
      <Metrics items={[
        {label: 'Gross inflows', value: reportMoney(cash.inflows, currency, units)},
        {label: 'Gross outflows', value: reportMoney(cash.outflows, currency, units)},
        {label: 'Net movement', value: reportMoney(cash.net, currency, units)},
      ]}/>
      {cash.missing_count > 0 && <p className={styles.note}>Missing values are excluded from known subtotals, not counted as zero.</p>}
    </> : <p className={styles.notice}>No applicable base-valued flows in this scope.</p>}
  </section>;
}

export function Operating({doc, org}: Props) {
  const operating = doc.base_flow?.operating_known;
  const currency = doc.scope.base_currency;
  const units = doc.scope.base_minor_units;
  const complete = Boolean(operating?.complete && doc.status === 'complete');
  const margin = doc.base_flow ? marginText(doc.base_flow, doc.status) : 'Not available';
  return <section aria-labelledby="dash-operating" className={styles.panel}>
    <p className={styles.kicker}>Management reporting · {currency}</p><h2 id="dash-operating">Cash-basis operating result</h2>
    <p className={styles.sub}>{complete ? 'Complete for this scope.' : 'Known subtotal only; a final result has not been established.'}</p>
    {operating ? <>
      <Metrics items={[
        {label: 'Operating revenue', value: reportMoney(operating.revenue, currency, units)},
        {label: 'Operating expense', value: reportMoney(operating.expense, currency, units)},
        {label: complete ? 'Operating surplus' : 'Known operating surplus', value: reportMoney(operating.surplus, currency, units)},
        {label: 'Margin', value: margin},
      ]}/>
      {margin === 'Not available' && <p className={styles.note}>A margin requires a complete reviewed scope and positive operating revenue.</p>}
    </> : <p className={styles.notice}>No applicable operating amounts in this scope.</p>}
    <Link className={styles.link} href={dashboardReportUrl(org, 'operating-result', doc.query, doc.scope.as_of)}>Open operating-result report</Link>
  </section>;
}

export function Commitments({doc, org}: Props) {
  const values = doc.obligations;
  // Earlier historical documents may not have a nearest-due preview. Never
  // relabel the unranked register sample as the next obligations.
  const upcoming = (values as (typeof values & {upcoming?:Commitment[]}))?.upcoming;
  return <section aria-labelledby="dash-commit" className={styles.panel}>
    <div className={styles.panelHeading}><div><p className={styles.kicker}>Organization-wide</p><h2 id="dash-commit">Commitments</h2></div>
      <Link className={styles.link} href={dashboardReportUrl(org, 'obligations', {}, values?.as_of ?? doc.scope.as_of)}>View obligation aging</Link></div>
    <p className={styles.sub}>As of {values?.as_of ?? doc.scope.as_of} in {doc.scope.timezone}. Obligations are not cash and do not follow the cash-account filter.</p>
    {!values ? <p className={styles.notice}>Commitment information unavailable.</p> :
      values.groups.length ? <TableFrame label="Organization-wide receivables and payables"><table><thead><tr>
        <th scope="col">Direction</th><th scope="col">Currency</th><th scope="col">Outstanding</th>
        <th scope="col">Overdue</th><th scope="col">Due today or within 30 days</th>
      </tr></thead><tbody>{values.groups.map(row => <tr key={row.direction + row.currency}>
        <th scope="row">{row.direction === 'receivable' ? 'Receivables' : 'Payables'}</th>
        <td>{row.currency}</td><td>{reportMoney(row.outstanding_amount, row.currency, row.minor_units)}</td>
        <td>{reportMoney(row.overdue_amount, row.currency, row.minor_units)}</td>
        <td>{reportMoney(row.upcoming_amount, row.currency, row.minor_units)}</td>
      </tr>)}</tbody></table></TableFrame> : <p className={styles.notice}>No commitments recorded as of this date.</p>}
    {!!upcoming?.length && <details className={styles.disclosure}><summary>Next due commitments ({upcoming.length})</summary>
      <p className={styles.note}>Up to ten open commitments due on the as-of date or within the following 30 days, nearest first. Amounts are outstanding, not cash.</p>
      <ol className={styles.activity}>{upcoming.map(item => <li key={item.id}><div>
        <Link className={styles.link} href={'/o/' + org + '/obligations/' + item.id}>{item.counterparty || 'View commitment'}</Link>
        <span className={styles.cellMeta}>{item.direction === 'receivable' ? 'Receivable' : 'Payable'} · due {item.due_on}</span>
      </div><span className={styles.number}>{reportMoney(item.outstanding_amount, item.currency, item.minor_units)}</span></li>)}</ol>
    </details>}
  </section>;
}

export function OperatingContributions({doc, org}: Props) {
  const rows = doc.categories.filter(row => row.group === doc.scope.display && operatingLabel(row.kind));
  return <section aria-labelledby="dash-contributions" className={styles.panel}>
    <p className={styles.kicker}>Classification</p><h2 id="dash-contributions">Operating contributions</h2>
    <p className={styles.sub}>Signed category contributions from resolved operating components, including linked refunds.</p>
    {rows.length > 0 ? <details className={styles.disclosure}><summary>Category breakdown ({rows.length} rows)</summary>
      <TableFrame label="Operating category contributions"><table><thead><tr>
        <th scope="col">Category</th><th scope="col">Component</th><th scope="col">Known contribution</th><th scope="col">Missing</th>
      </tr></thead><tbody>{rows.slice(0, 8).map((row, index) => <tr key={index}>
        <th scope="row">{row.name ?? 'No category assigned'}</th><td>{operatingLabel(row.kind)}</td>
        <td>{reportMoney(row.signed_amount, row.currency, row.minor_units)}</td><td>{row.missing_count}</td>
      </tr>)}</tbody></table></TableFrame>
      {rows.length > 8 && <p className={styles.note}>Showing 8 of {rows.length} rows. The operating-result report contains the full breakdown.</p>}
    </details> : <p className={styles.notice}>No resolved operating category contributions for this display scope.</p>}
    <Link className={styles.link} href={dashboardReportUrl(org, 'operating-result', doc.query, doc.scope.as_of)}>Inspect operating breakdown</Link>
  </section>;
}

export function RecentActivity({doc, org}: Props) {
  return <section aria-labelledby="dash-activity" className={styles.panel}>
    <div className={styles.panelHeading}><div><p className={styles.kicker}>Recorded movements</p><h2 id="dash-activity">Latest activity</h2></div>
      <Link className={styles.link} href={'/o/' + org + '/transactions'}>View transactions</Link></div>
    {doc.activity.length ? <ol className={styles.activity}>{doc.activity.map(tx => {
      const account = doc.accounts.find(a => a.account_id === tx.account_id);
      return <li key={tx.transaction_id}><div>
        <Link className={styles.link} href={'/o/' + org + '/transactions/' + tx.transaction_id}>{account?.name ?? 'View transaction'}</Link>
        <span className={styles.cellMeta}>{tx.source_type.startsWith('provider')?<span>{sourceEffective(tx.effective_at,tx.provider_lineage,tx.source_type)}</span>:<time dateTime={tx.effective_at} title={tx.effective_at}>{localInstant(tx.effective_at, doc.scope.timezone)}</time>} · {tx.source_type}</span>
      </div><span className={styles.number}>{account ? reportMoney(tx.native_amount, tx.currency, account.minor_units) : tx.currency + ' ' + tx.native_amount}</span></li>;
    })}</ol> : <p className={styles.notice}>No recorded transactions in this period.</p>}
  </section>;
}

export function Comparison({doc}: {doc:ReportDocument}) {
  const prior = doc.comparison, code = doc.scope.base_currency, units = doc.scope.base_minor_units;
  const labels:Record<string,string> = {net:'Net cash movement',revenue:'Operating revenue',expense:'Operating expense',surplus:'Operating surplus'};
  return <section className={styles.panel} aria-labelledby="dash-compare">
    <p className={styles.kicker}>Previous period</p><h2 id="dash-compare">Period comparison</h2>
    {!prior ? <p className={styles.notice}>No compatible prior period in this scope.</p> : <>
      <p className={styles.sub}>{prior.from} inclusive to {prior.to_exclusive} exclusive, {doc.scope.timezone}.
        {' '}Prior period: <strong>{prior.status}</strong>. Current period: <strong>{doc.status}</strong>.</p>
      {(doc.status !== 'complete' || prior.status !== 'complete') && <p className={styles.note}>
        The two periods cannot be presented as a definitive trend. Compare their recorded evidence and known values separately.
      </p>}
      {prior.issues.length > 0 && <p className={styles.note}>Prior-period issues: {prior.issues.join(', ')}.</p>}
      <details className={styles.disclosure}><summary>Comparison amounts and actual scope</summary>
        <p className={styles.note}>From {prior.start} inclusive to {prior.end_exclusive} exclusive.</p>
        {Object.keys(prior.native).length > 0 && <TableFrame label="Prior native flow by currency"><table><thead><tr>
          <th scope="col">Native currency</th><th scope="col">Prior inflows</th><th scope="col">Prior outflows</th><th scope="col">Prior net</th>
        </tr></thead><tbody>{Object.entries(prior.native).map(([currency,flow]) => <tr key={currency}>
          <th scope="row">{currency}</th><td>{reportMoney(flow.inflows,currency,flow.minor_units)}</td>
          <td>{reportMoney(flow.outflows,currency,flow.minor_units)}</td><td>{reportMoney(flow.net,currency,flow.minor_units)}</td>
        </tr>)}</tbody></table></TableFrame>}
        {Object.entries(prior.delta).length > 0 && <TableFrame label="Comparable base flow deltas"><table><thead><tr>
          <th scope="col">Base flow metric</th><th scope="col">Change ({code})</th><th scope="col">Percent change</th><th scope="col">Comparability</th>
        </tr></thead><tbody>{Object.entries(prior.delta).map(([key,change]) => {
          const comparable=doc.status === 'complete' && prior.status === 'complete' && !change.reason;
          return <tr key={key}><th scope="row">{labels[key] ?? key}</th>
            <td>{comparable ? reportMoney(change.amount,code,units) : '—'}</td>
            <td>{comparable && change.percent !== null ? change.percent + '%' : '—'}</td>
            <td>{change.reason ?? (comparable ? 'Compatible scope' : 'Incomplete scope')}</td></tr>;
        })}</tbody></table></TableFrame>}
      </details>
    </>}
  </section>;
}
