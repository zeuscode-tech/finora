/** Private, read-only assistant wire contract. No model HTML, money arithmetic or arbitrary link resolver. */
export type Guided = { id: string; label: string; prompt: string };
export type Capabilities = {
  enabled: boolean;
  mode: string;
  external_enabled: boolean;
  role: string;
  has_accounts?: boolean;
  intents: Guided[];
  limits: Record<string, number>;
};
export type AssistantScope = {
  from?: string;
  to_exclusive?: string;
  account_id?: string[];
  display?: "native" | "base_flow";
  as_of?: string;
  snapshot_id?: string;
  suggestion_id?: string;
  transaction_id?: string;
  metric?: string;
};
export type PrivatePage<T> = {
  items: T[];
  total: number;
  next_cursor?: string | null;
};
export type Thread = {
  id: string;
  version: number;
  etag?: string;
  created_at: string;
  expires_at: string;
  title: string;
  state: string;
  turn_count: number;
};
export type Fact = {
  key: string;
  metric: string;
  label?: string;
  value: string | null;
  unit: string;
  status: string;
  kind: string;
  reason_codes: string[];
  scope: Record<string, unknown>;
  policy: string;
  data_revision: number;
  handle?: string;
  reference?: string | { handle?: string };
};
export type Answer = {
  outcome: string;
  intent: string;
  provider_mode: string;
  fallback_code: string | null;
  summary: string;
  blocks: { fact_key?: string; template: string }[];
  next_questions: string[];
  facts?: Fact[];
  scope?: Record<string, unknown>;
  status?: string;
  reason_codes?: string[];
  limitations?: string[];
};
export type Turn = {
  id: string;
  thread_id: string;
  version: number;
  state: string;
  created_at: string;
  expires_at: string;
  finished_at?: string | null;
  question?: string | null;
  scope: AssistantScope;
  answer: Answer | null;
  facts?: Fact[];
  error_code?: string | null;
};
export type Source = {
  href?: string;
  metric?: string;
  source_mode?: string;
  revision?: number;
  data_revision?: number;
  selector?: Record<string, unknown>;
  fact_key?: string;
  label?: string;
  handle?: string;
};
export type Attention = {
  items: {
    rule: string;
    href?: string;
    threshold: string | number | Record<string, string | number>;
    scope: Record<string, unknown>;
    metric: string;
    value: string | null;
    unit: string;
    fact_key: string;
    status: string;
    reason_codes: string[];
  }[];
  scope: Record<string, unknown>;
  status: string;
  reason_codes: string[];
};
const uuid = /^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$/i;
export function validId(id: unknown): id is string {
  return typeof id === "string" && uuid.test(id);
}
export function assistantApi(org: string) {
  return "/organizations/" + encodeURIComponent(org) + "/assistant";
}
export function pagePath(path: string, cursor: string | null) {
  const params = new URLSearchParams({ limit: "25" });
  if (cursor) params.set("cursor", cursor);
  return path + "?" + params.toString();
}
export function unicodeLength(s: string) {
  return Array.from(s).length;
}
export const human = (s: string | undefined | null) =>
  s ? s.replaceAll("_", " ").replaceAll(".", " / ") : "Not supplied";
