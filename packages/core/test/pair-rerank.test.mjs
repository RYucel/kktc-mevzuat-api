import assert from "node:assert/strict";
import test from "node:test";
import { pairReranker } from "../.test-build/rerank.js";

const fixed = (model, probabilities, none = 0.1) => ({ model, async rerank() { return { model, probabilities, none }; } });
const failing = (model) => ({ model, async rerank() { throw new Error("402"); } });

test("agree mode keeps the first ranking and flags a different first choice", async () => {
  const r = await pairReranker(fixed("a", [0.6, 0.3]), fixed("b", [0.2, 0.7])).rerank("q", []);
  assert.deepEqual(r.probabilities, [0.6, 0.3]);
  assert.equal(r.disagree, true);
  assert.deepEqual(r.second, { model: "b", top: 1 });
  const same = await pairReranker(fixed("a", [0.6, 0.3]), fixed("b", [0.5, 0.4])).rerank("q", []);
  assert.equal(same.disagree, false);
});

test("mean mode averages both models", async () => {
  const r = await pairReranker(fixed("a", [0.6, 0.3], 0.1), fixed("b", [0.2, 0.7], 0.3), "mean").rerank("q", []);
  assert.deepEqual(r.probabilities.map((p) => Math.round(p * 100) / 100), [0.4, 0.5]);
  assert.equal(Math.round(r.none * 100) / 100, 0.2);
  assert.equal(r.disagree, true);
});

test("a failing second model leaves the first answer, recorded", async () => {
  const r = await pairReranker(fixed("a", [0.6, 0.3]), failing("b")).rerank("q", []);
  assert.deepEqual(r.probabilities, [0.6, 0.3]);
  assert.equal(r.disagree, undefined);
  assert.equal(r.second.error, "unavailable");
});

test("a failing first model fails the pair", async () => {
  await assert.rejects(pairReranker(failing("a"), fixed("b", [0.5, 0.5])).rerank("q", []), /402/);
});

test("fallbackReranker uses the backup only when the first fails, and says so", async () => {
  const { fallbackReranker, RerankLimitError } = await import("../.test-build/rerank.js");
  const ok = await fallbackReranker(fixed("g", [0.9, 0.1]), fixed("c", [0.2, 0.8])).rerank("q", []);
  assert.equal(ok.model, "g");
  assert.equal(ok.fallback_from, undefined);
  const down = await fallbackReranker(failing("g"), fixed("c", [0.2, 0.8])).rerank("q", []);
  assert.equal(down.model, "c");
  assert.deepEqual(down.fallback_from, { model: "g", error: "unavailable" });
  const limited = { model: "g", async rerank() { throw new RerankLimitError(); } };
  const capped = await fallbackReranker(limited, fixed("c", [0.2, 0.8])).rerank("q", []);
  assert.equal(capped.fallback_from.error, "daily_limit");
  await assert.rejects(fallbackReranker(failing("g"), failing("c")).rerank("q", []), /402/);
});

test("fallbackReranker reports each fallback and survives a failing counter", async () => {
  const { fallbackReranker } = await import("../.test-build/rerank.js");
  const seen = [];
  const r = await fallbackReranker(failing("g"), fixed("c", [0.2, 0.8]), (reason, message) => seen.push([reason, message])).rerank("q", []);
  assert.equal(r.model, "c");
  assert.deepEqual(seen, [["unavailable", "402"]]);
  const ok = await fallbackReranker(failing("g"), fixed("c", [0.2, 0.8]), () => { throw new Error("D1 down"); }).rerank("q", []);
  assert.equal(ok.model, "c");
  const none = [];
  await fallbackReranker(fixed("g", [0.9, 0.1]), fixed("c", [0.2, 0.8]), () => none.push(1)).rerank("q", []);
  assert.equal(none.length, 0);
});
