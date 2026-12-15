"use client";
import Link from "next/link";
import { useEffect, useRef, useState, type FormEvent } from "react";
import {
  MessagesSquare,
  History,
  SlidersHorizontal,
  ArrowUpRight,
  ShieldCheck,
} from "lucide-react";
import { ApiFailure, type Organization } from "@/lib/api";
import {
  assistantApi,
  initialScope,
  reviewedScope,
  unicodeLength,
  validId,
  human,
  modeName,
  scopeLabel,
  scopeProblem,
  pagePath,
  safeSourceHref,
  scopedQuery,
  isFutureExpiry,
  factValue,
  type Capabilities,
  type Guided,
  type Turn,
  type Thread,
  type PrivatePage,
  type AssistantScope,
  type Attention,
} from "@/lib/assistant";
import { AppShell } from "../app-shell";
import { usePrivateGet } from "../report-resource";
import { Button } from "../ui";
import {
  Codes,
  Dialog,
  ReadProblem,
  mutation,
  useCommand,
  useUntil,
} from "./controls";
import { ScopeDialog } from "./scope";
import { ActiveTurn } from "./answer";
import "./workspace.css";

type Member = { id: string; user_id: string; role: string; state: string };
type Selection = {
  thread: string | null;
  turn: string | null;
  edition: number;
};
const defaultSelection: Selection = { thread: null, turn: null, edition: 0 };
function PrivateTitle({
  expires,
  title,
  after,
}: {
  expires: string;
  title: string;
  after: string;
}) {
  const live = useUntil(expires);
  return <>{live ? title : after}</>;
}
function HistoryDialog({
  org,
  onClose,
  onChoose,
}: {
  org: string;
  onClose: () => void;
  onChoose: (id: string) => void;
}) {
  const [cursor, setCursor] = useState<string | null>(null);
  const all = usePrivateGet<PrivatePage<Thread>>(
    pagePath(assistantApi(org) + "/threads", cursor),
    10000,
  );
  return (
    <Dialog title="Conversation history" onClose={onClose}>
      <p>
        Only your own conversations in this workspace are listed. Clearing a
        conversation does not delete financial records.
      </p>
      {all.error ? (
        <ReadProblem error={all.error} retry={all.refresh} />
      ) : !all.data ? (
        <p role="status">Loading private history…</p>
      ) : (
        <>
          {!all.data.items.length ? (
            <p>No private conversations.</p>
          ) : (
            <ul className="as-sources">
              {all.data.items.map((t) =>
                t.state === "active" &&
                isFutureExpiry(t.expires_at) &&
                validId(t.id) ? (
                  <li key={t.id}>
                    <button
                      type="button"
                      className="as-history-item"
                      onClick={() => onChoose(t.id)}
                    >
                      <b>
                        <PrivateTitle
                          expires={t.expires_at}
                          title={t.title}
                          after="Expired conversation"
                        />
                      </b>
                      <span>
                        {t.turn_count} questions · {t.created_at}
                      </span>
                    </button>
                  </li>
                ) : null,
              )}
            </ul>
          )}
          <div className="as-actions">
            {cursor && (
              <button
                type="button"
                className="as-quiet"
                onClick={() => setCursor(null)}
              >
                First history page
              </button>
            )}
            {all.data.next_cursor && (
              <button
                type="button"
                className="as-quiet"
                onClick={() => setCursor(all.data!.next_cursor!)}
              >
                Next history page
              </button>
            )}
          </div>
        </>
      )}
    </Dialog>
  );
}
function AttentionPanel({
  org,
  scope,
}: {
  org: string;
  scope: AssistantScope;
}) {
  const [open, set] = useState(false);
  const current = !scope.snapshot_id;
  const query = scopedQuery(
    reviewedScope({
      from: scope.from,
      to_exclusive: scope.to_exclusive,
      account_id: scope.account_id,
      display: scope.display,
      metric: scope.metric,
    }),
  );
  const req = usePrivateGet<Attention>(
    current && open
      ? assistantApi(org) + "/attention" + (query ? "?" + query : "")
      : null,
  );
  return (
    <section className="as-card as-side">
      <details open={open} onToggle={(e) => set(e.currentTarget.open)}>
        <summary>Attention indicators</summary>
        <p>
          Current, deterministic checks for missing evidence or review
          thresholds. A flagged item is not a posting.
        </p>
        {!current ? (
          <p>
            Open current scope to check today’s indicators. Captured answers
            don’t change.
          </p>
        ) : (
          open &&
          (req.error ? (
            <ReadProblem error={req.error} retry={req.refresh} />
          ) : !req.data ? (
            <p role="status">Checking indicators…</p>
          ) : (
            <>
              <p className="as-meta">Coverage: {human(req.data.status)}</p>
              <Codes codes={req.data.reason_codes} />
              {req.data.items.length === 0 ? (
                <p>
                  No indicators returned for this scope. That does not prove the
                  absence of issues.
                </p>
              ) : (
                <ul className="as-sources">
                  {req.data.items.map((v, i) => (
                    <li key={i}>
                      <b>{human(v.rule)}</b>
                      <p>
                        {human(v.metric)}: {factValue(v.value, v.unit)}
                      </p>
                      <small>
                        Threshold:{" "}
                        {typeof v.threshold === "object"
                          ? Object.entries(v.threshold ?? {})
                              .filter(
                                ([, n]) =>
                                  typeof n === "string" ||
                                  typeof n === "number",
                              )
                              .map(([k, n]) => human(k) + ": " + String(n))
                              .join(" · ")
                          : String(v.threshold)}{" "}
                        · {human(v.status)}
                      </small>
                      <Codes codes={v.reason_codes} />
                      {safeSourceHref(org, v.href) && (
                        <Link
                          className="as-link"
                          prefetch={false}
                          href={safeSourceHref(org, v.href)!}
                        >
                          Review evidence
                        </Link>
                      )}
                    </li>
                  ))}
                </ul>
              )}
            </>
          ))
        )}
      </details>
    </section>
  );
}
function Conversation({
  org,
  orgName,
  timezone,
  caps,
  select,
  selected,
  notice,
  deleted,
}: {
  org: string;
  orgName: string;
  timezone: string;
  caps: Capabilities;
  select: (next: Selection) => void;
  selected: Selection;
  notice: string;
  deleted: () => void;
}) {
  const [scope, setScope] = useState<AssistantScope>(() =>
      initialScope(timezone),
    ),
    [scopeOpen, scopeDialog] = useState(false),
    [text, setText] = useState(""),
    [guided, guide] = useState<Guided | null>(null),
    [more, setMore] = useState(false),
    [err, problem] = useState(""),
    [history, setHistory] = useState(false),
    [confirm, confirmDelete] = useState(false),
    [disclosed, disclose] = useState(false),
    [refreshParent, setParent] = useState<string | null>(null);
  const input = useRef<HTMLTextAreaElement>(null);
  const base = assistantApi(org),
    threadPath = selected.thread
      ? base + "/threads/" + encodeURIComponent(selected.thread)
      : null;
  const thread = usePrivateGet<Thread>(threadPath, 10000);
  const turns = usePrivateGet<PrivatePage<Turn>>(
    threadPath ? pagePath(threadPath + "/turns", null) : null,
    10000,
  );
  const send = useCommand(),
    erase = useCommand(),
    liveThread = useUntil(thread.data?.expires_at);
  const external = caps.mode === "external",
    prompts = Array.isArray(caps.intents) ? caps.intents : [];
  const rows = turns.data?.items || [],
    order = [...rows].sort(
      (a, b) =>
        b.created_at.localeCompare(a.created_at) || b.id.localeCompare(a.id),
    );
  const latest = selected.turn || order[0]?.id || null,
    selectedMeta = rows.find((t) => t.id === latest);
  const quota = Math.min(2000, caps.limits?.prompt_chars || 2000);
  const canEnter =
    !!caps.enabled &&
    ["deterministic", "synthetic", "external"].includes(caps.mode) &&
    (!external || (caps.external_enabled && disclosed));
  function suggest(p: Guided) {
    guide(p);
    setText(p.prompt);
    problem("");
    setMore(false);
    input.current?.focus();
  }
  function fresh() {
    select({ thread: null, turn: null, edition: selected.edition + 1 });
  }
  function ask(e: FormEvent) {
    e.preventDefault();
    const question = text.trim();
    if (!canEnter) return;
    if (external && (!guided || guided.prompt !== question)) {
      problem(
        "External evaluation accepts only the approved synthetic guided questions. Arbitrary text stays local.",
      );
      return;
    }
    if (!question || unicodeLength(question) > quota) {
      problem("Enter a question of 1–" + quota + " characters.");
      return;
    }
    const reviewed = reviewedScope(scope);
    const issue = scopeProblem(reviewed);
    if (issue) {
      problem(issue);
      return;
    }
    if (
      guided?.id === "obligations" &&
      (reviewed.account_id?.length || reviewed.display === "base_flow")
    ) {
      problem(
        "Obligation stock is organization-wide and native. Review your scope before asking.",
      );
      return;
    }
    problem("");
    const body = {
      question,
      scope: reviewed,
      ...(guided?.prompt === question ? { guided_intent: guided.id } : {}),
      ...(refreshParent
        ? { parent_id: refreshParent }
        : selectedMeta?.state === "ready" && latest
          ? { parent_id: latest }
          : {}),
      ...(external ? { provider_disclosure: disclosed } : {}),
    };
    void send.run(
      JSON.stringify([selected.thread, body]),
      async (keys, signal) => {
        const target = selected.thread
          ? thread.data
          : await mutation<Thread>(
              base + "/threads",
              "POST",
              {},
              keys[0],
              signal,
            );
        if (!target || !validId(target.id) || target.state !== "active")
          throw Error();
        const data = await mutation<Turn>(
          base + "/threads/" + target.id + "/turns",
          "POST",
          body,
          keys[1],
          signal,
          target.version,
        );
        if (data.thread_id !== target.id || !validId(data.id)) throw Error();
        return { thread: target.id, turn: data.id };
      },
      (v) => {
        setText("");
        guide(null);
        setParent(null);
        turns.refresh();
        thread.refresh();
        select({ ...v, edition: selected.edition });
      },
    );
  }
  const hard =
    send.error instanceof ApiFailure &&
    [401, 403, 404, 410].includes(send.error.status)
      ? send.error
      : erase.error instanceof ApiFailure &&
          [401, 403, 404, 410].includes(erase.error.status)
        ? erase.error
        : thread.error || turns.error;
  if (hard)
    return (
      <>
        <ReadProblem error={hard} />
        <div className="as-actions">
          <Button onClick={fresh} variant="secondary">
            Start fresh
          </Button>
          <Link className="as-link" href="/organizations">
            Workspaces
          </Link>
        </div>
      </>
    );
  if (
    selected.thread &&
    thread.data &&
    (!liveThread ||
      thread.data.state !== "active" ||
      thread.data.id !== selected.thread)
  )
    return (
      <div className="as-warn" role="alert">
        <p>
          Conversation expired or unavailable. Its private content is hidden.
        </p>
        <Button onClick={fresh} variant="secondary">
          Start fresh
        </Button>
      </div>
    );
  return (
    <>
      <header className="as-head">
        <div>
          <div className="as-kicker">Workspace / {orgName}</div>
          <h1>Financial assistant</h1>
          <p>
            Ask about your records. Every amount comes from Finora evidence.
          </p>
        </div>
        <button
          className="btn btn-secondary"
          type="button"
          onClick={() => setHistory(true)}
        >
          <History size={16} aria-hidden="true" />
          Conversation history
        </button>
      </header>
      <div className="as-state">
        <span className="as-pill">
          <ShieldCheck size={14} aria-hidden="true" />
          {modeName(caps.mode)}
        </span>
        <span>Read-only</span>
        <span>
          {caps.external_enabled
            ? "External provider restricted"
            : "External provider disabled"}
        </span>
      </div>
      {notice && (
        <p role="status" className="as-notice">
          {notice}
        </p>
      )}
      <section className="as-scope" aria-label="Reviewed financial scope">
        <div>
          <span className="as-kicker">
            {scope.snapshot_id ? "Captured context" : "Current workspace"}
          </span>
          <p>{scopeLabel(scope)}</p>
        </div>
        <button
          type="button"
          className="btn btn-secondary"
          onClick={() => scopeDialog(true)}
        >
          <SlidersHorizontal size={15} aria-hidden="true" />
          Review scope
        </button>
      </section>
      <div className="as-layout">
        <div className="as-stack">
          {selected.thread && latest && (
            <ActiveTurn
              key={selected.thread + ":" + latest}
              org={org}
              thread={selected.thread}
              id={latest}
              prompts={prompts}
              ask={suggest}
              startRefresh={(t) => {
                setScope(
                  t.scope?.snapshot_id
                    ? initialScope(timezone)
                    : { ...initialScope(timezone), ...t.scope },
                );
                setText(t.question || "");
                guide(null);
                setParent(t.id);
                input.current?.focus();
              }}
              after={() => {
                turns.refresh();
                thread.refresh();
              }}
            />
          )}
          <form className="as-card as-compose" onSubmit={ask}>
            <div className="as-row">
              <div className="as-icon">
                <MessagesSquare size={21} aria-hidden="true" />
              </div>
              <span className="as-kicker">Ask Finora</span>
            </div>
            <label htmlFor="as-question">Your question</label>
            <textarea
              ref={input}
              id="as-question"
              rows={2}
              value={text}
              maxLength={quota * 2}
              aria-describedby="as-help"
              placeholder="What explains my cash movement?"
              onChange={(e) => {
                setText(e.target.value);
                guide(null);
                problem("");
                setParent(null);
              }}
            />
            <small id="as-help">
              English questions · {unicodeLength(text)} / {quota} characters
            </small>
            {refreshParent && (
              <p className="as-notice">
                New review. The earlier answer stays unchanged.
              </p>
            )}
            {external && caps.external_enabled && (
              <label className="as-consent">
                <input
                  type="checkbox"
                  checked={disclosed}
                  onChange={(e) => disclose(e.target.checked)}
                />
                I understand this approved synthetic workspace may send a
                bounded fixture contract to the configured external provider.
                Arbitrary question text stays local.
              </label>
            )}
            {external && !caps.external_enabled && (
              <p className="as-warn" role="status">
                External model use is disabled for this workspace. No question
                is sent.
              </p>
            )}
            {!canEnter && !external && (
              <p role="alert" className="as-warn">
                Assistant mode could not be verified.
              </p>
            )}
            <div className="as-row">
              <Button
                type="submit"
                disabled={
                  !canEnter ||
                  !text.trim() ||
                  unicodeLength(text.trim()) > quota ||
                  send.busy ||
                  !!(selected.thread && !thread.data)
                }
              >
                Ask question <ArrowUpRight aria-hidden="true" size={16} />
              </Button>
              {send.busy && <small role="status">Submitting question…</small>}
              {selected.thread && (
                <button
                  type="button"
                  className="as-quiet"
                  disabled={send.busy}
                  onClick={fresh}
                >
                  New conversation
                </button>
              )}
            </div>
            {err && (
              <p role="alert" className="as-warn">
                {err}
              </p>
            )}
            {send.error && <ReadProblem error={send.error} />}
            <div className="as-prompts">
              <h2>Supported questions</h2>
              <div className="as-actions">
                {prompts.slice(0, more ? prompts.length : 3).map((p) => (
                  <button
                    className="as-suggest"
                    type="button"
                    key={p.id}
                    onClick={() => suggest(p)}
                  >
                    {p.label}
                  </button>
                ))}
                {prompts.length > 3 && (
                  <button
                    className="as-quiet"
                    type="button"
                    aria-expanded={more}
                    onClick={() => setMore(!more)}
                  >
                    {more ? "Fewer questions" : "More questions"}
                  </button>
                )}
              </div>
            </div>
          </form>
          {caps.has_accounts === false && !selected.thread && (
            <section className="as-card">
              <h2>No financial accounts yet</h2>
              <p>
                There are no balances to explain. No sample amounts are shown.
              </p>
              <Link
                prefetch={false}
                className="as-link"
                href={"/o/" + org + "/accounts"}
              >
                View financial accounts
              </Link>
            </section>
          )}
          {selected.thread && !turns.data && (
            <p role="status">Loading conversation…</p>
          )}
          {selected.thread && thread.data && (
            <section className="as-card">
              <div className="as-row">
                <h2>This conversation</h2>
                <button
                  type="button"
                  className="as-quiet"
                  onClick={() => confirmDelete(true)}
                >
                  Delete conversation
                </button>
              </div>
              {order.length > 0 ? (
                <ul className="as-thread">
                  {order.map((t) => (
                    <li key={t.id}>
                      <button
                        type="button"
                        className="as-history-item"
                        aria-current={latest === t.id ? "true" : undefined}
                        onClick={() => select({ ...selected, turn: t.id })}
                      >
                        <b>
                          <PrivateTitle
                            expires={t.expires_at}
                            title={
                              t.state === "expired"
                                ? "Expired question"
                                : t.question || "Private question"
                            }
                            after="Expired question"
                          />
                        </b>
                        <span>
                          {latest === t.id
                            ? "Selected question"
                            : human(t.state)}{" "}
                          · {t.created_at}
                        </span>
                      </button>
                    </li>
                  ))}
                </ul>
              ) : (
                <p>No questions in this conversation.</p>
              )}
            </section>
          )}
        </div>
        <aside className="as-stack as-rail" aria-label="Workspace context">
          <AttentionPanel org={org} scope={scope} />
          <details className="as-card as-side">
            <summary>Scope and privacy</summary>
            <p>
              {caps.role === "owner"
                ? "Owner access covers your own history only."
                : "Your conversations are private to your account."}{" "}
              Finora never posts, pays, approves or exports from chat. Visible
              history expires after 24 hours or sooner if its source expires.
            </p>
            <p>
              Cash stocks stay in their native currencies. Missing evidence is
              not zero. A suggestion is not a booked classification.
            </p>
            <Link
              prefetch={false}
              className="as-link"
              href={"/o/" + org + "/reports/cash-flow"}
            >
              Open cash flow report
            </Link>
          </details>
        </aside>
      </div>
      {history && (
        <HistoryDialog
          org={org}
          onClose={() => setHistory(false)}
          onChoose={(id) => {
            setHistory(false);
            select({ thread: id, turn: null, edition: selected.edition + 1 });
          }}
        />
      )}
      {scopeOpen && (
        <ScopeDialog
          org={org}
          timezone={timezone}
          initial={scope}
          onClose={() => scopeDialog(false)}
          onApply={(s) => {
            setScope(s);
            scopeDialog(false);
            problem("");
          }}
        />
      )}
      {confirm && thread.data && threadPath && (
        <Dialog
          title="Delete conversation?"
          onClose={() => {
            if (!erase.busy) confirmDelete(false);
          }}
        >
          <p>
            Delete this private conversation and its questions? Access ends
            immediately. Financial records are not deleted.
          </p>
          <Button
            variant="danger"
            disabled={erase.busy}
            onClick={() =>
              void erase.run(
                "delete:" + selected.thread + ":" + thread.data!.version,
                ([key], signal) =>
                  mutation(
                    threadPath,
                    "DELETE",
                    undefined,
                    key,
                    signal,
                    thread.data!.version,
                  ),
                () => {
                  confirmDelete(false);
                  deleted();
                },
              )
            }
          >
            Delete this conversation
          </Button>
          {erase.error && (
            <ReadProblem
              error={erase.error}
              retry={() => {
                erase.clear();
                thread.refresh();
              }}
            />
          )}
        </Dialog>
      )}
    </>
  );
}
function SessionView({
  org,
  orgInfo,
  caps,
}: {
  org: string;
  orgInfo: Organization;
  caps: Capabilities;
}) {
  const [selected, select] = useState<Selection>(defaultSelection),
    [notice, setNotice] = useState("");
  return (
    <Conversation
      key={selected.edition}
      org={org}
      orgName={orgInfo.name}
      timezone={orgInfo.timezone}
      caps={caps}
      selected={selected}
      notice={notice}
      select={(v) => {
        setNotice("");
        select(v);
      }}
      deleted={() => {
        setNotice("Conversation deleted. Financial records were not changed.");
        select({ thread: null, turn: null, edition: selected.edition + 1 });
      }}
    />
  );
}
function PrivateSession({ org }: { org: string }) {
  const member = usePrivateGet<Member>(
      "/organizations/" + encodeURIComponent(org) + "/my-membership",
      8000,
    ),
    cap = usePrivateGet<Capabilities>(
      assistantApi(org) + "/capabilities",
      8000,
    ),
    orgInfo = usePrivateGet<Organization>(
      "/organizations/" + encodeURIComponent(org),
      10000,
    );
  const fail = member.error || cap.error || orgInfo.error;
  if (fail)
    return (
      <>
        <h1>Financial assistant</h1>
        <ReadProblem
          error={fail}
          retry={() => {
            member.refresh();
            cap.refresh();
            orgInfo.refresh();
          }}
        />
      </>
    );
  if (!member.data || !cap.data || !orgInfo.data)
    return (
      <>
        <h1>Financial assistant</h1>
        <p role="status">Checking workspace access…</p>
      </>
    );
  if (
    member.data.state !== "active" ||
    cap.data.role !== member.data.role ||
    orgInfo.data.id !== org
  )
    return (
      <>
        <h1>Financial assistant</h1>
        <p role="alert" className="as-warn">
          Permission denied. No private content is displayed.
        </p>
      </>
    );
  if (!cap.data.enabled || cap.data.mode === "disabled")
    return (
      <>
        <h1>Financial assistant</h1>
        <div className="as-warn" role="status">
          <h2>Assistant disabled</h2>
          <p>
            No question is being sent. Your financial reports remain available.
          </p>
          <Link href={"/o/" + org + "/reports/cash-flow"}>
            Open cash flow report
          </Link>
        </div>
      </>
    );
  return (
    <SessionView
      key={[
        org,
        member.data.id,
        member.data.user_id,
        member.data.role,
        orgInfo.data.authorization_revision,
        cap.data.mode,
        cap.data.external_enabled,
      ].join(":")}
      org={org}
      orgInfo={orgInfo.data}
      caps={cap.data}
    />
  );
}
export function AssistantWorkspace({ org }: { org: string }) {
  // Browser back/forward cache can restore a page without running its mount again.
  const [epoch, cycle] = useState(0);
  useEffect(() => {
    const restored = (e: PageTransitionEvent) => {
      if (e.persisted) cycle((n) => n + 1);
    };
    window.addEventListener("pageshow", restored);
    return () => window.removeEventListener("pageshow", restored);
  }, []);
  return (
    <AppShell orgId={org}>
      <main className="page as-page">
        {validId(org) ? (
          <PrivateSession key={org + ":" + epoch} org={org} />
        ) : (
          <p role="alert">Invalid workspace.</p>
        )}
      </main>
    </AppShell>
  );
}
