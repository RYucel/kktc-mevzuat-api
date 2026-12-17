import assert from "node:assert/strict";
import test from "node:test";
import { geminiDecide, parseRerank, rerankInput } from "../.test-build/rerank.js";

test("geminiDecide sends the Clef request as a Decisions API call", async () => {
  let sent;
  const fakeFetch = async (url, init) => {
    sent = { url, init };
    return new Response(
      JSON.stringify({ answers: { pick: { type: "choice", choice: "c2", probabilities: { c1: 0.2, c2: 0.7, none: 0.1 }, confidence: 0.7 } }, usage: {} }),
      { status: 200 },
    );
  };
  const input = rerankInput("soru?", [{ label: "A m.1", text: "x" }, { label: "A m.2", text: "y" }]);
  const out = await geminiDecide("KEY", fakeFetch)("gemini-decision-2", { model: "gemini-decision-2", ...input });
  assert.equal(sent.url, "https://generativelanguage.googleapis.com/v1beta/decisions");
  assert.equal(sent.init.headers["x-goog-api-key"], "KEY");
  const body = JSON.parse(sent.init.body);
  assert.equal(body.model, "gemini-decision-2");
  assert.equal(typeof body.input, "string");
  assert.match(body.input, /soru\?/);
  assert.equal(body.questions.pick.type, "choice");
  assert.ok("none" in body.questions.pick.criteria);
  assert.deepEqual(parseRerank(out, 2, "gemini-decision-2").probabilities, [0.2, 0.7]);
});

test("geminiDecide throws on an HTTP error", async () => {
  const fakeFetch = async () => new Response("quota", { status: 429 });
  await assert.rejects(geminiDecide("K", fakeFetch)("gemini-decision-2", { state: {}, questions: {} }), /429/);
});

test("a reranker reports the model it asks, for failed calls too", async () => {
  const { clefReranker } = await import("../.test-build/rerank.js");
  assert.equal(clefReranker(async () => ({}), "gemini-decision-2").model, "gemini-decision-2");
  assert.equal(clefReranker(async () => ({})).model, "clef-flash");
});
