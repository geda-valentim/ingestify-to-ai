const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const ts = require("typescript");

const read = (file) => fs.readFileSync(path.join(__dirname, "..", file), "utf8");

// The page asked for a lifetime and never sent it, so every key was created without expiry.
// Checked first: this is what fails on the page as it was.
const page = read("app/api-keys/page.tsx");
assert.match(page, /buildApiKeyRequest\(newKeyName, expiresInDays, newKeyProject\)/, "the page sends the lifetime typed");
assert.match(page, /disabled=\{[^}]*expiryInvalid[^}]*\}/, "Create Key is blocked while the lifetime is invalid");
assert.match(page, /\{expiryInvalid \? \(\s*<p[^>]*role="alert"/, "the field says why");
assert.match(page, /onSuccess: \(data\) => \{[^}]*setExpiresInDays\(DEFAULT_EXPIRY_DAYS\)/, "back to the default after creating");
assert.doesNotMatch(page, /parseInt\(/, "the field keeps the raw text");
assert.equal(page.match(/createMutation\.mutate\(/g).length, 1, "no other path creates a key");

const compiled = ts.transpileModule(read("lib/api-key-create.ts"), {
  compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2020 },
}).outputText;
const scope = { exports: {} };
vm.runInNewContext(compiled, scope);
const { buildApiKeyRequest, DEFAULT_EXPIRY_DAYS } = scope.exports;

assert.equal(DEFAULT_EXPIRY_DAYS, "30");
for (const [text, days] of [["30", 30], ["1", 1], ["365", 365]]) {
  assert.deepEqual({ ...buildApiKeyRequest("ci", text, null) }, { name: "ci", expires_in_days: days });
}

// No request at all: neither NaN nor a missing lifetime ("never expires") reaches the API
for (const text of ["", " ", "0", "366", "1.5", "30.0", "-1", "1e2", "12abc", "NaN"]) {
  assert.equal(buildApiKeyRequest("ci", text, null), null, `"${text}" is refused`);
}

// The project binding goes along, by id or by name
assert.deepEqual({ ...buildApiKeyRequest("ci", "30", { id: "p1", name: "Reports" }) },
  { name: "ci", expires_in_days: 30, project_id: "p1" });
assert.deepEqual({ ...buildApiKeyRequest("ci", "30", { id: null, name: "Reports" }) },
  { name: "ci", expires_in_days: 30, project: "Reports" });
console.log("api-key-create ok");
