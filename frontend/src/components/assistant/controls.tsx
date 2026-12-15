"use client";
import {
  useCallback,
  useEffect,
  useId,
  useRef,
  useState,
  type ReactNode,
} from "react";
import { api, ApiFailure } from "@/lib/api";
import { Button } from "../ui";
import { usePrivateGet } from "../report-resource";
import {
  failureMessage,
  human,
  isFutureExpiry,
  validId,
} from "@/lib/assistant";
import type { List } from "@/lib/accounts";
export function Dialog({
  title,
  onClose,
  children,
}: {
  title: string;
  onClose: () => void;
  children: ReactNode;
}) {
  const ref = useRef<HTMLDialogElement>(null),
    id = useId();
  useEffect(() => {
    const prev = document.activeElement as HTMLElement | null;
    const el = ref.current;
    el?.showModal();
    return () => {
      el?.close();
      if (prev?.isConnected) prev.focus();
    };
  }, []);
  return (
    <dialog
      ref={ref}
      aria-labelledby={id}
      className="as-dialog"
      onCancel={(e) => {
        e.preventDefault();
        onClose();
      }}
    >
      <header>
        <h2 id={id}>{title}</h2>
        <button type="button" className="as-quiet" onClick={onClose}>
          Close
        </button>
      </header>
      {children}
    </dialog>
  );
}
export function ReadProblem({
  error,
  retry,
}: {
  error: unknown;
  retry?: () => void;
}) {
  const f = error instanceof ApiFailure ? error : null;
  return (
    <div role="alert" className="as-warn">
      <p>{failureMessage(f?.status ?? 0, f?.detail.code)}</p>
      {f?.status === 401 ? (
        <a href="/login">Sign in</a>
      ) : (
        retry && (
          <button type="button" className="as-quiet" onClick={retry}>
            Try again
          </button>
        )
      )}
    </div>
  );
}
/** Separate keys for each phase. A lost response retries the identical operation, never a new job. */
export function useCommand() {
  const pending = useRef<AbortController | null>(null),
    saved = useRef({ signature: "", keys: [] as string[] });
  const [busy, setBusy] = useState(false),
    [error, setError] = useState<Error | null>(null);
  useEffect(
    () => () => {
      pending.current?.abort();
    },
    [],
  );
  const clear = useCallback(() => setError(null), []);
  async function run<T>(
    signature: string,
    fn: (keys: string[], signal: AbortSignal) => Promise<T>,
    done: (v: T) => void,
  ) {
    if (pending.current) return;
    const ctrl = new AbortController();
    pending.current = ctrl;
    setBusy(true);
    setError(null);
    if (saved.current.signature !== signature)
      saved.current = {
        signature,
        keys: [crypto.randomUUID(), crypto.randomUUID()],
      };
    try {
      const value = await fn(saved.current.keys, ctrl.signal);
      if (!ctrl.signal.aborted) {
        saved.current = { signature: "", keys: [] };
        done(value);
      }
    } catch (e) {
      if (!ctrl.signal.aborted) setError(e instanceof Error ? e : Error());
    } finally {
      if (!ctrl.signal.aborted) {
        pending.current = null;
        setBusy(false);
      }
    }
  }
  return { busy, error, run, clear };
}
export function mutation<T>(
  path: string,
  method: "POST" | "DELETE",
  body: unknown,
  key: string,
  signal: AbortSignal,
  version?: number,
) {
  const headers: Record<string, string> = { "Idempotency-Key": key };
  if (version !== undefined) headers["If-Match"] = '"' + String(version) + '"';
  return api<T>(path, {
    method,
    headers,
    signal,
    ...(method === "DELETE" ? {} : { body: JSON.stringify(body) }),
  });
}
export function useUntil(expiresAt: string | undefined) {
  const [cutoff, setCutoff] = useState<string | null>(null);
  useEffect(() => {
    if (!expiresAt) return;
    const left = Date.parse(expiresAt) - Date.now();
    if (!Number.isFinite(left) || left <= 0) return;
    const timer = window.setTimeout(
      () => setCutoff(expiresAt),
      Math.min(left + 1, 2147483647),
    );
    return () => window.clearTimeout(timer);
  }, [expiresAt]);
  return !!expiresAt && expiresAt !== cutoff && isFutureExpiry(expiresAt);
}
export function Codes({ codes }: { codes: string[] | undefined }) {
  return codes?.length ? (
    <ul className="as-codes" aria-label="Evidence limitations">
      {codes.map((code, i) => (
        <li key={i}>{human(code)}</li>
      ))}
    </ul>
  ) : null;
}
export function AccountPicker({
  org,
  ids,
  onChange,
}: {
  org: string;
  ids: string[];
  onChange: (ids: string[]) => void;
}) {
  const [cursor, setCursor] = useState<string | null>(null),
    [draft, setDraft] = useState(""),
    [term, setTerm] = useState("");
  const q = new URLSearchParams({ limit: "25" });
  if (cursor) q.set("cursor", cursor);
  if (term) q.set("q", term);
  const result = usePrivateGet<List>(
    "/organizations/" + encodeURIComponent(org) + "/accounts?" + q.toString(),
  );
  return (
    <fieldset className="as-box">
      <legend>Account scope</legend>
      <p>
        {ids.length ? ids.length + " selected" : "All authorized accounts"} ·
        maximum 50 selected.
      </p>
      <div className="as-filter">
        <label>
          Find account
          <input
            className="input"
            value={draft}
            maxLength={100}
            onChange={(e) => setDraft(e.target.value)}
          />
        </label>
        <Button
          type="button"
          variant="secondary"
          onClick={() => {
            setTerm(draft.trim());
            setCursor(null);
          }}
        >
          Search accounts
        </Button>
      </div>
      {result.error ? (
        <ReadProblem error={result.error} retry={result.refresh} />
      ) : !result.data ? (
        <p role="status">Loading accounts…</p>
      ) : (
        <>
          {result.data.items.length === 0 ? (
            <p>No accounts match this search.</p>
          ) : (
            <div className="as-checks">
              {result.data.items
                .filter((a) => validId(a.id))
                .map((a) => (
                  <label key={a.id}>
                    <input
                      type="checkbox"
                      checked={ids.includes(a.id)}
                      disabled={ids.length >= 50 && !ids.includes(a.id)}
                      onChange={(e) =>
                        onChange(
                          e.target.checked
                            ? [...ids, a.id]
                            : ids.filter((i) => i !== a.id),
                        )
                      }
                    />
                    {a.name}{" "}
                    <small>
                      {a.currency}
                      {a.state === "archived" ? " · archived" : ""}
                    </small>
                  </label>
                ))}
            </div>
          )}
          <div className="as-actions">
            {cursor && (
              <button
                className="as-quiet"
                type="button"
                onClick={() => setCursor(null)}
              >
                First account page
              </button>
            )}
            {result.data.meta.next_cursor && (
              <button
                className="as-quiet"
                type="button"
                onClick={() => setCursor(result.data!.meta.next_cursor!)}
              >
                Next account page
              </button>
            )}
          </div>
        </>
      )}
      {ids.length > 0 && (
        <button className="as-quiet" type="button" onClick={() => onChange([])}>
          Clear account selection
        </button>
      )}
    </fieldset>
  );
}
