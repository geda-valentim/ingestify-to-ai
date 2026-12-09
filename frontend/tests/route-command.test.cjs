const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const ts = require("typescript");

// The routes set line and the tier values of /admin/routing (lib/route-command.ts):
// it must round-trip through backend/shared/engines/routing.py parse_step / parse_tier.
const source = fs.readFileSync(path.join(__dirname, "../lib/route-command.ts"), "utf8");
const compiled = ts.transpileModule(source, {
  compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2020 },
}).outputText;
const scope = { exports: {} };
vm.runInNewContext(compiled, scope);
const m = scope.exports;

const CLI = "engines";
const engine = (slug, adapter_type = "modal") => ({ id: `${slug}-id`, slug, adapter_type });
const base = {
  feature: "vision",
  implicit: false,
  state: "active",
  version: 3,
  updated_at: null,
  updated_by: null,
  on_no_engine: "hold",
  fail_after_seconds: null,
  max_attempts: 3,
  remote_allowed_for: "admins",
  user_period_limit_usd: null,
  remote_data_notice: null,
  dispatcher_fallback: "local_direct",
  dispatcher_down_seconds: 120,
  max_wait_seconds: null,
};

// A route from before spec 0025 (CA2): the same line as before, no tier option
const old = {
  ...base,
  steps: [
    { engine_ids: ["l"], engines: [engine("local", "local")], group_strategy: "priority" },
    { engine_ids: ["m1", "m2"], engines: [engine("modal_1"), engine("modal_2")], group_strategy: "priority", when: { min_backlog: 15 } },
  ],
};
assert.equal(
  m.routeSetCommand(CLI, old),
  'engines routes set vision --step local --step "modal_1,modal_2 min_backlog=15"',
);
assert.equal(m.routeHasTierConfig(old), false);
assert.equal(m.routeHasTierConfig({ ...old, tiers: {} }), false);
assert.equal(m.routeHasTierConfig({ ...old, tiers: { flex: {} } }), false);

// The spec's §4.3 route: routes set replaces the whole route, so the line keeps
// tiers, every per-tier rule and the route-wide --tier values
const tiered = {
  ...base,
  max_wait_seconds: 7200,
  tiers: { priority: { cap_weight: "2.5" }, flex: { max_wait_seconds: 43200 } },
  steps: [
    old.steps[0],
    {
      ...old.steps[1],
      tiers: ["standard", "priority", "flex"],
      tier_rules: {
        flex: { when: { min_backlog: 1, min_wait_seconds: 0 }, remote_queue_ahead: 2 },
        priority: { when: { min_backlog: 1 } },
      },
    },
  ],
};
assert.equal(
  m.routeSetCommand(CLI, tiered),
  "engines routes set vision --step local " +
    '--step "modal_1,modal_2 min_backlog=15 tiers=standard,priority,flex rule.priority.min_backlog=1 ' +
    'rule.flex.min_wait=0 rule.flex.min_backlog=1 rule.flex.remote_queue_ahead=2" ' +
    '--max-wait 7200 --tier "priority cap_weight=2.5" --tier "flex max_wait=43200"',
);
assert.equal(m.routeHasTierConfig(tiered), true);
// A step's tiers alone count as tier config
assert.equal(m.routeHasTierConfig({ ...old, steps: [old.steps[0], { ...old.steps[1], tiers: ["standard"] }] }), true);

// Effective values: routing.TIER_CAP_WEIGHT / tier_wait_limit_seconds
assert.equal(JSON.stringify(m.tierCapWeight(old, "priority")), JSON.stringify({ value: 2, isDefault: true }));
assert.equal(JSON.stringify(m.tierCapWeight(old, "standard")), JSON.stringify({ value: 1, isDefault: true }));
assert.equal(JSON.stringify(m.tierCapWeight(old, "flex")), JSON.stringify({ value: 1, isDefault: true }));
// cap_weight is stored from a Decimal and may arrive as a string
assert.equal(JSON.stringify(m.tierCapWeight(tiered, "priority")), JSON.stringify({ value: 2.5, isDefault: false }));
assert.equal(JSON.stringify(m.tierMaxWait(old, "standard")), JSON.stringify({ seconds: 21600, isDefault: true }));
assert.equal(JSON.stringify(m.tierMaxWait(old, "flex")), JSON.stringify({ seconds: 43200, isDefault: true }));
// priority and standard take the route's own limit; flex keeps 12 h unless the route sets it
assert.equal(JSON.stringify(m.tierMaxWait(tiered, "priority")), JSON.stringify({ seconds: 7200, isDefault: false }));
assert.equal(JSON.stringify(m.tierMaxWait({ ...tiered, tiers: null }, "flex")), JSON.stringify({ seconds: 43200, isDefault: true }));
assert.equal(JSON.stringify(m.tierMaxWait({ ...tiered, tiers: { flex: { max_wait_seconds: 3600 } } }, "flex")), JSON.stringify({ seconds: 3600, isDefault: false }));

console.log("route-command ok");