export function modeName(mode: string | undefined) {
  switch (mode) {
    case "deterministic":
    case "local":
    case "local_evidence":
      return "Local evidence mode";
    case "synthetic":
    case "synthetic_test":
      return "Synthetic test";
    case "external":
    case "external_model":
    case "external_synthetic":
      return "External model";
    default:
      return "Mode unverified";
  }
}
export function asDate(s: unknown) {
  if (typeof s !== "string" || !/^\d{4}-\d{2}-\d{2}$/.test(s)) return false;
  const n = Date.parse(s + "T00:00:00Z");
  return Number.isFinite(n) && new Date(n).toISOString().slice(0, 10) === s;
}
/** Civil dates only. The server, not the browser, owns economic/knowledge cutoffs and all money. */
export function initialScope(
  timezone: string,
  now: Date = new Date(),
): AssistantScope {
  const p = new Intl.DateTimeFormat("en-US", {
    timeZone: timezone,
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
  }).formatToParts(now);
  const get = (type: string) => p.find((v) => v.type === type)!.value;
  const d = get("year") + "-" + get("month") + "-" + get("day");
  const next = new Date(d + "T00:00:00Z");
  next.setUTCDate(next.getUTCDate() + 1);
  return {
    from: d.slice(0, 8) + "01",
    to_exclusive: next.toISOString().slice(0, 10),
    account_id: [],
    display: "native",
  };
}
export function scopeProblem(s: AssistantScope) {
  if (s.snapshot_id)
    return !validId(s.snapshot_id)
      ? "Enter the UUID of your captured report."
      : "";
  if (!asDate(s.from) || !asDate(s.to_exclusive))
    return "Enter valid start and end dates.";
  const days =
    (Date.parse(s.to_exclusive! + "T00:00:00Z") -
      Date.parse(s.from! + "T00:00:00Z")) /
    86400000;
  if (days <= 0 || days > 366)
    return "Choose 1–366 local calendar days; the end date is excluded.";
  if (s.as_of && !asDate(s.as_of)) return "Enter a valid as-of date.";
  if (
    s.account_id &&
    (!Array.isArray(s.account_id) ||
      s.account_id.length > 50 ||
      !s.account_id.every(validId) ||
      new Set(s.account_id).size !== s.account_id.length)
  )
    return "Select up to 50 different accounts.";
  if (
    (s.suggestion_id && !validId(s.suggestion_id)) ||
    (s.transaction_id && !validId(s.transaction_id))
  )
    return "Use a valid existing source UUID.";
  if (s.display && s.display !== "native" && s.display !== "base_flow")
    return "Choose native groups or historical base flows.";
  return "";
}
export function reviewedScope(s: AssistantScope): AssistantScope {
  if (s.snapshot_id) return { snapshot_id: s.snapshot_id };
  const out: AssistantScope = {};
  for (const k of [
    "from",
    "to_exclusive",
    "as_of",
    "suggestion_id",
    "transaction_id",
    "metric",
  ] as const)
    if (s[k]) out[k] = s[k];
  if (s.display) out.display = s.display;
  if (s.account_id?.length) out.account_id = Array.from(s.account_id).sort();
  return out;
}
export function scopedQuery(s: AssistantScope) {
  const q = new URLSearchParams();
  for (const k of [
    "from",
    "to_exclusive",
    "as_of",
    "display",
    "snapshot_id",
    "transaction_id",
    "suggestion_id",
    "metric",
  ] as const)
    if (s[k]) q.set(k, s[k]!);
  for (const id of s.account_id || []) q.append("account_id", id);
  return q.toString();
}
export function scopeLabel(s: AssistantScope) {
  if (s.snapshot_id) return "Captured report";
  const n = s.account_id?.length || 0;
  return (
    (s.from && s.to_exclusive
      ? s.from + " to " + s.to_exclusive + " (exclusive)"
      : "Workspace period") +
    " · " +
    (n ? n + " selected account" + (n === 1 ? "" : "s") : "All accounts") +
    " · " +
    (s.display === "base_flow" ? "Historical base flows" : "Native currencies")
  );
}
const decimal = /^-?(?:0|[1-9]\d*)(?:\.\d+)?$/;
export function factValue(raw: unknown, unit: unknown): string {
  if (
    typeof raw !== "string" ||
    !raw ||
    raw.length > 200 ||
    typeof unit !== "string" ||
    !unit
  )
    return "Not available";
  if (/^[A-Z]{3}$/.test(unit))
    return decimal.test(raw) ? unit + " " + raw : "Not available";
  if (unit === "percent" || unit === "%")
    return decimal.test(raw) ? raw + "%" : "Not available";
  if (unit === "date") return asDate(raw) ? raw : "Not available";
  if (unit === "count")
    return /^\d+$/.test(raw) ? raw + " count" : "Not available";
  if (unit === "rate" || unit === "ratio" || unit === "decimal")
    return decimal.test(raw) ? raw + " " + unit : "Not available";
  // Server-owned categorical/date-time fields only; unknown units and active content are not trusted.
  if (
    [
      "state",
      "code",
      "enum",
      "status",
      "label",
      "boolean",
      "text",
      "policy",
      "timestamp",
      "datetime",
      "identifier",
      "unit",
    ].includes(unit) &&
    /^[\p{L}\p{N} _.:+,/()\-]{1,200}$/u.test(raw)
  )
    return raw;
  return "Not available";
}
export function factKind(kind: string) {
  return (
    (
      {
        complete: "Complete metric",
        known_subtotal: "Known subtotal only",
        observed: "Observed evidence",
        unavailable: "Unavailable",
      } as Record<string, string>
    )[kind] || human(kind)
  );
}
export function activeState(s: string) {
  return s === "queued" || s === "processing";
}
export function isFutureExpiry(s: unknown, now: number = Date.now()) {
  return (
    typeof s === "string" &&
    Number.isFinite(Date.parse(s)) &&
    Date.parse(s) > now
  );
}
export function safeSourceHref(org: string, raw: unknown): string | null {
  if (validId(org) && typeof raw === "string") {
    const prefix = "/api/v1/organizations/" + org + "/reports/snapshots/";
    if (raw.startsWith(prefix) && validId(raw.slice(prefix.length)))
      return prefix + raw.slice(prefix.length);
  }
  if (
    !validId(org) ||
    typeof raw !== "string" ||
    raw.length > 4096 ||
    !raw.startsWith("/o/" + org + "/") ||
    /[\x00-\x20\x7f\\#]/.test(raw)
  )
    return null;
  const [path, search = ""] = raw.split("?");
  if (raw.includes("?", raw.indexOf("?") + 1) || path.includes("%"))
    return null;
  const rest = path.slice(("/o/" + org + "/").length),
    parts = rest.split("/");
  const reports = [
    "reports/cash-flow",
    "reports/operating-result",
    "reports/obligations",
  ];
  const ok =
    reports.includes(rest) ||
    [
      "overview",
      "accounts",
      "transactions",
      "obligations",
      "reconciliation",
      "exchange-rates",
      "integrations",
      "automation/rules",
      "categories",
      "imports",
    ].includes(rest) ||
    (parts.length === 2 &&
      [
        "accounts",
        "transactions",
        "obligations",
        "reconciliation",
        "imports",
      ].includes(parts[0]) &&
      validId(parts[1])) ||
    (parts[0] === "integrations" &&
      parts[1] === "connections" &&
      validId(parts[2]) &&
      (parts.length === 3 ||
        (parts[3] === "inbox" &&
          (parts.length === 4 || (parts.length === 5 && validId(parts[4]))))));
  if (!ok) return null;
  const q = new URLSearchParams(search);
  if (q.size === 0) return path;
  if (!reports.includes(rest) && rest !== "overview") return null;
  if (q.has("snapshot"))
    return q.size === 1 && validId(q.get("snapshot"))
      ? path + "?" + q.toString()
      : null;
  const seen = new Set<string>();
  for (const [k, v] of q) {
    if (seen.has(k) && k !== "account_id") return null;
    seen.add(k);
    if (
      k === "account_id"
        ? !validId(v) || q.getAll(k).length > 50
        : ["from", "to_exclusive", "as_of"].includes(k)
          ? !asDate(v)
          : k === "display"
            ? !["native", "base_flow"].includes(v)
            : k === "comparison"
              ? !["previous", "none"].includes(v)
              : k === "bucket"
                ? !["day", "week", "month"].includes(v)
                : true
    )
      return null;
  }
  return path + "?" + q.toString();
}
export function failureMessage(status: number, code: string | undefined) {
  if (status === 401) return "Your session expired. Sign in again.";
  if (status === 403 || status === 404)
    return "Access denied or private conversation unavailable. No private content is displayed.";
  if (status === 410 || code?.includes("expired"))
    return "The source or conversation has expired. Its private answer is no longer available.";
  if (status === 429 || code?.includes("quota"))
    return "Question limit reached. Wait before asking again. Existing financial records are unchanged.";
  if (status === 409 || status === 412)
    return "The reviewed version changed or a question is already active. Reload before trying again.";
  if (status >= 500)
    return "The assistant is unavailable. No answer is confirmed.";
  return "The request could not be verified. Review the scope and try again.";
}
