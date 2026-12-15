'use client';
import { useState } from 'react';
import Link from 'next/link';
import { useRouter } from 'next/navigation';
import type { Access } from './shared';
import { Environment, Facts, Pager, Result, Shell } from './shared';
import { usePrivateGet } from '../report-resource';
import { Button } from '../ui';
import {
  availableConsent,
  bankApi,
  bankConnection,
  bankInbox,
  pageQuery,
  pretty,
  type Capabilities,
  type Connection,
  type Page,
} from '@/lib/banking';
import { ConsentDialog } from './consent';
export function BankConnections({ org }: { org: string }) {
  return (
    <Shell
      org={org}
      title="Bank connections"
      sub="Bring in read-only evidence, then review what belongs in your ledger."
    >
      {(a) => <Landing org={org} access={a} />}
    </Shell>
  );
}
function Landing({ org, access }: { org: string; access: Access }) {
  const router = useRouter(),
    caps = usePrivateGet<Capabilities>(bankApi(org) + '/capabilities');
  const [cursor, next] = useState(''),
    [consent, start] = useState(false);
  const connections = usePrivateGet<Page<Connection>>(
    bankApi(org) + '/connections' + pageQuery(cursor),
  );
  return (
    <>
      <Result load={caps}>
        {(c) => (
          <section className="card bank-section bank-lead">
            <div className="bank-row">
              <h2>Read-only banking</h2>
              <Environment mode={c.mode} />
            </div>
            {!c.available || c.mode === 'disabled' ? (
              <>
                <p>
                  <strong>Bank connections are unavailable.</strong>{' '}
                  {pretty(c.reason)}. No bank account is connected by this
                  setting.
                </p>
                <p>
                  Upload a CSV or XLSX statement instead. You can inspect
                  duplicates before posting.
                </p>
              </>
            ) : (
              <p>
                {c.synthetic
                  ? 'This workspace can fetch isolated test data. No real institution is connected.'
                  : 'This workspace uses Plaid Sandbox. This is not a live banking connection.'}{' '}
                No payments, automatic postings or guarantee of coverage.
              </p>
            )}
            <div className="bank-actions">
              {availableConsent(c, access.role) && (
                <Button onClick={() => start(true)}>Connect a bank</Button>
              )}
              <Link
                className="btn btn-secondary"
                href={
                  '/o/' +
                  org +
                  '/imports' +
                  (access.role === 'viewer' ? '' : '/new')
                }
              >
                {access.role === 'viewer'
                  ? 'View statement imports'
                  : 'Import a statement'}
              </Link>
            </div>
            {consent && availableConsent(c, access.role) && (
              <ConsentDialog
                org={org}
                capability={c}
                onClose={() => start(false)}
                done={(d) => {
                  start(false);
                  router.push(bankConnection(org, d.id));
                }}
              />
            )}
          </section>
        )}
      </Result>
      <section className="card bank-section">
        <h2>Connections in this workspace</h2>
        <Result load={connections}>
          {(p) => (
            <>
              {p.items.length ? (
                <ul className="bank-list">
                  {p.items.map((x) => (
                    <li key={x.id}>
                      <div className="bank-row">
                        <div>
                          <Link href={bankConnection(org, x.id)}>
                            {x.synthetic
                              ? 'Synthetic connection'
                              : 'Plaid Sandbox connection'}{' '}
                            · {x.id.slice(0, 8)}
                          </Link>
                          <p>
                            {pretty(x.state)} · last completed fetch{' '}
                            {x.last_success_at || 'not reported'}
                          </p>
                        </div>
                        <Link href={bankInbox(org, x.id)}>Review inbox</Link>
                      </div>
                    </li>
                  ))}
                </ul>
              ) : (
                <p>No connections in this workspace.</p>
              )}
              <Pager page={p} cursor={cursor} go={next} label="connections" />
            </>
          )}
        </Result>
      </section>
      <details className="card">
        <summary>Supported accounts and alternatives</summary>
        <Facts
          values={[
            [
              'Eligible',
              'Depository test accounts in their verified native currency.',
            ],
            [
              'Not supported',
              'Credit cards, loans, investments, and unverified institutions or currencies.',
            ],
            [
              'Alternative',
              'Use statement imports or manual entry. Provider balances never establish opening stock.',
            ],
          ]}
        />
      </details>
    </>
  );
}
