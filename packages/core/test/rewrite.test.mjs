// The LLM rewrite only feeds the search; its output must be sanitized and
// its statute names must resolve to the right documents.
import test from "node:test";
import assert from "node:assert/strict";
import { parseRewrite, resolveLaws } from "../.test-build/rewrite.js";

test("parseRewrite finds the JSON in surrounding text and strips FTS syntax", () => {
  const r = parseRewrite('Tamam: {"terms": ["hizmet akdinin feshi", "bildirim* \\"süresi\\"", "x"], "laws": ["İş Yasası"]} bitti');
  assert.deepEqual(r, { terms: ["hizmet akdinin feshi", "bildirim süresi"], laws: ["İş Yasası"] });
});

test("parseRewrite rejects unusable output", () => {
  assert.equal(parseRewrite("cevap yok"), null);
  assert.equal(parseRewrite("{bozuk json"), null);
  assert.equal(parseRewrite('{"terms": [], "laws": []}'), null);
});

test("parseRewrite caps terms at 8 and laws at 3", () => {
  const r = parseRewrite(JSON.stringify({ terms: Array.from({ length: 12 }, (_, i) => `terim ${i}`), laws: ["A Yasası", "B Yasası", "C Yasası", "D Yasası"] }));
  assert.equal(r.terms.length, 8);
  assert.equal(r.laws.length, 3);
});

const titles = [
  { id: "yasa-22-1992", title: "İş Yasası" },
  { id: "yasa-22-1992-deg", title: "İş (Değişiklik) Yasası" },
  { id: "tuzuk-is", title: "İş Tüzüğü" },
  { id: "yasa-40-2003", title: "Tüketicinin Korunması Yasası" },
  { id: "yasa-43-1991", title: "Karayolları Trafik Yasası" },
  { id: "yasa-karasulari", title: "Karasuları Yasası" },
];

test("resolveLaws prefers the law over its regulation and skips amendments", () => {
  assert.deepEqual(resolveLaws(titles, ["İş Yasası"]), ["yasa-22-1992"]);
});

test("resolveLaws picks the regulation when the name says tüzük", () => {
  assert.deepEqual(resolveLaws(titles, ["İş Tüzüğü"]), ["tuzuk-is"]);
});

test("resolveLaws returns an amendment only when asked", () => {
  assert.deepEqual(resolveLaws(titles, ["İş Değişiklik Yasası"]), ["yasa-22-1992-deg"]);
});

test("resolveLaws matches word prefixes ('Tüketicileri Koruma' -> 'Tüketicinin Korunması')", () => {
  assert.deepEqual(resolveLaws(titles, ["Tüketicileri Koruma Yasası"]), ["yasa-40-2003"]);
});

test("resolveLaws: a two-word name needs both words (no 'Karasuları' for 'Karayolları Trafik')", () => {
  assert.deepEqual(resolveLaws(titles, ["Karayolları Trafik Yasası"]), ["yasa-43-1991"]);
  assert.deepEqual(resolveLaws(titles, ["Karayolları Deniz Yasası"]), []);
});

import { resolveLawsDetailed, REWRITE_PROMPTS } from "../.test-build/rewrite.js";

const more = [
  ...titles,
  { id: "yasa-17-1981", title: "Kira (Denetim) Yasası" },
  { id: "yasa-47-1992", title: "Katma Değer Vergisi Yasası" },
  { id: "yasa-31-1996", title: "Katma Değer Vergisi İadesi Yasası" },
];

test("strong: every word of the name in a title that adds at most two words", () => {
  assert.deepEqual(resolveLawsDetailed(more, ["Kira Yasası"]), [{ id: "yasa-17-1981", strong: true }]);
  assert.deepEqual(resolveLawsDetailed(more, ["İş Kanunu"]), [{ id: "yasa-22-1992", strong: true }]);
});

test("KDV expands to katma değer vergisi and picks the main law", () => {
  assert.deepEqual(resolveLawsDetailed(more, ["KDV Yasası"]), [{ id: "yasa-47-1992", strong: true }]);
});

