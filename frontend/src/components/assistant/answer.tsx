"use client";
import { useState } from "react";
import Link from "next/link";
import { ApiFailure } from "@/lib/api";
import {
  activeState,
  factKind,
  factValue,
  human,
  modeName,
  safeSourceHref,
  scopeLabel,
  validId,
  type Turn,
  type Fact,
  type Source,
  type PrivatePage,
  type Guided,
} from "@/lib/assistant";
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
export const turnPoll = (turn: Turn | null) =>
  turn && activeState(turn.state) ? 1200 : 10000;
const statusText: Record<string, string> = {
  queued: "Queued",
  processing: "Processing",
  ready: "Answer ready",
  canceled: "Canceled",
  failed: "Question failed",
  expired: "Source expired",
};
function SourceFacts({ s }: { s: Source }) {
  return (
    <p className="as-meta">
      {s.source_mode === "captured"
        ? "Captured source"
        : s.source_mode === "current"
          ? "Current source"
          : "Source"}
      {s.revision !== undefined ? " · revision " + s.revision : ""}
      {s.selector &&
        typeof s.selector === "object" &&
        Object.entries(s.selector)
          .filter(
            ([k, v]) =>
              [
                "metric",
                "currency",
                "period",
                "nature",
                "status",
                "direction",
                "aging_band",
                "type",
                "bucket",
              ].includes(k) && typeof v === "string",
          )
          .map(([k, v]) => (
            <span key={k}>
              {" "}
              · {human(k)}: {String(v)}
            </span>
          ))}
    </p>
  );
}
function SourceDialog({
  org,
  rows,
  onClose,
}: {
  org: string;
  rows: PrivatePage<Source> | null;
  onClose: () => void;
}) {
  return (
    <Dialog title="Answer sources" onClose={onClose}>
      {!rows ? (
        <p role="status">Checking source access…</p>
      ) : (
        <>
          <p>
            These sources were checked for your account. A current review screen
            can differ from the answer recorded earlier.
          </p>
          {rows.items.length === 0 ? (
            <p>No retrievable sources for this answer.</p>
          ) : (
            <ul className="as-sources">
              {rows.items.map((row, i) => {
                const href = safeSourceHref(org, row.href);
                return (
                  <li key={i}>
                    <b>{row.label || human(row.metric) || "Evidence source"}</b>
                    <SourceFacts s={row} />
                    {href ? (
                      <Link prefetch={false} className="as-link" href={href}>
                        Open{" "}
                        {row.source_mode === "captured"
                          ? "captured source"
                          : "review screen"}
                      </Link>
                    ) : (
                      <small>No safe review link is available.</small>
                    )}
                  </li>
                );
              })}
            </ul>
          )}
        </>
      )}
    </Dialog>
  );
}
function handle(f: Fact) {
  return typeof f.handle === "string"
    ? f.handle
    : typeof f.reference === "string"
      ? f.reference
      : typeof f.reference?.handle === "string"
        ? f.reference.handle
        : null;
}
function FactRow({ f, view }: { f: Fact; view: (h: string) => void }) {
  const h = handle(f);
  const context = f.scope || {};
  const contextKeys = [
    "group",
    "currency",
    "period",
    "from",
    "to_exclusive",
    "direction",
    "aging_band",
    "as_of",
    "category_kind",
    "basis",
    "issue",
    "rate_direction",
    "source",
    "known_at",
  ];
  return (
    <li className="as-fact" data-fact={f.metric}>
      <div>
        <span>{human(f.metric)}</span>
        {f.label && <small>{f.label}</small>}
        <strong>{factValue(f.value, f.unit)}</strong>
      </div>
      <div>
        <span
          className={f.kind === "complete" ? "as-pill" : "as-pill as-pill-warn"}
        >
          {factKind(f.kind)}
        </span>
        <small>{human(f.status)}</small>
      </div>
      <small className="as-context">
        {contextKeys
          .filter((k) => typeof context[k] === "string")
          .map((k) => human(k) + ": " + String(context[k]))
          .join(" · ")}
      </small>
      <Codes codes={f.reason_codes} />
      {h && h.length < 4096 && (
        <button
          type="button"
          className="as-quiet"
          aria-label={"Source for " + human(f.metric)}
          onClick={() => view(h)}
        >
          Source
        </button>
      )}
    </li>
  );
}
function Completed({
  org,
  t,
  base,
  prompts,
  ask,
  refresh,
}: {
  org: string;
  t: Turn;
  base: string;
  prompts: Guided[];
  ask: (v: Guided) => void;
  refresh: () => void;
}) {
  const [request, setRequest] = useState<{ handle: string } | null>(null),
    [invalid, block] = useState(false);
  const link = request
    ? base +
      "/evidence" +
      (request.handle
        ? "?" + new URLSearchParams({ handle: request.handle }).toString()
        : "")
    : null;
  const resolved = usePrivateGet<PrivatePage<Source>>(link, 8000);
  const answer = t.answer!;
  // Hide the entire dependent answer, not just its citation, on a stale/expired/denied source.
  if (invalid || resolved.error)
    return (
      <div className="as-warn">
        <h3>Source unavailable</h3>
        {resolved.error ? (
          <ReadProblem error={resolved.error} />
        ) : (
          <p>The private answer is hidden.</p>
        )}
        <Button variant="secondary" onClick={refresh}>
          Reload question
        </Button>
      </div>
    );
  const facts = t.facts ?? answer.facts ?? [],
    byKey = new Map(facts.map((f) => [f.key, f]));
  const chosen: Fact[] = [];
  let broken = false;
  for (const b of answer.blocks || []) {
    if (!b.fact_key) continue;
    const f = byKey.get(b.fact_key);
    if (!f) broken = true;
    else if (!chosen.some((x) => x.key === f.key)) chosen.push(f);
  }
  if (broken)
    return (
      <p className="as-warn" role="alert">
        The validated answer does not match its evidence. No values are
        displayed.
      </p>
    );
  if (answer.intent === "cash_position") {
    // Display native closing groups together before optional opening/flow detail.
    // Every exact value is still the original validated fact, never a new total.
    const closings = chosen.filter(
      (f) => f.metric === "closing" && f.scope?.group === "native",
    );
    const rest = chosen.filter((f) => !closings.includes(f));
    chosen.splice(0, chosen.length, ...closings, ...rest);
  }
  const suggestions = (answer.next_questions || [])
    .map((id) => prompts.find((p) => p.id === id))
    .filter((p): p is Guided => !!p);
  const scope = answer.scope || {},
    comparisons = scope.comparison_scopes;
  const guidance = [
    ...(answer.reason_codes || []),
    ...(answer.limitations || []),
  ];
  const primaryMetric: Record<string, string> = {
    cash_position: "closing",
    cash_flow: "net",
    operating_performance: "surplus",
    obligations: "outstanding_amount",
    reconciliation: "variance",
    fx: "fx.missing_count",
  };
  const highlight = chosen.filter(
    (f) => f.metric === primaryMetric[answer.intent],
  );
  const label =
    answer.outcome === "clarification"
      ? "Clarification needed"
      : answer.outcome === "unsupported"
        ? "Outside this assistant’s scope"
        : "Evidence answer";
  return (
    <section className="as-answer" aria-label={label}>
      <div className="as-row">
        <h3>{label}</h3>
        <span className="as-pill">{modeName(answer.provider_mode)}</span>
      </div>
      {answer.fallback_code && (
        <p className="as-warn" role="status">
          Deterministic fallback: {human(answer.fallback_code)}. This is not a
          successful external inference.
        </p>
      )}
      {highlight.length > 0 && (
        <div className="as-highlights" aria-label="Key evidence">
          {highlight.slice(0, 4).map((f) => (
            <div key={f.key}>
              <small>
                {human(f.metric)}
                {typeof f.scope.direction === "string"
                  ? " · " + human(f.scope.direction)
                  : ""}
              </small>
              <strong>{factValue(f.value, f.unit)}</strong>
              <small>
                {factKind(f.kind)} · {human(f.status)}
              </small>
            </div>
          ))}
          {highlight.length > 4 && (
            <small>More groups appear in the verified facts below.</small>
          )}
        </div>
      )}
      <p>{answer.summary}</p>
      {answer.status && (
        <p className="as-meta">
          Evidence status: {human(answer.status)}
          {typeof scope.known_at === "string"
            ? " · Known at " + scope.known_at
            : ""}
        </p>
      )}
      {typeof scope.from === "string" &&
      typeof scope.to_exclusive === "string" ? (
        <p className="as-meta">
          Evaluated {scope.from} to {scope.to_exclusive} (exclusive) ·{" "}
          {human(typeof scope.display === "string" ? scope.display : "native")}
          {scope.partial_day === true ? " · Partial day" : ""}
        </p>
      ) : null}
      {typeof scope.as_of === "string" && answer.intent === "obligations" ? (
        <p className="as-meta">
          Organization-wide commitments as of {scope.as_of}. Not cash balances.
        </p>
      ) : null}
      {Array.isArray(comparisons) && (
        <ul aria-label="Compared periods" className="as-sources">
          {comparisons.map((row, i) =>
            row &&
            typeof row === "object" &&
            typeof row.from === "string" &&
            typeof row.to_exclusive === "string" ? (
              <li key={i}>
                {human(row.period)}: {row.from} to {row.to_exclusive}{" "}
                (exclusive) · {human(row.status)}
              </li>
            ) : null,
          )}
        </ul>
      )}
      <Codes codes={guidance} />

      {chosen.length > 0 && (
        <>
          <ul className="as-facts" aria-label="Validated financial facts">
            {chosen.slice(0, 6).map((f) => (
              <FactRow
                key={f.key}
                f={f}
                view={(h) => setRequest({ handle: h })}
              />
            ))}
          </ul>
          {chosen.length > 6 && (
            <details className="as-details">
              <summary>All remaining facts ({chosen.length - 6})</summary>
              <ul className="as-facts">
                {chosen.slice(6).map((f) => (
                  <FactRow
                    key={f.key}
                    f={f}
                    view={(h) => setRequest({ handle: h })}
                  />
                ))}
              </ul>
            </details>
          )}
        </>
      )}
      <div className="as-actions">
        {chosen.length > 0 && (
          <Button
            variant="secondary"
            onClick={() => setRequest({ handle: "" })}
          >
            View sources
          </Button>
        )}
        {suggestions.length > 0 && (
          <details className="as-details">
            <summary>Follow-up questions</summary>
            <div className="as-actions">
              {suggestions.map((p) => (
                <button
                  type="button"
                  key={p.id}
                  className="as-suggest"
                  onClick={() => ask(p)}
                >
                  {p.label}
                </button>
              ))}
            </div>
          </details>
        )}
      </div>
      {request && (
        <SourceDialog
          org={org}
          rows={resolved.data}
          onClose={() => {
            if (resolved.error) block(true);
            setRequest(null);
          }}
        />
      )}
    </section>
  );
}
export function ActiveTurn({
  org,
  thread,
  id,
  prompts,
  ask,
  startRefresh,
  after,
}: {
  org: string;
  thread: string;
  id: string;
  prompts: Guided[];
  ask: (v: Guided) => void;
  startRefresh: (t: Turn) => void;
  after: () => void;
}) {
  const base =
    "/organizations/" +
    encodeURIComponent(org) +
    "/assistant/threads/" +
    encodeURIComponent(thread) +
    "/turns/" +
    encodeURIComponent(id);
  const load = usePrivateGet<Turn>(
      validId(id) && validId(thread) ? base : null,
      turnPoll,
    ),
    cmd = useCommand();
  const t = load.data,
    live = useUntil(t?.expires_at);
  if (load.error)
    return <ReadProblem error={load.error} retry={load.refresh} />;
  if (!t) return <p role="status">Loading private question…</p>;
  if (t.id !== id || t.thread_id !== thread)
    return (
      <p role="alert">
        This question does not match the selected conversation.
      </p>
    );
  if (!live || t.state === "expired")
    return (
      <p role="status" className="as-warn">
        Source expired. The answer and question are no longer available.
      </p>
    );
  if (
    cmd.error instanceof ApiFailure &&
    [401, 403, 404, 410].includes(cmd.error.status)
  )
    return <ReadProblem error={cmd.error} />;
  const isActive = activeState(t.state);
  return (
    <article className="as-card" aria-label="Selected question">
      <div className="as-row">
        <div className="as-kicker">Private question</div>
        <span role="status" className="as-pill">
          {t.state === "ready" && !t.answer
            ? t.error_code === "REPORT_EVIDENCE_CHANGED"
              ? "Source changed"
              : "Source unavailable"
            : statusText[t.state] || "State unavailable"}
        </span>
      </div>
      {t.question && <h2 className="as-question">{t.question}</h2>}
      <p className="as-meta">
        {scopeLabel(t.scope || {})} ·{" "}
        {t.scope?.snapshot_id
          ? "From a captured report"
          : "Current evidence at the time of the question"}
      </p>
      {isActive ? (
        <>
          <p>
            {t.state === "queued"
              ? "Waiting for a worker. No financial answer has been produced."
              : "Reviewing authorized evidence. The answer is shown only after verification."}
          </p>
          <Button
            disabled={cmd.busy}
            variant="secondary"
            onClick={() =>
              void cmd.run(
                "cancel:" + t.id + ":" + t.version,
                ([key], signal) =>
                  mutation(
                    base + "/cancel",
                    "POST",
                    {},
                    key,
                    signal,
                    t.version,
                  ),
                () => {
                  load.refresh();
                  after();
                },
              )
            }
          >
            Cancel question
          </Button>
        </>
      ) : t.state === "canceled" ? (
        <p>The question was canceled. No result was published.</p>
      ) : t.state === "failed" ? (
        <p className="as-warn" role="alert">
          {t.error_code
            ? human(t.error_code)
            : "No verified result was produced."}
        </p>
      ) : t.error_code === "REPORT_EVIDENCE_CHANGED" ? (
        <p role="alert" className="as-warn">
          Source changed. The old answer is hidden; review a new question to get
          current evidence.
        </p>
      ) : t.state === "ready" && t.answer ? (
        <Completed
          key={t.id + ":" + t.version}
          org={org}
          t={t}
          base={base}
          prompts={prompts}
          ask={ask}
          refresh={load.refresh}
        />
      ) : (
        <p className="as-warn">No verified answer is available.</p>
      )}
      {!isActive && t.question && (
        <button
          className="as-quiet"
          type="button"
          onClick={() => startRefresh(t)}
        >
          Refresh as new question
        </button>
      )}
      <details className="as-details">
        <summary>Scope and retention</summary>
        <p>
          Created {t.created_at}. Expires {t.expires_at}.{" "}
          {t.finished_at ? "Finished " + t.finished_at + ". " : ""}This answer
          is not refreshed in place.
        </p>
      </details>
      {cmd.error && (
        <ReadProblem
          error={cmd.error}
          retry={() => {
            cmd.clear();
            load.refresh();
          }}
        />
      )}
    </article>
  );
}
