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