test("three-word names with one missing word resolve weakly", () => {
  const r = resolveLawsDetailed(more, ["Tüketicileri Koruma Hakları Yasası"]);
  assert.deepEqual(r, [{ id: "yasa-40-2003", strong: false }]);
});

test("v2 prompt tells the model how KKTC names statutes", () => {
  assert.match(REWRITE_PROMPTS.v2, /'Kanun'/);
  assert.match(REWRITE_PROMPTS.v2, /boş liste/);
  assert.equal(REWRITE_PROMPTS.v1.includes("Kanun'"), false);
});

test("a law beats a regulation that carries the law's title (tuzuk-201-2020)", () => {
  const t = [
    { id: "tuzuk-201-2020", title: "Katma Değer Vergisi Yasası" },
    { id: "yasa-47-1992", title: "Katma Değer Vergisi Yasası" },
  ];
  assert.deepEqual(resolveLawsDetailed(t, ["Katma Değer Vergisi Yasası"]), [{ id: "yasa-47-1992", strong: true }]);
});

test("geminiRewriteText keeps the key out of the URL and skips thoughts", async () => {
  const { geminiRewriteText } = await import("../.test-build/rewrite.js");
  let sent;
  const fetcher = async (url, init) => {
    sent = { url, init };
    const parts = [{ text: "düşünce", thought: true }, { text: '{"terms":["zamanaşımı"],' }, { text: '"laws":["Zamanaşımı Yasası"]}' }];
    return new Response(JSON.stringify({ candidates: [{ content: { parts } }] }), { status: 200 });
  };
  const text = await geminiRewriteText("KEY", "gemini-3.5-flash-lite", "yönerge", "soru?", { fetcher });
  assert.deepEqual(parseRewrite(text), { terms: ["zamanaşımı"], laws: ["Zamanaşımı Yasası"] });
  assert.equal(sent.url.includes("KEY"), false);
  assert.equal(sent.init.headers["x-goog-api-key"], "KEY");
  assert.match(sent.init.body, /Soru: soru\?/);
  await assert.rejects(
    geminiRewriteText("K", "m", "i", "q", { fetcher: async () => new Response("quota", { status: 429 }) }),
    /429/,
  );
});

test("v3 lists the principal statutes, not amendments, budgets or regulations", async () => {
  const { statuteNames, rewriteInstructions } = await import("../.test-build/rewrite.js");
  const names = statuteNames([
    { id: "yasa-fasil-149", title: "Sözleşmeler Yasası" },
    { id: "yasa-fasil-154", title: "BÖLÜM 154 CEZA YASASI" },
    { id: "yasa-154", title: "Criminal Code Law" },
    { id: "yasa-7-1979", title: "7/1979 SAYILI KAMU GÖREVLİLERİ YASASI" },
    { id: "yasa-1-2020", title: "2020 Mali Yılı Bütçe Yasası" },
    { id: "yasa-2-2020", title: "Sözleşmeler (Değişiklik) Yasası" },
    { id: "yasa-9-9999", title: "Sözleşmeler  Yasası" },
    { id: "tuzuk-1-2020", title: "Av Tüzüğü" },
  ]);
  assert.deepEqual(names, ["CEZA YASASI", "KAMU GÖREVLİLERİ YASASI", "Sözleşmeler Yasası"]);
  assert.match(rewriteInstructions("v3", names), /Yasalar:\nCEZA YASASI\n/);
  assert.equal(rewriteInstructions("v1", names), REWRITE_PROMPTS.v1);
});

test("Flash-Lite thinks minimally, 3.8 Flash at low (it refuses minimal)", async () => {
  const { geminiRewriteText } = await import("../.test-build/rewrite.js");
  const levels = [];
  const fetcher = async (_url, init) => {
    levels.push(JSON.parse(init.body).generationConfig.thinkingConfig.thinkingLevel);
    return new Response("{}", { status: 200 });
  };
  await geminiRewriteText("K", "gemini-3.5-flash-lite", "i", "q", { fetcher });
  await geminiRewriteText("K", "gemini-3.8-flash", "i", "q", { fetcher });
  await geminiRewriteText("K", "gemini-helium", "i", "q", { fetcher });
  assert.deepEqual(levels, ["MINIMAL", "LOW", "MINIMAL"]);
});

