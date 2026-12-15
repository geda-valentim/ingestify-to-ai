const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const ts = require("typescript");

// Admin → Usuários → perfil: period presets and URL state, labels, chart stacking and scale.
const source = fs.readFileSync(path.join(__dirname, "../lib/user-stats.ts"), "utf8");
const compiled = ts.transpileModule(source, {
  compilerOptions: { module: ts.ModuleKind.CommonJS },
}).outputText;
const scope = { exports: {}, Intl, Date };
vm.runInNewContext(compiled, scope);
const s = scope.exports;
const plain = (value) => JSON.parse(JSON.stringify(value)); // the vm realm has its own Array/Object

// Calendar arithmetic never shifts with the machine's zone
assert.equal(s.addDays("2026-03-01", -1), "2026-02-28");
assert.equal(s.addDays("2024-03-01", -1), "2024-02-29");
assert.equal(s.addDays("2026-12-31", 1), "2027-01-01");
assert.equal(s.daysBetween("2026-01-01", "2026-12-31"), 364);
assert.equal(s.isDay("2026-02-30"), false);
assert.equal(s.isDay("2026-02-28"), true);
assert.equal(s.todayIn("America/Sao_Paulo", new Date("2026-06-02T02:00:00Z")), "2026-06-01");
assert.equal(s.todayIn("UTC", new Date("2026-06-02T02:00:00Z")), "2026-06-02");

// Presets end today; 12 months reads by month and stays within the API's 366 days
assert.deepEqual(plain(s.presetPeriod("7d", "2026-06-30")), {
  preset: "7d", from: "2026-06-24", to: "2026-06-30", granularity: "day",
});
assert.deepEqual(plain(s.presetPeriod("30d", "2026-06-30")).from, "2026-06-01");
const year = plain(s.presetPeriod("12m", "2026-06-30"));
assert.equal(year.granularity, "month");
assert.equal(s.rangeError(year.from, year.to), null);
assert.equal(s.daysBetween(year.from, year.to), 364);

// The same limits as the API
assert.equal(s.rangeError("2025-06-02", "2026-06-02"), null); // 366 local days
assert.match(s.rangeError("2025-06-01", "2026-06-02"), /366/);
assert.match(s.rangeError("2026-06-02", "2026-06-01"), /anterior/);
assert.match(s.rangeError("", "2026-06-01"), /duas datas/);

// URL state: a link reopens the same view; anything invalid is the last 30 days
const q = (o) => (key) => (key in o ? o[key] : null);
assert.deepEqual(plain(s.periodFromQuery(q({}), "2026-06-30")), plain(s.presetPeriod("30d", "2026-06-30")));
assert.deepEqual(plain(s.periodFromQuery(q({ p: "12m" }), "2026-06-30")), year);
assert.deepEqual(plain(s.periodFromQuery(q({ p: "7d", g: "month" }), "2026-06-30")).granularity, "month");
assert.deepEqual(plain(s.periodFromQuery(q({ from: "2026-01-10", to: "2026-02-10", g: "month" }), "2026-06-30")), {
  preset: "custom", from: "2026-01-10", to: "2026-02-10", granularity: "month",
});
assert.equal(plain(s.periodFromQuery(q({ from: "2020-01-01", to: "2026-02-10" }), "2026-06-30")).preset, "30d");
assert.equal(plain(s.periodFromQuery(q({ p: "bogus" }), "2026-06-30")).preset, "30d");
for (const period of [
  s.presetPeriod("30d", "2026-06-30"),
  { ...s.presetPeriod("7d", "2026-06-30"), granularity: "month" },
  s.presetPeriod("12m", "2026-06-30"),
  { preset: "custom", from: "2026-01-10", to: "2026-02-10", granularity: "day" },
]) {
  const query = plain(s.periodToQuery(period));
  assert.deepEqual(plain(s.periodFromQuery(q(query), "2026-06-30")), plain(period));
}
assert.deepEqual(plain(s.periodToQuery(s.presetPeriod("30d", "2026-06-30"))), { p: "30d" });

// Bucket labels
assert.equal(s.bucketLabel("2026-06-05", "day"), "05/06");
assert.equal(s.bucketLabel("2026-06", "month"), "jun/26");
assert.equal(s.bucketLongLabel("2026-06-05", "day"), "05/06/2026");
assert.equal(s.bucketLongLabel("2026-12", "month"), "dez/2026");

// Success rate: completed over finished; nothing finished is null, never NaN
assert.equal(s.successRate({ completed: 3, failed: 1, processing: 9, queued: 2 }), 0.75);
assert.equal(s.successRate({ processing: 2 }), null);
assert.equal(s.formatPercent(null), "—");

