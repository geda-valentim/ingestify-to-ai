const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const ts = require("typescript");

// Service tiers on the upload form and the job badge (lib/service-tier.ts, spec 0025).
const load = (file) => {
  const source = fs.readFileSync(path.join(__dirname, "..", file), "utf8");
  const compiled = ts.transpileModule(source, {
    compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2020 },
  }).outputText;
  const scope = { exports: {} };
  vm.runInNewContext(compiled, scope);
  return scope.exports;
};
const m = load("lib/service-tier.ts");
const plain = (v) => JSON.parse(JSON.stringify(v));

// Compatibility: the default (auto, or nothing) adds no field, so the request is the
// one sent before tiers existed, on every endpoint.
for (const tier of [undefined, null, "auto"]) {
  assert.deepEqual(plain(m.serviceTierFields(tier)), []);
  assert.deepEqual(plain(m.serviceTierFields(tier, { waitsByDefault: true })), []);
}
assert.deepEqual(plain(m.serviceTierFields("standard")), [["service_tier", "standard"]]);
assert.deepEqual(plain(m.serviceTierFields("priority", { waitsByDefault: true })), [["service_tier", "priority"]]);
assert.deepEqual(plain(m.serviceTierFields("flex")), [["service_tier", "flex"]]);
// CA7: describe/ocr wait by default and the API refuses flex with wait=true
assert.deepEqual(plain(m.serviceTierFields("flex", { waitsByDefault: true })), [["service_tier", "flex"], ["wait", "false"]]);

// Priority: the permission the API checks; admins hold it
assert.equal(m.canRequestPriority(null), false);
assert.equal(m.canRequestPriority({ is_admin: false, permissions: [] }), false);
assert.equal(m.canRequestPriority({ is_admin: false, permissions: ["engines.remote.use"] }), false);
assert.equal(m.canRequestPriority({ is_admin: false, permissions: ["engines.service_tier.priority"] }), true);
assert.equal(m.canRequestPriority({ is_admin: true }), true);

// A stored tier reads standard when null (jobs from before spec 0025) or unknown
assert.equal(m.effectiveServiceTier(null), "standard");
assert.equal(m.effectiveServiceTier(undefined), "standard");
assert.equal(m.effectiveServiceTier("bogus"), "standard");
assert.equal(m.effectiveServiceTier("flex"), "flex");
assert.equal(m.effectiveServiceTier("priority"), "priority");
// The job list badges only what changes scheduling: standard is every job with tiers off
assert.equal(m.showsServiceTierBadge(null), false);
assert.equal(m.showsServiceTierBadge("standard"), false);
assert.equal(m.showsServiceTierBadge("flex"), true);
assert.equal(m.showsServiceTierBadge("priority"), true);

// The toast explains an applied tier that is not the one picked (CA3: tiers off)
assert.equal(m.appliedTierNote("auto", "standard"), null);
assert.equal(m.appliedTierNote(undefined, "standard"), null);
assert.equal(m.appliedTierNote("flex", "flex"), null);
assert.equal(m.appliedTierNote("flex", undefined), null);
assert.equal(m.appliedTierNote("flex", "standard"), "Runs as standard (asked for flex)");
assert.equal(m.appliedTierNote("priority", "standard"), "Runs as standard (asked for priority)");

// The API client sends the fields through this helper on /upload, /convert and /images/*
const api = fs.readFileSync(path.join(__dirname, "../lib/api.ts"), "utf8");
assert.equal((api.match(/serviceTierFields\(request\.service_tier/g) || []).length, 3);
assert.match(api, /const waitsByDefault = !faces && !full && !analyze;/);

console.log("service-tier ok");
