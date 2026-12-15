"use client";
import { useState, type FormEvent } from "react";
import {
  initialScope,
  scopeProblem,
  type AssistantScope,
} from "@/lib/assistant";
import { AccountPicker, Dialog } from "./controls";
import { Button } from "../ui";
export function ScopeDialog({
  org,
  timezone,
  initial,
  onApply,
  onClose,
}: {
  org: string;
  timezone: string;
  initial: AssistantScope;
  onApply: (s: AssistantScope) => void;
  onClose: () => void;
}) {
  const [draft, set] = useState<AssistantScope>(() => ({
      ...initialScope(timezone),
      ...initial,
    })),
    [captured, mode] = useState(!!initial.snapshot_id),
    [error, fail] = useState("");
  const change = (v: Partial<AssistantScope>) => {
    set((d) => ({ ...d, ...v }));
    fail("");
  };
  function submit(e: FormEvent) {
    e.preventDefault();
    const current: AssistantScope = captured
      ? { snapshot_id: (draft.snapshot_id || "").trim() }
      : { ...draft };
    if (captured && !current.snapshot_id) {
      fail("Enter the UUID of your captured report.");
      return;
    }
    if (!captured) delete current.snapshot_id;
    const issue = scopeProblem(current);
    if (issue) {
      fail(issue);
      return;
    }
    onApply(current);
  }
  return (
    <Dialog title="Financial scope" onClose={onClose}>
      <form className="as-stack" onSubmit={submit}>
        <label>
          Context
          <select
            aria-label="Context"
            className="input"
            value={captured ? "captured" : "current"}
            onChange={(e) => {
              mode(e.target.value === "captured");
              fail("");
            }}
          >
            <option value="current">Current workspace</option>
            <option value="captured">Captured report</option>
          </select>
        </label>
        {captured ? (
          <>
            <label>
              Report snapshot ID
              <input
                className="input"
                value={draft.snapshot_id || ""}
                onChange={(e) => change({ snapshot_id: e.target.value })}
                placeholder="Paste your existing snapshot UUID"
                maxLength={36}
              />
            </label>
            <p>
              The original capture fixes the period and accounts. Its access and
              expiry are checked again when used.
            </p>
          </>
        ) : (
          <>
            <div className="as-dates">
              <label>
                From (inclusive)
                <input
                  required
                  className="input"
                  type="date"
                  value={draft.from || ""}
                  onChange={(e) => change({ from: e.target.value })}
                />
              </label>
              <label>
                To (exclusive)
                <input
                  required
                  className="input"
                  type="date"
                  value={draft.to_exclusive || ""}
                  onChange={(e) => change({ to_exclusive: e.target.value })}
                />
              </label>
            </div>
            <p>Dates follow {timezone}. The current day can be partial.</p>
            <label>
              Currency display
              <select
                aria-label="Currency display"
                className="input"
                value={draft.display || "native"}
                onChange={(e) =>
                  change({ display: e.target.value as "native" | "base_flow" })
                }
              >
                <option value="native">Native currencies, kept separate</option>
                <option value="base_flow">Historical base flows only</option>
              </select>
            </label>
            <AccountPicker
              org={org}
              ids={draft.account_id || []}
              onChange={(account_id) => change({ account_id })}
            />
            <details>
              <summary>Additional scope for a specific question</summary>
              <div className="as-stack as-inset">
                <label>
                  Obligation as-of date
                  <input
                    className="input"
                    type="date"
                    value={draft.as_of || ""}
                    onChange={(e) => change({ as_of: e.target.value })}
                  />
                </label>
                <p>
                  Obligations are organization-wide and native. An as-of date
                  does not rewind historical knowledge.
                </p>
                <label>
                  Comparison metric
                  <select
                    aria-label="Comparison metric"
                    className="input"
                    value={draft.metric || ""}
                    onChange={(e) => change({ metric: e.target.value })}
                  >
                    <option value="">Report default</option>
                    <option value="net">Cash flow net</option>
                    <option value="revenue">Operating revenue</option>
                    <option value="expense">Operating expense</option>
                    <option value="surplus">Operating surplus</option>
                  </select>
                </label>
                <label>
                  Existing rule suggestion ID
                  <input
                    className="input"
                    maxLength={36}
                    value={draft.suggestion_id || ""}
                    onChange={(e) => change({ suggestion_id: e.target.value })}
                  />
                </label>
                <label>
                  Transaction ID for FX or rule details
                  <input
                    className="input"
                    maxLength={36}
                    value={draft.transaction_id || ""}
                    onChange={(e) => change({ transaction_id: e.target.value })}
                  />
                </label>
              </div>
            </details>
          </>
        )}
        {error && (
          <p role="alert" className="as-warn">
            {error}
          </p>
        )}
        <Button type="submit">Apply scope</Button>
      </form>
    </Dialog>
  );
}