// Chart: jobs stack by kind in a fixed order; other metrics are one series
const series = [
  { bucket: "2026-06-01", jobs: 3, completed: 2, failed: 1, by_kind: { document: 1, transcription: 0, image: 2 },
    bytes: 100, pages: 0, remote_usd: 0.5 },
  { bucket: "2026-06-02", jobs: 0, completed: 0, failed: 0, by_kind: { document: 0, transcription: 0, image: 0 },
    bytes: 0, pages: 0, remote_usd: 0 },
];
const bars = plain(s.chartBars(series, "jobs"));
assert.deepEqual(bars[0].segments.map((x) => x.key), ["document", "transcription", "image"]);
assert.equal(bars[0].segments.reduce((a, x) => a + x.value, 0), bars[0].total);
assert.deepEqual(plain(s.chartBars(series, "remote_usd"))[0], {
  bucket: "2026-06-01", total: 0.5, segments: [{ key: "remote_usd", value: 0.5 }],
});
assert.equal(plain(s.chartBars(series, "failed"))[0].total, 1);

// Axis scale: a round maximum at or above the data, ticks from zero
assert.deepEqual(plain(s.niceScale(0)), { max: 1, ticks: [0, 1] });
assert.deepEqual(plain(s.niceScale(7)), { max: 8, ticks: [0, 2, 4, 6, 8] });
assert.deepEqual(plain(s.niceScale(100)), { max: 100, ticks: [0, 25, 50, 75, 100] });
assert.equal(plain(s.niceScale(0.37)).max >= 0.37, true);
for (const max of [1, 3, 9, 11, 999, 12345, 0.02]) {
  const scale = plain(s.niceScale(max));
  assert.ok(scale.max >= max && scale.ticks[0] === 0 && scale.ticks.at(-1) === scale.max, `scale of ${max}`);
}

// Axis labels: few, spread, the last bucket always labelled
assert.deepEqual(plain(s.labelIndexes(5)), [0, 1, 2, 3, 4]);
const many = plain(s.labelIndexes(366));
assert.ok(many.length <= 9 && many[0] === 0 && many.at(-1) === 365);
assert.deepEqual(plain(s.labelIndexes(0)), []);

// Distributions: largest first, zeros dropped
assert.deepEqual(plain(s.shares({ a: 1, b: 3, c: 0 })), [
  { key: "b", value: 3, share: 0.75 },
  { key: "a", value: 1, share: 0.25 },
]);

assert.equal(s.operationLabel("image", "ocr"), "OCR de imagem");
assert.equal(s.operationLabel("document", "novidade"), "novidade");
assert.equal(s.formatMedia(5400), "1,5 h");
assert.equal(s.formatDuration(42), "42 s");

// The page reads one fixed zone, the only one the aggregates keep
assert.equal(s.STATS_TIME_ZONE, "America/Sao_Paulo");

// "Atualizado em": the API's naive UTC instant shown in the platform zone
assert.equal(s.formatComputedAt("2026-12-14T13:37:00.123456"), "14/12/2026 10:37");
assert.equal(s.formatComputedAt("2026-12-15T02:59:00Z"), "14/12/2026 23:59");
assert.equal(s.formatComputedAt(null), "—");
assert.equal(s.formatComputedAt("not a date"), "not a date");

// Forced refresh: the button waits while queued or running
assert.equal(s.isRefreshActive("queued"), true);
assert.equal(s.isRefreshActive("running"), true);
assert.equal(s.isRefreshActive("failed"), false);
assert.equal(s.isRefreshActive("idle"), false);
assert.equal(s.isRefreshActive(undefined), false);
assert.equal(s.refreshLabel("queued"), "Na fila…");
assert.equal(s.refreshLabel("running"), "Recalculando…");
assert.equal(s.refreshLabel("idle"), "Forçar atualização");
assert.equal(s.refreshLabel("failed"), "Forçar atualização");

// The refresh state read last wins; the newest "atualizado em" wins
const queued = { state: "queued" };
const idle = { state: "idle" };
assert.equal(s.pickRefresh(queued, 200, idle, 100), queued); // the POST answer, after the page loaded
assert.equal(s.pickRefresh(idle, 100, queued, 200), queued); // a newer statistics load
assert.equal(s.pickRefresh(undefined, 0, idle, 100), idle);
assert.equal(s.pickRefresh(queued, 50, undefined, 0), queued);
assert.equal(s.newestInstant("2026-12-14T13:37:00", "2026-12-14T14:07:00.5"), "2026-12-14T14:07:00.5");
assert.equal(s.newestInstant("2026-12-14T14:07:00", "2026-12-14T13:37:00"), "2026-12-14T14:07:00");
assert.equal(s.newestInstant(null, "2026-12-14T13:37:00"), "2026-12-14T13:37:00");
assert.equal(s.newestInstant(undefined, null), null);

console.log("user-stats: ok");
