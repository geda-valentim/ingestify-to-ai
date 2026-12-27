const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const ts = require("typescript");

// The create form of an API key (lib/api-key-create.ts): what is refused and what is sent.
const compiled = ts.transpileModule(fs.readFileSync(path.join(__dirname, "../lib/api-key-create.ts"), "utf8"), {
  compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2020 },
}).outputText;
const scope = { exports: {} };
vm.runInNewContext(compiled, scope);
const { buildApiKeyRequest, expiryError, isProjectFound, isScopeIgnored, EMPTY_API_KEY_DRAFT } = scope.exports;
const build = (fields) => {
  const request = buildApiKeyRequest({ ...EMPTY_API_KEY_DRAFT, name: "ci", ...fields });
  return request && { ...request };
};

// An untouched form is full access for 30 days: no scope field, the request sent before scopes
assert.deepEqual(build({}), { name: "ci", expires_in_days: 30 });
for (const [expiry, days] of [["1", 1], ["365", 365]]) {
  assert.deepEqual(build({ expiry }), { name: "ci", expires_in_days: days });
  assert.equal(expiryError(expiry), null);
}

// No request at all: neither NaN nor a missing lifetime ("never expires") reaches the API
for (const expiry of ["", " ", "0", "366", "1.5", "30.0", "-1", "1e2", "12abc", "NaN"]) {
  assert.equal(build({ expiry }), null, `"${expiry}" is refused`);
  assert.equal(expiryError(expiry), "Enter a whole number of days from 1 to 365");
}
assert.equal(build({ name: "" }), null);

assert.deepEqual(build({ scope: "transcription" }), { name: "ci", expires_in_days: 30, scope: "transcription" });

// The project binding goes along, by id or by name
assert.deepEqual(build({ project: { id: "p1", name: "Reports" } }),
  { name: "ci", expires_in_days: 30, project_id: "p1" });
assert.deepEqual(build({ project: { id: null, name: "Reports" } }),
  { name: "ci", expires_in_days: 30, project: "Reports" });

// An API that ignores `scope` creates a full-access key: it must not pass for a limited one
assert.equal(isScopeIgnored("transcription", { scope: "transcription" }), false);
assert.equal(isScopeIgnored("transcription", {}), true);
assert.equal(isScopeIgnored("transcription", { scope: null }), true);
assert.equal(isScopeIgnored(undefined, {}), false);
assert.equal(isScopeIgnored(null, { scope: null }), false);

// The project field finding the typed name is not an edit; any other change of project is
const typed = { id: null, name: "reports" };
assert.equal(isProjectFound(typed, { id: "p1", name: "Reports" }), true);
assert.equal(isProjectFound(typed, { id: "p2", name: "Calls" }), false);
assert.equal(isProjectFound({ id: "p1", name: "Reports" }, { id: "p2", name: "Reports" }), false);
for (const after of [undefined, null, typed]) assert.equal(isProjectFound(typed, after), false);
assert.equal(isProjectFound(null, { id: "p1", name: "Reports" }), false);
console.log("api-key-create ok");
