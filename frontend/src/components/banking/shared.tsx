'use client';
import { useCallback, useEffect, useRef, useState } from 'react';
import type { FormEvent, ReactNode } from 'react';
import Link from 'next/link';
import { api, ApiFailure } from '@/lib/api';
import type { Role } from '@/lib/accounts';
import {
  bankApi,
  bankHome,
  modes,
  pretty,
  quoted,
  rulesHref,
  type Mode,
  type Page,
} from '@/lib/banking';
import { AppShell } from '../app-shell';
import { Button } from '../ui';
import { usePrivateGet } from '../report-resource';
import './banking.css';

export type Access = { role: Role; user_id: string; state: string };
export function Shell({
  org,
  title,
  sub,
  children,
}: {
  org: string;
  title: string;
  sub: string;
  children: (access: Access) => ReactNode;
}) {
  const access = usePrivateGet<Access>(
    '/organizations/' + encodeURIComponent(org) + '/my-membership',
    30_000,
  );
  return (
    <AppShell orgId={org}>
      <main className="page finance banking">
        <header className="bank-head">
          <nav aria-label="Banking navigation">
            <Link href={bankHome(org)}>Connections</Link>
            <Link href={rulesHref(org)}>Automation rules</Link>
            <Link href={'/o/' + org + '/imports'}>Statement imports</Link>
          </nav>
          <h1>{title}</h1>
          <p>{sub}</p>
        </header>
        <Result load={access}>
          {(a) =>
            a.state === 'revoked' ? (
              <p role="alert">You no longer have access to this workspace.</p>
            ) : (
              <div
                key={org + ':' + a.user_id + ':' + a.role}
                className="bank-body"
              >
                {a.role === 'viewer' && (
                  <p className="bank-caution">
                    Read-only access. You can inspect evidence, but cannot fetch
                    or change it.
                  </p>
                )}
                {children(a)}
              </div>
            )
          }
        </Result>
      </main>
    </AppShell>
  );
}
export function errorText(e: unknown) {
  if (e instanceof ApiFailure) {
    if (e.status === 401) return 'Your session has expired. Sign in again.';
    if (e.status === 403)
      return 'Permission denied. Confirm your Finora identity or check your workspace role.';
    if (e.status === 404)
      return 'This resource is not available in this workspace.';
    if (e.status === 412)
      return 'The reviewed version has changed. Refresh and review the new evidence.';
    if (e.status === 409)
      return 'This action is blocked or the reviewed data has changed. No change is confirmed. Refresh and review the current state.';
    if (e.status === 429)
      return 'Requests are temporarily limited. Wait before trying again.';
    if (e.status >= 500)
      return 'The service is unavailable. No action is confirmed.';
    return e.detail.code
      ? 'Request rejected: ' + pretty(e.detail.code) + '.'
      : 'Check the submitted fields and try again.';
  }
  return 'The request did not complete. Check the connection and retry.';
}
export function Result<T>({
  load,
  children,
}: {
  load: {
    loading: boolean;
    error: Error | null;
    data: T | null;
    refresh: () => void;
  };
  children: (item: T) => ReactNode;
}) {
  if (load.error)
    return (
      <div className="bank-caution" role="alert">
        {errorText(load.error)}{' '}
        {load.error instanceof ApiFailure && load.error.status === 401 ? (
          <Link href="/login">Sign in</Link>
        ) : (
          <Button variant="secondary" onClick={load.refresh}>
            Try again
          </Button>
        )}
      </div>
    );
  if (!load.data) return <p role="status">Loading…</p>;
  return <>{children(load.data)}</>;
}
export function Environment({ mode }: { mode: Mode }) {
  return (
    <span className="bank-tag">{modes[mode] || 'Unknown environment'}</span>
  );
}
export function Pager<T>({
  page,
  cursor,
  go,
  label = 'results',
}: {
  page: Page<T>;
  cursor: string;
  go: (c: string) => void;
  label?: string;
}) {
  return (
    <footer className="bank-pages">
      <span>
        {page.items.length} shown · {page.total} {label}
      </span>
      {cursor && (
        <Button variant="secondary" onClick={() => go('')}>
          First page
        </Button>
      )}
      {page.next_cursor && (
        <Button variant="secondary" onClick={() => go(page.next_cursor!)}>
          Next page
        </Button>
      )}
    </footer>
  );
}
export function Facts({ values }: { values: [string, ReactNode][] }) {
  return (
    <dl className="bank-facts">
      {values.map(([l, v]) => (
        <div key={l}>
          <dt>{l}</dt>
          <dd>{v ?? 'Not reported'}</dd>
        </div>
      ))}
    </dl>
  );
}
export function useCommand() {
  const [busy, setBusy] = useState(false),
    [error, setError] = useState<Error | null>(null);
  const current = useRef<AbortController | null>(null),
    last = useRef({ fingerprint: '', key: '' });
  useEffect(
    () => () => {
      current.current?.abort();
    },
    [],
  );
  const run = useCallback(
    async <T,>(
      fingerprint: string,
      action: (key: string, signal: AbortSignal) => Promise<T>,
      done: (result: T) => void,
    ) => {
      if (current.current) return;
      const ctrl = new AbortController();
      current.current = ctrl;
      setBusy(true);
      setError(null);
      if (fingerprint !== last.current.fingerprint || !last.current.key)
        last.current = { fingerprint, key: crypto.randomUUID() };
      try {
        const result = await action(last.current.key, ctrl.signal);
        if (!ctrl.signal.aborted) {
          last.current = { fingerprint: '', key: '' };
          done(result);
        }
      } catch (e) {
        if (!ctrl.signal.aborted) setError(e instanceof Error ? e : Error());
      } finally {
        if (!ctrl.signal.aborted) {
          current.current = null;
          setBusy(false);
        }
      }
    },
    [],
  );
  return { busy, error, run };
}
export function command<T>(
  path: string,
  body: unknown,
  key: string,
  signal: AbortSignal,
  guard?: string | number,
  method = 'POST',
) {
  const headers: Record<string, string> = { 'Idempotency-Key': key };
  if (guard !== undefined) headers['If-Match'] = quoted(guard);
  return api<T>(path, { method, headers, body: JSON.stringify(body), signal });
}
export function Password() {
  return (
    <label className="field">
      Current Finora password
      <input
        className="input"
        type="password"
        aria-label="Current Finora password"
        required
        name="finora_password"
        autoComplete="current-password"
        maxLength={1024}
      />
      <small>Use your Finora password, never a bank password.</small>
    </label>
  );
}
export function takePassword(form: HTMLFormElement) {
  const node = form.elements.namedItem(
    'finora_password',
  ) as HTMLInputElement | null;
  const value = node?.value ?? '';
  if (node) node.value = '';
  return value;
}
export async function reauth(
  org: string,
  password: string,
  signal: AbortSignal,
) {
  if (!password) throw Error('No password.');
  await api(bankApi(org) + '/reauthenticate', {
    method: 'POST',
    headers: { 'Idempotency-Key': crypto.randomUUID() },
    signal,
    body: JSON.stringify({ password }),
  });
}
export function CmdError({
  error,
  refresh,
}: {
  error: Error | null;
  refresh?: () => void;
}) {
  if (!error) return null;
  return (
    <div role="alert" className="bank-caution">
      <p>
        {errorText(error)}{' '}
        {error instanceof ApiFailure && error.detail.code && (
          <small>({pretty(error.detail.code)})</small>
        )}
      </p>
      {error instanceof ApiFailure && error.status === 401 ? (
        <Link href="/login">Sign in</Link>
      ) : (
        refresh && (
          <Button onClick={refresh} type="button" variant="secondary">
            Refresh details
          </Button>
        )
      )}
    </div>
  );
}
export function values(e: FormEvent<HTMLFormElement>) {
  e.preventDefault();
  return new FormData(e.currentTarget);
}
export const txt = (data: FormData, k: string) =>
  String(data.get(k) ?? '').trim();
