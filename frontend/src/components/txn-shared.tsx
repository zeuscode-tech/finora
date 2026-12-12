'use client';
import { useEffect, useReducer, useRef, useState } from 'react';
import { api } from '@/lib/api';
import { allPages } from '@/lib/transactions';
export function useResource<T>(url: string, all = false) {
  const [nonce, reload] = useReducer((i: number) => i + 1, 0);
  const [result, set] = useState<{
    url: string;
    nonce: number;
    data: T | null;
    err: string;
  } | null>(null);
  useEffect(() => {
    let live = true;
    (all ? (allPages(url) as Promise<T>) : api<T>(url))
      .then((data) => {
        if (live) set({ url, nonce, data, err: '' });
      })
      .catch((e) => {
        if (live) set({ url, nonce, data: null, err: e.message });
      });
    return () => {
      live = false;
    };
  }, [url, nonce, all]);
  const current = result?.url === url && result?.nonce === nonce ? result : null;
  return { data: current?.data ?? null, err: current?.err ?? '', reload };
}
export function useMutation() {
  const [busy, set] = useState(false),
    [err, fail] = useState(''),
    lock = useRef(false),
    last = useRef({ fingerprint: '', key: '' });
  const run = async (payload: unknown, fn: (key: string) => Promise<void>) => {
    if (lock.current) return;
    lock.current = true;
    set(true);
    fail('');
    const fingerprint = JSON.stringify(payload);
    if (fingerprint !== last.current.fingerprint)
      last.current = { fingerprint, key: crypto.randomUUID() };
    try {
      await fn(last.current.key);
      last.current = { fingerprint: '', key: '' };
    } catch (e) {
      fail(e instanceof Error ? e.message : 'Unable to complete this request.');
    } finally {
      lock.current = false;
      set(false);
    }
  };
  return { busy, err, run };
}
