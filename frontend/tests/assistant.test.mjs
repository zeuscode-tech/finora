import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import ts from "typescript";
const file = readFileSync(
  new URL("../src/lib/assistant.ts", import.meta.url),
  "utf8",
);
const js = ts.transpileModule(file, {
  compilerOptions: {
    target: ts.ScriptTarget.ES2022,
    module: ts.ModuleKind.ESNext,
  },
}).outputText;
const {
  factValue,
  scopeProblem,
  initialScope,
  asDate,
  modeName,
  validId,
  reviewedScope,
  scopedQuery,
  safeSourceHref,
  activeState,
  isFutureExpiry,
  unicodeLength,
  pagePath,
  scopeLabel,
  failureMessage,
  factKind,
} = await import(
  "data:text/javascript;base64," + Buffer.from(js).toString("base64")
);
const org = "11111111-1111-4111-8111-111111111111",
  other = "22222222-2222-4222-8222-222222222222",
  p = "/o/" + org + "/reports/cash-flow";
test("native money preserves signed large and high-precision decimals without floating-point arithmetic", () => {
  for (const [val, unit, expect] of [
    ["1090.00", "USD", "USD 1090.00"],
    ["-0.001", "KWD", "KWD -0.001"],
    ["999999999999999999999", "JPY", "JPY 999999999999999999999"],
    ["0.00000000000001", "rate", "0.00000000000001 rate"],
    ["-12.30", "percent", "-12.30%"],
  ])
    assert.equal(factValue(val, unit), expect);
});
test("null, unknown and noncanonical authoritative numbers do not become a zero or a rendered claim", () => {
  for (const [val, unit] of [
    [null, "USD"],
    [42, "USD"],
    ["4e2", "USD"],
    ["Infinity", "percent"],
    ["1.5", "count"],
    ["2", "anything"],
    ["", "USD"],
  ])
    assert.equal(factValue(val, unit), "Not available");
  assert.equal(factValue("0.00", "USD"), "USD 0.00");
  assert.equal(factKind("known_subtotal"), "Known subtotal only");
});
test("bounded status, dates and counts are escaped text and explicit units", () => {
  assert.equal(factValue("pending_review", "state"), "pending_review");
  assert.equal(factValue("12", "count"), "12 count");
  assert.equal(factValue("2026-02-31", "date"), "Not available");
  assert.equal(factValue("2026-02-28", "date"), "2026-02-28");
});
test("scope dates use the workspace timezone, not the computer timezone", () => {
  const at = new Date("2026-03-01T05:30:00Z");
  assert.equal(initialScope("America/Los_Angeles", at).from, "2026-02-01");
  assert.equal(initialScope("Asia/Bishkek", at).from, "2026-03-01");
  assert.equal(
    initialScope("America/Los_Angeles", at).to_exclusive,
    "2026-03-01",
  );
});
test("scope date window counts civil dates across DST and validates both boundaries", () => {
  for (const [from, to_exclusive] of [
    ["2026-03-08", "2026-03-09"],
    ["2024-02-29", "2025-03-01"],
  ])
    assert.equal(scopeProblem({ from, to_exclusive }), "");
  for (const [from, to_exclusive] of [
    ["2025-02-29", "2025-03-01"],
    ["2026-01-02", "2026-01-02"],
    ["2026-01-01", "2027-01-03"],
  ])
    assert.ok(scopeProblem({ from, to_exclusive }));
  assert.equal(asDate("2026-3-01"), false);
});
test("all accounts is represented by omitted account_id; explicit selection is unique and bounded", () => {
  const s = initialScope("UTC", new Date("2026-03-12T11:00:00Z"));
  assert.equal("account_id" in reviewedScope(s), false);
  assert.equal(scopeProblem({ ...s, account_id: [org, org] }).length > 0, true);
  assert.equal(
    scopeProblem({ ...s, account_id: Array.from({ length: 51 }, () => org) })
      .length > 0,
    true,
  );
  assert.deepEqual(
    reviewedScope({ ...s, account_id: [other, org] }).account_id,
    [org, other],
  );
  assert.equal(
    scopedQuery({ ...s, account_id: [org, other] }).split("account_id=").length,
    3,
  );
});
test("captured scope cannot quietly carry current filters", () => {
  const s = reviewedScope({
    snapshot_id: other,
    from: "2026-01-01",
    account_id: [org],
    display: "base_flow",
  });
  assert.deepEqual(s, { snapshot_id: other });
  assert.equal(scopeLabel(s), "Captured report");
  assert.ok(scopeProblem({ snapshot_id: "old" }));
});
test("source navigation stays in the requested workspace and only uses audited read routes", () => {
  for (const raw of [
    p,
    p + "?from=2026-01-01&to_exclusive=2026-02-01&account_id=" + other,
    p + "?snapshot=" + other,
    "/o/" + org + "/transactions/" + other,
    "/o/" + org + "/automation/rules",
  ])
    assert.equal(safeSourceHref(org, raw), raw);
  for (const raw of [
    "https://example.org/",
    p.replace(org, other),
    "/o/" + org + "/transactions/new",
    "/o/" + org + "/reports/exports/" + other,
    p + "?next=unrelated",
    p + "?account_id=bad",
    p + "?as_of=2025-02-30",
    p + "?snapshot=" + other + "&display=native",
    p + "?display=native&display=base_flow",
    p + "#x",
    p + "?display=native?foo",
  ])
    assert.equal(safeSourceHref(org, raw), null);
  assert.equal(validId("x"), false);
});
test("the exact protected same-org snapshot detail may be opened but never arbitrary API paths", () => {
  const ref = "/api/v1/organizations/" + org + "/reports/snapshots/" + other;
  assert.equal(safeSourceHref(org, ref), ref);
  for (const raw of [
    ref + "?extra=1",
    ref + "/download",
    ref.replace(org, other),
    "/api/v1/organizations/" + org + "/accounts",
  ])
    assert.equal(safeSourceHref(org, raw), null);
});
test("status only identifies actual active states and expiry is fail-closed", () => {
  assert.equal(activeState("queued"), true);
  assert.equal(activeState("processing"), true);
  for (const s of ["ready", "canceled", "expired", "other"])
    assert.equal(activeState(s), false);
  assert.equal(
    isFutureExpiry("2026-01-01T02:00:00Z", Date.parse("2026-01-01T02:00:00Z")),
    false,
  );
  assert.equal(isFutureExpiry(null), false);
  assert.equal(isFutureExpiry("not a time"), false);
});
test("mode, error and quota labels never claim default provider success", () => {
  assert.equal(modeName("deterministic"), "Local evidence mode");
  assert.equal(modeName("synthetic"), "Synthetic test");
  assert.equal(modeName("unknown"), "Mode unverified");
  assert.match(failureMessage(429, "QUOTA"), /limit/);
  assert.match(failureMessage(410), /expired/);
  assert.match(failureMessage(404), /No private content/);
});
test("Unicode character count and opaque cursor encoding are not mistaken for money or URL fragments", () => {
  assert.equal(unicodeLength("a🙂b"), 3);
  const next = pagePath("/private", "abc+/=");
  assert.equal(new URLSearchParams(next.split("?")[1]).get("cursor"), "abc+/=");
});
