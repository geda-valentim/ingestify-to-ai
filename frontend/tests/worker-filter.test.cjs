const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const ts = require("typescript");

// The job list's admin-only Worker filter: options from GET /admin/engines/workers,
// a choice is {engine, worker} in one <select> value.
const source = fs.readFileSync(path.join(__dirname, "../lib/worker-filter.ts"), "utf8");
const compiled = ts.transpileModule(source, {
  compilerOptions: { module: ts.ModuleKind.CommonJS },
}).outputText;
const scope = { exports: {} };
vm.runInNewContext(compiled, scope);
const { ALL_WORKERS, encodeWorkerChoice, decodeWorkerChoice, workerGroups, workerChoiceLabel } = scope.exports;
const plain = (value) => JSON.parse(JSON.stringify(value)); // the vm realm has its own Array/Object

const none = { engine: null, worker: null };
assert.equal(encodeWorkerChoice(none), ALL_WORKERS);
assert.deepEqual(plain(decodeWorkerChoice(ALL_WORKERS)), none);
for (const choice of [
  { engine: "local", worker: null },
  { engine: "modal_1", worker: "ta-01KXYZ" },
  { engine: "local", worker: "ingestify-audio@1ad415816d41" },
  { engine: null, worker: "odd|label:with,chars" },
]) {
  assert.deepEqual(plain(decodeWorkerChoice(encodeWorkerChoice(choice))), choice);
}
// Garbage in the value is no filter, never a crash
assert.deepEqual(plain(decodeWorkerChoice("not json")), none);
assert.deepEqual(plain(decodeWorkerChoice("[1,2]")), none);

const data = {
  engines: [
    { engine: "local", engine_name: "Local", adapter_type: "local", attempts: 5, jobs: 3,
      workers: [{ worker: "ingestify-audio@aaa", attempts: 5, jobs: 3, last_attempt_at: null }] },
    { engine: "modal_1", engine_name: "Modal 1", adapter_type: "modal", attempts: 0, jobs: 0, workers: [] },
  ],
  truncated: false,
};
const groups = plain(workerGroups(data, none));
assert.deepEqual(groups.map((g) => g.label), ["Local", "modal_1"]);
// Every engine is selectable as a whole (an <optgroup> label is not)
assert.deepEqual(plain(decodeWorkerChoice(groups[0].options[0].value)), { engine: "local", worker: null });
assert.deepEqual(plain(decodeWorkerChoice(groups[0].options[1].value)), { engine: "local", worker: "ingestify-audio@aaa" });
assert.match(groups[0].options[1].label, /ingestify-audio@aaa \(3 jobs na plataforma\)/);
assert.equal(groups[1].options.length, 1);

// A choice the period no longer lists (shared link, quiet container) stays visible
const gone = { engine: "modal_2", worker: "ta-old" };
const withGone = plain(workerGroups(data, gone));
assert.equal(withGone.length, 3);
assert.deepEqual(withGone[2], { label: "Seleção atual", options: [{ value: encodeWorkerChoice(gone), label: "modal_2 · ta-old" }] });
// ...but is not duplicated when listed, and the options still load before the data does
assert.equal(plain(workerGroups(data, { engine: "local", worker: null })).length, 2);
assert.equal(plain(workerGroups(undefined, gone)).length, 1);

assert.equal(workerChoiceLabel({ engine: "local", worker: null }), "local");
assert.equal(workerChoiceLabel({ engine: null, worker: "ta-1" }), "ta-1");
assert.equal(workerChoiceLabel(none), "Todos");

console.log("worker-filter: ok");

// owner=all: only for whoever may use the Worker filter; anything else is "me"
const { parseOwnerScope, isForeignJob, ownerHint } = scope.exports;
assert.equal(parseOwnerScope("all", true), "all");
assert.equal(parseOwnerScope("all", false), "me");
assert.equal(parseOwnerScope("everyone", true), "me");
assert.equal(parseOwnerScope(null, true), "me");
// A row is foreign only when `owner` came back and is not the caller
assert.equal(isForeignJob(undefined, "u1"), false);
assert.equal(isForeignJob({ id: "u1" }, "u1"), false);
assert.equal(isForeignJob({ id: "u2" }, "u1"), true);
assert.equal(isForeignJob(null, "u1"), true);
assert.equal(isForeignJob({ id: "u1" }, null), true);
// The hint: a worker picked while the list is still the admin's own jobs
assert.equal(ownerHint("me", { engine: "local", worker: null }), true);
assert.equal(ownerHint("all", { engine: "local", worker: null }), false);
assert.equal(ownerHint("me", none), false);