test("fallbackRewriter: Helium v3 by default, the old model when it fails, named models untouched", async () => {
  const { fallbackRewriter, RewriteLimitError } = await import("../.test-build/rewrite.js");
  const calls = [];
  const make = (name, fail) => ({
    async rewrite(_q, options) {
      calls.push([name, options?.model, options?.prompt]);
      if (fail()) throw fail();
      return { terms: [name], laws: [] };
    },
  });
  let error = null;
  const reasons = [];
  const r = fallbackRewriter(make("helium", () => error), make("eski", () => null), async (reason) => reasons.push(reason));
  assert.deepEqual((await r.rewrite("s")).terms, ["helium"]);
  assert.equal((await r.rewrite("s")).from_catalog, true);
  assert.deepEqual(calls.at(-1), ["helium", "gemini-helium", "v3"]);
  for (const e of [new Error("Gemini rewrite 429: quota"), new RewriteLimitError(), new DOMException("x", "TimeoutError"), new Error("bozuk")]) {
    error = e;
    const old = await r.rewrite("s");
    assert.deepEqual(old.terms, ["eski"]);
    assert.equal(old.from_catalog, undefined);
  }
  assert.deepEqual(reasons, ["429", "daily_limit", "timeout", "other"]);
  assert.deepEqual((await r.rewrite("s", { model: "20b" })).terms, ["eski"]);
  assert.deepEqual(calls.at(-1), ["eski", "20b", undefined]);
  assert.equal(calls.filter((c) => c[0] === "helium").length, 6);
});

test("v4 list: short names, office laws kept, treaties and budgets out, names map back to their statute", async () => {
  const { nameKey, rewriteInstructions, statuteCatalogV4 } = await import("../.test-build/rewrite.js");
  const list = statuteCatalogV4([
    { id: "yasa-7-1979", title: "7/1979 SAYILI KAMU GÖREVLİLERİ YASASI" },
    { id: "yasa-22-1992", title: "İŞ YASASI" },
    { id: "yasa-17-2016", title: "17/2016 SAYILI TRAFİK DAİRESİ (KURULUŞ, GÖREV VE ÇALIŞMA ESASLARI) YASASI" },
    { id: "yasa-1-2010", title: "Bazı Yasaların Yürürlükten Kaldırılmasına İlişkin Yasa" },
    { id: "yasa-2-2010", title: "Sosyal Güvenlik Anlaşması (Onay) Yasası" },
    { id: "yasa-3-2010", title: "2010 Mali Yılı Bütçe Yasası" },
    { id: "yasa-4-2010", title: "Metni Olmayan Yasa", text_status: "metadata" },
    { id: "yasa-154", title: "Criminal Code Law" },
    { id: "tuzuk-1", title: "İş Tüzüğü" },
  ]);
  assert.deepEqual(list, [
    { id: "yasa-22-1992", name: "İş" },
    { id: "yasa-7-1979", name: "Kamu Görevlileri" },
    { id: "yasa-17-2016", name: "Trafik Dairesi" },
  ]);
  assert.equal(nameKey("Kamu Görevlileri Yasası"), nameKey(list[1].name));
  assert.match(rewriteInstructions("v4", list.map((e) => e.name)), /Yasalar:\nİş\nKamu Görevlileri\nTrafik Dairesi$/);
});

test("long statute names survive parseRewrite", () => {
  const name = "Anayasanın 159 uncu Maddesinin 1 inci Fıkrasının b Bendi Kapsamına Giren Taşınmaz Malların Tazmini Takası ve İadesi";
  assert.ok(name.length > 80);
  assert.deepEqual(parseRewrite(JSON.stringify({ terms: ["tazminat"], laws: [name] })).laws, [name]);
});
