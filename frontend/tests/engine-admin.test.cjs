const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const ts = require("typescript");

// Engine admin actions (lib/engine-admin.ts): where each runs, who may run it,
// managed detection and the PUT bodies that must not drop fields.
const source = fs.readFileSync(path.join(__dirname, "../lib/engine-admin.ts"), "utf8");
const compiled = ts.transpileModule(source, {
  compilerOptions: { module: ts.ModuleKind.CommonJS },
}).outputText;
const scope = { exports: {} };
vm.runInNewContext(compiled, scope);
const m = scope.exports;
// The vm realm has its own Array/Object: copy through JSON before deep comparisons.
const plain = (v) => JSON.parse(JSON.stringify(v));

// Where it runs: test, test-all and reconcile go through worker-remote's control queue.
for (const a of ["activate", "pause", "reset-health", "capacity", "gpus"]) {
  assert.equal(m.ENGINE_ACTIONS[a].site, "api", a);
  assert.equal(m.executionSiteText(a), "Executa na API (imediato).");
}
for (const a of ["test", "test-all", "reconcile"]) {
  assert.equal(m.ENGINE_ACTIONS[a].site, "worker-remote", a);
  assert.match(m.executionSiteText(a), /worker-remote \(fila de controle\)/);
}
assert.match(m.executionSiteText("reconcile"), /90 s/);

// pt-BR labels.
assert.equal(m.ENGINE_ACTIONS["reset-health"].label, "Zerar saúde");
assert.equal(m.ENGINE_ACTIONS.reconcile.label, "Conciliar gasto");

// require_admin_session: effective admin only.
assert.equal(m.canRunEngineAdmin(null), false);
assert.equal(m.canRunEngineAdmin({ is_admin: false, permissions: ["engines.read"] }), false);
assert.equal(m.canRunEngineAdmin({ is_admin: true }), true);

// Local can be paused (no guard in store.set_status); no connection test or reconcile.
assert.deepEqual(plain(m.lifecycleActions({ adapter_type: "local", status: "active" })), ["pause", "reset-health"]);
assert.deepEqual(plain(m.lifecycleActions({ adapter_type: "local", status: "paused" })), ["activate", "reset-health"]);
assert.deepEqual(plain(m.lifecycleActions({ adapter_type: "modal", status: "paused" })), [
  "activate",
  "test",
  "reset-health",
  "reconcile",
]);

// Managed = any runtime profile; unknown/disabled control = unmanaged.
assert.equal(m.isManagedEngine(null), false);
assert.equal(m.isManagedEngine({ desired: {}, applied: [] }), false);
assert.equal(m.isManagedEngine({ desired: { transcription: {} }, applied: [] }), true);
assert.equal(m.isManagedEngine({ desired: {}, applied: [{}] }), true);

// Error bodies.
assert.equal(m.errorCode({ detail: { code: "RUNTIME_OPERATION_REQUIRED", message: "x" } }), "RUNTIME_OPERATION_REQUIRED");
assert.equal(m.errorCode({ detail: "LOGIN_SESSION_REQUIRED" }), "LOGIN_SESSION_REQUIRED");
assert.equal(m.errorCode({ detail: "not a code" }), null);
assert.equal(m.errorCode(null), null);
assert.deepEqual(plain(m.errorProblems({ detail: { code: "ENGINE_NOT_ACTIVATABLE", problems: ["no budget", 3] } })), [
  "no budget",
]);
assert.deepEqual(plain(m.errorProblems({ detail: "x" })), []);
assert.deepEqual(
  plain(m.errorProblems({ detail: { code: "CAPACITY_EXCEEDED", vram: ["gpu0: 17 GB > 16 GB"] } })),
  ["gpu0: 17 GB > 16 GB"],
);

// Capacity body keeps cpu / vram_override_gb; local uses gpu_ref ("" = CPU), remote gpu_type.
assert.deepEqual(
  plain(
    m.capacityBody(
      true,
      { workers: "2", executions_per_worker: "1", device: "gpu0" },
      { workers: 1, executions_per_worker: 1, gpu_ref: "gpu1", cpu: 2, vram_override_gb: 5 },
      7,
    ),
  ),
  { workers: 2, executions_per_worker: 1, version: 7, cpu: 2, vram_override_gb: 5, gpu_ref: "gpu0" },
);
assert.deepEqual(
  plain(m.capacityBody(true, { workers: "1", executions_per_worker: "1", device: "" }, undefined, 1)),
  { workers: 1, executions_per_worker: 1, version: 1 },
);
assert.deepEqual(
  plain(m.capacityBody(false, { workers: "1", executions_per_worker: "1", device: "L4" }, undefined, 3)),
  { workers: 1, executions_per_worker: 1, version: 3, gpu_type: "L4" },
);

// GPU list round trip keeps uuid and reserve; empty optional fields fall back to API defaults.
const gpus = [
  { ref: "gpu0", name: "RTX", vram_gb: 16, vram_reserve_gb: 1.5, uuid: "GPU-1" },
  { ref: "gpu1", vram_gb: 8, uuid: null },
];
const rows = m.gpuRows(gpus);
assert.deepEqual(plain(m.gpusBody(rows, 4)), {
  version: 4,
  gpus: [
    { ref: "gpu0", name: "RTX", vram_gb: 16, vram_reserve_gb: 1.5, uuid: "GPU-1" },
    { ref: "gpu1", name: "", vram_gb: 8 },
  ],
});
assert.deepEqual(plain(m.gpusBody([], 1)), { version: 1, gpus: [] });

// A 200 with ok:false is a failure.
assert.deepEqual(
  plain(m.failedTests({ a: { ok: true, code: null, detail: null }, b: { ok: false, code: "AUTH", detail: "x" } })),
  ["b"],
);

// Stale replacement forms (PR #149 review): the PUT carries the version captured
// with the form data, not the one a later poll brought in, so another admin's change
// answers 409 VERSION_CONFLICT instead of being overwritten.
const opened = {
  adapter_type: "local",
  version: 4,
  features: { transcription: { binding: { workers: 2, executions_per_worker: 1, gpu_ref: "gpu0", cpu: 3 } } },
  config: { gpus: [{ ref: "gpu0", vram_gb: 16 }] },
};
const capSnap = m.capacitySnapshot(opened, "transcription");
assert.equal(capSnap.version, 4);
assert.deepEqual(plain(capSnap.form), { workers: "2", executions_per_worker: "1", device: "gpu0" });
const polled = { ...opened, version: 5, config: { gpus: [{ ref: "gpu0", vram_gb: 16 }, { ref: "gpu1", vram_gb: 8 }] } };
// A save after a poll still sends the snapshot's version (4), not polled.version (5).
const capBody = m.capacityBody(true, capSnap.form, capSnap.binding, capSnap.version);
assert.equal(capBody.version, 4);
assert.equal(capBody.cpu, 3);
const gpuSnap = m.gpusSnapshot(opened);
assert.equal(m.gpusBody(gpuSnap.rows, gpuSnap.version).version, 4);
assert.equal(m.gpusBody(gpuSnap.rows, gpuSnap.version).gpus.length, 1);
// Reloading re-captures data and version together.
const reloaded = m.gpusSnapshot(polled);
assert.equal(reloaded.version, 5);
assert.equal(reloaded.rows.length, 2);
// A new feature (no binding yet) starts from defaults.
assert.deepEqual(plain(m.capacitySnapshot(opened, undefined).form), {
  workers: "1",
  executions_per_worker: "1",
  device: "",
});
assert.equal(m.errorCode({ detail: { code: m.VERSION_CONFLICT, message: "x" } }), "VERSION_CONFLICT");
