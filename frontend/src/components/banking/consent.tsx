'use client';
import { useEffect, useRef, useState } from 'react';
import type { FormEvent } from 'react';
import { ApiFailure } from '@/lib/api';
import {
  bankApi,
  type Capabilities,
  type Connection,
  type Consent,
  availableConsent,
  expectedLinkMode,
  consentBody,
  retryTime,
  uuid,
  consentVerification,
} from '@/lib/banking';
import { Modal } from '../finance-shared';
import { Button } from '../ui';
import {
  CmdError,
  Environment,
  Password,
  command,
  reauth,
  takePassword,
  useCommand,
} from './shared';

type Handler = { open: () => void; destroy: () => void };
type PlaidAPI = {
  create: (config: {
    token: string;
    onSuccess: (
      publicToken: string | null,
      metadata?: { link_session_id?: unknown },
    ) => void;
    onExit: (error: unknown) => void;
  }) => Handler;
};
declare global {
  interface Window {
    Plaid?: PlaidAPI;
  }
}
const official = 'https://cdn.plaid.com/link/v2/stable/link-initialize.js';
/** Loaded only after an owner opts in and the server has issued a Sandbox Link token. */
function plaid(signal: AbortSignal): Promise<PlaidAPI> {
  if (window.Plaid) return Promise.resolve(window.Plaid);
  return new Promise((resolve, reject) => {
    const script = document.createElement('script');
    const stop = () => {
      clearTimeout(timer);
      signal.removeEventListener('abort', cancel);
      script.remove();
      script.onload = null;
      script.onerror = null;
    };
    const fail = () => {
      stop();
      reject(Error('The official Link service is unavailable.'));
    };
    const cancel = () => {
      stop();
      reject(Error('Consent cancelled.'));
    };
    const timer = window.setTimeout(fail, 15000);
    script.src = official;
    script.async = true;
    script.referrerPolicy = 'no-referrer';
    script.onload = () => {
      const sdk = window.Plaid;
      stop();
      if (sdk) resolve(sdk);
      else reject(Error('Link is unavailable.'));
    };
    script.onerror = fail;
    signal.addEventListener('abort', cancel, { once: true });
    if (signal.aborted) cancel();
    else document.head.appendChild(script);
  });
}
export function ConsentDialog({
  org,
  capability,
  reconnect,
  onClose,
  done,
}: {
  org: string;
  capability: Capabilities;
  reconnect?: Connection;
  onClose: () => void;
  done: (c: Connection) => void;
}) {
  const [step, setStep] = useState<
      'disclose' | 'issued' | 'verify' | 'expired' | 'invalid'
    >('disclose'),
    [expires, expiry] = useState(''),
    [notice, say] = useState(''),
    [retryAt, setRetryAt] = useState(0),
    [retryReady, setRetryReady] = useState(false),
    [cancelRequested, setCancelRequested] = useState(false);
  const cmd = useCommand(),
    attempt = useRef<Consent | null>(null),
    // Frozen first callback, kept only in this mounted dialog. Every retry reuses the identical receipt.
    proof = useRef<ReturnType<typeof consentVerification> | null>(null),
    handler = useRef<Handler | null>(null),
    sdkCall = useRef<AbortController | null>(null);
  useEffect(
    () => () => {
      attempt.current = null;
      proof.current = null;
      sdkCall.current?.abort();
      handler.current?.destroy();
    },
    [],
  );
  useEffect(() => {
    if (!expires || (step !== 'issued' && step !== 'verify')) return;
    const delay = Date.parse(expires) - Date.now();
    const timer = window.setTimeout(
      () => {
        attempt.current = null;
        proof.current = null;
        sdkCall.current?.abort();
        handler.current?.destroy();
        handler.current = null;
        setStep('expired');
      },
      Number.isFinite(delay) ? Math.max(0, delay) : 0,
    );
    return () => clearTimeout(timer);
  }, [expires, step]);
  useEffect(() => {
    if (!retryAt || retryAt >= Date.parse(expires) || step !== 'verify') return;
    const timer = window.setTimeout(
      () => setRetryReady(true),
      Math.max(0, retryAt - Date.now()),
    );
    return () => clearTimeout(timer);
  }, [retryAt, expires, step]);
  function start(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    let password = takePassword(e.currentTarget);
    const delegated = (
      e.currentTarget.elements.namedItem('delegate') as HTMLInputElement
    ).checked;
    say('');
    if (!availableConsent(capability, 'owner')) return;
    void cmd.run(
      'start:' + org + ':' + (reconnect?.id || 'new') + ':' + delegated,
      async (k, signal) => {
        try {
          await reauth(org, password, signal);
        } finally {
          password = '';
        }
        return command<Consent>(
          bankApi(org) + '/consent/start',
          {
            ...(reconnect ? { connection_id: reconnect.id } : {}),
            delegated_sync: delegated,
          },
          k,
          signal,
          reconnect?.etag,
        );
      },
      (a) => {
        if (
          a.mode !== capability.mode ||
          !expectedLinkMode(a, reconnect) ||
          !a.id ||
          !a.state ||
          !a.link_token ||
          !(Date.parse(a.expires_at) > Date.now())
        ) {
          setStep('invalid');
          return;
        }
        attempt.current = a;
        expiry(a.expires_at);
        setStep('issued');
      },
    );
  }
  function acceptProof(publicToken: unknown, session?: unknown) {
    const a = attempt.current;
    if (!a || proof.current || !expectedLinkMode(a, reconnect)) return;
    const body = consentBody(a, publicToken, session);
    if (!body) {
      say(
        'Link did not return the proof needed for this consent session. No connection was confirmed.',
      );
      return;
    }
    proof.current = consentVerification(
      body,
      crypto.randomUUID(),
      Date.parse(a.expires_at),
    );
    setCancelRequested(false);
    say('');
    setStep('verify');
    verify();
  }
  function verify() {
    const a = attempt.current;
    const saved = proof.current;
    if (!a || !saved || Date.parse(a.expires_at) <= Date.now()) {
      setStep('expired');
      proof.current = null;
      return;
    }
    if (cmd.busy || saved.tries >= 5 || Date.now() < retryAt) return;
    setRetryReady(false);
    setRetryAt(0);
    setCancelRequested(false);
    void cmd.run(
      'complete:' + a.id,
      async (_unused, signal) => {
        const request = saved.take(Date.now());
        if (!request)
          throw new ApiFailure(409, { code: 'verification_window_closed' });
        try {
          const conn = await command<Connection>(
            bankApi(org) + '/consent/complete',
            request.body,
            request.key,
            signal,
          );
          if (
            !conn ||
            !uuid.test(conn.id) ||
            conn.mode !== a.mode ||
            conn.state !== 'active' ||
            (reconnect && conn.id !== reconnect.id)
          )
            throw new ApiFailure(409, {
              code: 'unverified_connection_receipt',
            });
          return conn;
        } catch (error) {
          if (!signal.aborted && proof.current === saved) {
            const http = error instanceof ApiFailure ? error : null;
            const pending =
              http?.status === 409 &&
              http.detail.code === 'bank_consent_pending';
            const uncertain =
              !http || http.status >= 500 || http.status === 429;
            if ((pending || uncertain) && saved.tries < 5) {
              const next = retryTime(http?.retryAfter, Date.now());
              saved.defer(next);
              setRetryAt(next);
              say(
                next >= Date.parse(a.expires_at)
                  ? 'The verification window will expire before a retry is allowed. No connection is confirmed here.'
                  : pending
                    ? 'Plaid has not yet provided the verified Link session result. No connection is confirmed. Wait, then retry verification without opening Link again.'
                    : 'Finora could not confirm the result. Retry this same verification after the wait; do not open another Link session.',
              );
            } else {
              say(
                saved.tries >= 5
                  ? 'Verification limit reached. No connection is confirmed here. Refresh your connections before starting again.'
                  : 'Finora did not verify this consent. No connection is confirmed here. Refresh your connections before starting again.',
              );
            }
          }
          throw error;
        }
      },
      (conn) => {
        attempt.current = null;
        proof.current = null;
        done(conn);
      },
    );
  }
  function cancel() {
    if (cmd.busy) {
      say('Waiting for the current request before closing.');
      return;
    }
    const a = attempt.current;
    if (!a) {
      onClose();
      return;
    }
    setCancelRequested(true);
    void cmd.run(
      'cancel:' + a.id,
      (k, s) =>
        command(
          bankApi(org) + '/consent/' + encodeURIComponent(a.id) + '/cancel',
          {},
          k,
          s,
        ),
      () => {
        attempt.current = null;
        proof.current = null;
        onClose();
      },
    );
  }
  async function openLink() {
    const a = attempt.current;
    if (
      !a ||
      a.mode !== 'plaid_sandbox' ||
      !a.link_token.startsWith('link-sandbox-') ||
      !expectedLinkMode(a, reconnect) ||
      proof.current ||
      sdkCall.current ||
      handler.current
    ) {
      say('A valid Plaid Sandbox session is required. Close and start again.');
      return;
    }
    const controller = new AbortController();
    sdkCall.current = controller;
    say('Opening the official Plaid Sandbox window…');
    try {
      const sdk = await plaid(controller.signal);
      if (controller.signal.aborted || attempt.current !== a) return;
      const h = sdk.create({
        token: a.link_token,
        onSuccess: (token, metadata) => {
          if (
            controller.signal.aborted ||
            attempt.current !== a ||
            proof.current
          )
            return;
          acceptProof(token, metadata?.link_session_id);
        },
        onExit: (err) => {
          if (
            !controller.signal.aborted &&
            attempt.current === a &&
            !proof.current
          ) {
            say(
              err
                ? 'The Sandbox session did not complete. No connection was confirmed.'
                : 'Sandbox consent was cancelled. No connection was confirmed.',
            );
            handler.current = null;
            if (!err) cancel();
          }
        },
      });
      handler.current = h;
      h.open();
    } catch {
      if (!controller.signal.aborted)
        say(
          'Official Plaid Link is unavailable. No connection was confirmed. Use a statement instead or try again.',
        );
    } finally {
      if (sdkCall.current === controller) sdkCall.current = null;
    }
  }
  return (
    <Modal
      title={reconnect ? 'Reconnect a bank' : 'Read-only bank consent'}
      onClose={cancel}
    >
      <Environment mode={capability.mode} />
      {step === 'disclose' ? (
        <form onSubmit={start} className="bank-form">
          <p>
            Finora can read account information and transaction changes. It
            cannot initiate payments. A fetch does not create a posting. You can
            disconnect at any time.
          </p>
          <p>
            Requested scope: {capability.scopes.join(', ') || 'Not reported'}.
            Only eligible depository accounts can be mapped. A provider may
            return incomplete history.
          </p>
          <p>
            {capability.synthetic
              ? 'This is an isolated synthetic provider. No real bank is contacted.'
              : 'Only Plaid Sandbox is available. Use synthetic test items in the official Link window, never real bank credentials.'}
          </p>
          {reconnect?.mode === 'plaid_sandbox' && (
            <p>
              This updates consent for this existing Sandbox item. No second
              item is created and accounts are not matched by name.
            </p>
          )}
          <label>
            <input
              type="checkbox"
              name="delegate"
              defaultChecked={reconnect?.delegated_sync ?? false}
            />
            Allow an Editor to request a fetch of mapped accounts.
          </label>
          <Password />
          <label>
            <input type="checkbox" required />I agree to this read-only test
            connection.
          </label>
          <Button disabled={cmd.busy}>Start consent</Button>
        </form>
      ) : step === 'invalid' ? (
        <p className="bank-caution" role="alert">
          Finora returned an invalid or different consent session. No Link
          window was opened and no connection is confirmed. Refresh your
          connections before starting again.
        </p>
      ) : step === 'expired' ? (
        <p className="bank-caution" role="alert">
          This consent session expired. No result is confirmed here. Refresh
          your connections before starting another session.
        </p>
      ) : step === 'verify' ? (
        <div className="bank-section">
          <p>
            Finora must verify this consent before it can report a connection.
            This session expires <time dateTime={expires}>{expires}</time>.
          </p>
          {cmd.busy && <p role="status">Waiting for the server…</p>}
          {retryAt > 0 && retryAt < Date.parse(expires) && (
            <Button disabled={cmd.busy || !retryReady} onClick={verify}>
              Retry verification
            </Button>
          )}
        </div>
      ) : (
        <div className="bank-section">
          <p>
            Consent session expires <time dateTime={expires}>{expires}</time>.
          </p>
          {capability.mode === 'synthetic_test' ? (
            <>
              <p>
                Authorize the isolated test item only. No balances or
                transactions will be posted.
              </p>
              <Button
                disabled={cmd.busy}
                onClick={() => {
                  const a = attempt.current;
                  if (a) acceptProof(a.link_token);
                }}
              >
                Confirm synthetic consent
              </Button>
            </>
          ) : (
            <Button onClick={() => void openLink()} disabled={cmd.busy}>
              Open Plaid Sandbox
            </Button>
          )}
        </div>
      )}
      {notice && <p role="status">{notice}</p>}
      <CmdError
        error={
          !cancelRequested &&
          step === 'verify' &&
          cmd.error instanceof ApiFailure &&
          cmd.error.detail.code === 'bank_consent_pending'
            ? null
            : cmd.error
        }
      />
      {(step === 'issued' || step === 'verify') &&
        cancelRequested &&
        cmd.error && (
          <p>
            If the server cannot confirm cancellation, this short-lived session
            may remain pending until expiry.{' '}
            <Button variant="secondary" disabled={cmd.busy} onClick={onClose}>
              Dismiss without confirming cancellation
            </Button>
          </p>
        )}
    </Modal>
  );
}
