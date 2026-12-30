import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { DatabaseSync } from "node:sqlite";
import { answerQuestion } from "../.test-build/operations.js";
import { resetTitleCache } from "../.test-build/titles.js";
import { foldTr } from "../.test-build/text.js";

// The schema of the real build, so the queries run as they do in D1.
const SCHEMA = readFileSync(new URL("../../../crawler/kktc/build.py", import.meta.url), "utf8").match(/SCHEMA = """([\s\S]*?)"""/)[1];

const ARTICLES = [
  ["Madde 1", "Kısa isim. Bu Yasa, Davalarda Zamanaşımı Yasası olarak isimlendirilir."],
  ["Madde 2", "Hukuki takibat, dava sebebinin doğduğu tarihten sonra bu Yasada belirtilen süreler içinde açılır."],
  ["Madde 3", "Haksız fiil davaları üç yıl içinde açılır."],
  ["Madde 6", "Yazılı kabul. Borçlu borcu imzalı belge ile kabul ederse süre o tarihte yeniden işler."],
];

function setup(rerank) {
  const db = new DatabaseSync(":memory:");
  db.exec(SCHEMA);
  db.prepare("INSERT INTO documents(id,type,title,title_norm,source,source_url,text_status) VALUES(?,?,?,?,?,?,?)").run(
    "yasa-fasil-15", "yasa", "Davalarda Zamanaşımı Yasası", foldTr("Davalarda Zamanaşımı Yasası"), "gov", "http://x", "full",
  );
  ARTICLES.forEach(([ref, text], i) => {
    db.prepare("INSERT INTO chunks VALUES(?,?,?,?,?,?,?)").run(i + 1, "yasa-fasil-15", i, "article", ref, text, text.length);
    db.prepare("INSERT INTO chunks_fts(rowid,text_norm,scope) VALUES(?,?,?)").run(i + 1, foldTr(text), "tyasa dyasafasil15");
  });
  resetTitleCache?.();
  return {
    all: async (sql, binds = []) => db.prepare(sql).all(...binds),
    first: async (sql, binds = []) => db.prepare(sql).get(...binds) ?? null,
    rewriter: { rewrite: async () => ({ terms: ["takibat"], laws: ["Davalarda Zamanaşımı Yasası"] }) },
    rerank: { model: "test", rerank },
  };
}

/** Prefers the acknowledgement article, wherever it is shown. */
const prefersArticle6 = (seen) => async (question, candidates) => {
  seen.push({ question, candidates });
  const p = candidates.map((c) => (/kabul/.test(c.text) ? 0.9 : 0.01));
  return { model: "test", probabilities: p, none: 0.02 };
};

const params = { q: "Ustaya borcum vardı, mesajla ödeyeceğim dedim. Sayaç sıfırlanır mı?", limit: 3, offset: 0, passages: 2, debug: true, mode: "auto", semantic: false };

test("law_toc finds an article the search missed, from the named statute's list", async () => {
  const seen = [];
  const store = setup(prefersArticle6(seen));
  const off = await answerQuestion(store, params, "http://x");
  assert.ok(!(off.rerank?.debug_candidates ?? []).some((c) => c.ref === "Madde 6"), "the search alone must miss it");
  assert.equal(off.rerank?.law_toc, undefined);
  for (const stage of ["rewrite", "search", "rank", "quote"]) assert.equal(typeof off.timings[stage], "number", stage);
  assert.equal((await answerQuestion(store, { ...params, debug: false }, "http://x")).timings, undefined);

  seen.length = 0;
  const on = await answerQuestion(store, { ...params, law_toc: true }, "http://x");
  assert.equal(on.quotes[0].ref, "Madde 6");
  assert.equal(on.rerank.law_toc[0].document_id, "yasa-fasil-15");
  assert.equal(on.rerank.law_toc[0].refs[0], "Madde 6");
  // The list is ranked with the legal terms beside the question; the passages with the question itself.
  assert.match(seen[0].question, /\(takibat\)$/);
  assert.equal(seen.at(-1).question, params.q);
  // The first ranking gets the chosen article once, beside what the search found.
  const texts = seen[1].candidates.map((c) => c.text);
  assert.equal(texts.filter((t) => /kabul/.test(t)).length, 1);
  assert.ok(texts.length > 1);
  assert.equal(new Set(texts).size, texts.length);
});

test("a failed article list leaves the normal answer", async () => {
  let calls = 0;
  const store = setup(async (_q, candidates) => {
    if (calls++ === 0) throw new Error("503");
    return { model: "test", probabilities: candidates.map((_, i) => (i ? 0.1 : 0.8)), none: 0.05 };
  });
  const r = await answerQuestion(store, { ...params, law_toc: true }, "http://x");
  assert.equal(r.rerank.law_toc[0].error, "unavailable");
  assert.equal(r.rerank.applied, true);
  assert.ok(r.quotes.length > 0);
});

test("law_toc is on by default only when the statute names came from the real list", async () => {
  const store = setup(prefersArticle6([]));
  const old = await answerQuestion(store, params, "http://x");
  assert.equal(old.rerank?.law_toc, undefined);

  store.rewriter = { rewrite: async () => ({ terms: ["takibat"], laws: ["Davalarda Zamanaşımı Yasası"], from_catalog: true }) };
  const on = await answerQuestion(store, params, "http://x");
  assert.equal(on.quotes[0].ref, "Madde 6");
  const off = await answerQuestion(store, { ...params, law_toc: false }, "http://x");
  assert.equal(off.rerank?.law_toc, undefined);
});
