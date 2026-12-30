import assert from "node:assert/strict";
import test from "node:test";
import { searchDocuments } from "../.test-build/operations.js";
import { legislationTitles, resetTitleCache, supersededStatutes } from "../.test-build/titles.js";

const Q = "boşanmada mal paylaşımı nasıl yapılır";

const row = (id, i, kind = "chunk") => ({
  id, type: "yasa", title: `Yasa ${id}`, number: "1", year: 1998, language: "tr", source: "x", text_status: "ok",
  matched_kind: kind, matched_ref: `Madde ${i + 1}`, chunk_text: `madde metni ${id}`, rank: -(10 - i),
});

/** Rows depend only on the query; the delay of each query is chosen by the test. */
function fakeStore(delay) {
  const stats = { open: 0, max: 0, calls: [] };
  const timed = async (name, value) => {
    stats.calls.push(name);
    stats.open += 1;
    stats.max = Math.max(stats.max, stats.open);
    await new Promise((resolve) => setTimeout(resolve, delay(stats.calls.length)));
    stats.open -= 1;
    return value;
  };
  const all = (sql, binds = []) => {
    const key = sql + JSON.stringify(binds);
    let h = 7;
    for (const ch of key) h = (h * 31 + ch.charCodeAt(0)) >>> 0;
    const ids = [0, 1, 2].map((i) => `yasa-${(h >> (i * 3)) % 9}-2000`);
    return timed("d1", [...new Set(ids)].map((id, i) => row(id, i)));
  };
  return {
    stats,
    all,
    first: async (sql, binds) => (await all(sql, binds))[0] ?? null,
    semantic: {
      query: (text) =>
        timed(`semantic:${text}`, [1, 4, 8].map((n, i) => ({ doc_id: `yasa-${n}-2000`, ref: "Madde 2", ord: 1, type: "yasa", score: 1 - i / 10 }))),
    },
  };
}
const shape = (r) => r.results.map((x) => [x.id, x.matched_ref, x.score]);
const params = { q: Q, limit: 10, offset: 0, passages: 2 };

test("search result does not depend on which query finishes first", async () => {
  const slowFirst = await searchDocuments(fakeStore((n) => 30 - Math.min(n, 25)), params, "https://x");
  const slowLast = await searchDocuments(fakeStore((n) => n * 2), params, "https://x");
  assert.ok(slowFirst.results.length > 0);
  assert.deepEqual(shape(slowFirst), shape(slowLast));
});

test("vector index, concepts and canonical statutes are asked together", async () => {
  const store = fakeStore(() => 10);
  await searchDocuments(store, params, "https://x");
  assert.ok(store.stats.max >= 3, `at most ${store.stats.max} at once`);
});

test("a failing vector index leaves the lexical results", async () => {
  const store = fakeStore(() => 1);
  store.semantic.query = async () => { throw new Error("down"); };
  const result = await searchDocuments(store, params, "https://x");
  assert.ok(result.results.length > 0);
});

test("steps running side by side read the list of titles once", async () => {
  resetTitleCache();
  let reads = 0;
  let fail = true;
  const store = {
    all: async () => {
      reads += 1;
      await new Promise((resolve) => setTimeout(resolve, 5));
      if (fail) throw new Error("overloaded");
      return [{ id: "yasa-1-1998", title: "Aile Yasası", type: "yasa", source: "x" }];
    },
  };
  await Promise.allSettled([supersededStatutes(store), legislationTitles(store)]);
  assert.equal(reads, 1);
  fail = false; // a failed read is not remembered
  const [, titles] = await Promise.all([supersededStatutes(store), legislationTitles(store)]);
  assert.equal(titles.length, 1);
  assert.equal(reads, 2);
  resetTitleCache();
});
