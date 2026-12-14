'use client';
import { useEffect, useId, useRef, useState } from 'react';
import Link from 'next/link';
import { api } from '@/lib/api';
import type { Role, Stock } from '@/lib/accounts';
import { formatCurrencyDecimal } from '@/lib/format';
import { Alert, Button } from './ui';
export const pathFor = (org: string) => '/organizations/' + org + '/accounts';
export const hrefFor = (org: string) => '/o/' + org + '/accounts';
export const display = (m: Stock) =>
  formatCurrencyDecimal(m.amount, m.currency);
export function useRole(org: string) {
  const [role, set] = useState<Role | null>(null),
    [error, fail] = useState('');
  useEffect(() => {
    let valid = true;
    api<{ role: Role }>('/organizations/' + org + '/my-membership')
      .then((v) => {
        if (valid) set(v.role);
      })
      .catch(() => {
        if (valid) fail('You do not have access to this workspace.');
      });
    return () => {
      valid = false;
    };
  }, [org]);
  return { role, error, write: role === 'owner' || role === 'editor' };
}
export function Msg({ message }: { message: string }) {
  return message ? (
    <p role="alert" className="alert error">
      {message}
    </p>
  ) : null;
}
export function Cap({
  title,
  sub,
  children,
  org,
  back = false,
}: {
  title: string;
  sub: string;
  children?: React.ReactNode;
  org: string;
  back?: boolean;
}) {
  return (
    <header className="finance-head">
      <div>
        <div className="eyebrow">
          {back ? (
            <Link href={hrefFor(org)}>← Financial accounts</Link>
          ) : (
            'WORKSPACE / FINANCE'
          )}
        </div>
        <h1>{title}</h1>
        <p className="muted">{sub}</p>
      </div>
      <div className="actions">{children}</div>
    </header>
  );
}
export function Selector({
  label,
  value,
  onChange,
  children,
}: {
  label: string;
  value: string;
  onChange: (v: string) => void;
  children: React.ReactNode;
}) {
  const id = useId();
  return (
    <div className="field">
      <label htmlFor={id}>{label}</label>
      <select
        className="input"
        id={id}
        value={value}
        onChange={(e) => onChange(e.target.value)}
      >
        {children}
      </select>
    </div>
  );
}
export function Modal({
  title,
  onClose,
  children,
}: {
  title: string;
  onClose: () => void;
  children: React.ReactNode;
}) {
  const ref = useRef<HTMLDialogElement>(null),
    id = useId();
  useEffect(() => {
    const dialog = ref.current;
    const prior = document.activeElement as HTMLElement | null;
    dialog?.showModal();
    return () => {
      dialog?.close();
      prior?.focus();
    };
  }, []);
  return (
    <dialog
      ref={ref}
      className="finance-dialog card"
      aria-labelledby={id}
      tabIndex={-1}
      onKeyDown={(e) => {
        if (e.key !== 'Tab') return;
        const dialog = e.currentTarget;
        const controls = Array.from(
          dialog.querySelectorAll<HTMLElement>(
            'a[href],button:not(:disabled),input:not(:disabled),select:not(:disabled),textarea:not(:disabled),[tabindex="0"]',
          ),
        ).filter((el) => el.tabIndex >= 0 && el.getClientRects().length > 0);
        if (!controls.length) {
          e.preventDefault();
          dialog.focus();
          return;
        }
        const first = controls[0],
          last = controls[controls.length - 1];
        if (
          e.shiftKey &&
          (document.activeElement === first ||
            document.activeElement === dialog)
        ) {
          e.preventDefault();
          last.focus();
        } else if (!e.shiftKey && document.activeElement === last) {
          e.preventDefault();
          first.focus();
        }
      }}
      onCancel={(e) => {
        e.preventDefault();
        onClose();
      }}
    >
      <h2 id={id}>{title}</h2>
      {children}
      <Button variant="secondary" onClick={onClose}>
        Cancel
      </Button>
    </dialog>
  );
}
export function Busy() {
  return <Alert>Loading financial data…</Alert>;
}
