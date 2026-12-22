import test from "node:test";
import assert from "node:assert/strict";
import { englishOriginals, isAmendment, isEnglishQuestion, supersededCopies, supersededStatutes, resetTitleCache, titleKey } from "../.test-build/titles.js";

test("titleKey ignores case, punctuation and parentheses", () => {
  assert.equal(titleKey("Mal ve Hizmetlerin Etiket, Tarife ve Fiyat Listeleri Tüzüğü"), titleKey("MAL VE HİZMETLERİN ETİKET TARİFE VE FİYAT LİSTELERİ TÜZÜĞÜ"));
});

test("isAmendment", () => {
  assert.equal(isAmendment("Kapalı Mevsimde Doğada Köpek Gezdirme (Değişiklik) Tüzüğü"), true);
  assert.equal(isAmendment("KAT MÜLKİYETİ VE KAT İRTİFAKI TÜZÜĞÜ"), false);
});

test("a mahkemeler copy is superseded by the gov copy of the same statute (10 Nov: tuzuk-869)", () => {
  const titles = [
    { id: "tuzuk-mal-ve-hizmetlerin", title: "MAL VE HİZMETLERİN ETİKET, TARİFE VE FİYAT LİSTELERİ TÜZÜĞÜ", type: "tuzuk", source: "gov" },
    { id: "tuzuk-869", title: "Mal ve Hizmetlerin Etiket Tarife ve Fiyat Listeleri Tüzüğü", type: "tuzuk", source: "mahkemeler" },
    { id: "tuzuk-954-2024", title: "Mal ve Hizmetlerin Etiket Tarife ve Fiyat Listeleri (Değişiklik) Tüzüğü", type: "tuzuk", source: "mahkemeler" },
    { id: "tuzuk-other", title: "Başka Bir Tüzük", type: "tuzuk", source: "mahkemeler" },
    { id: "yasa-x", title: "Mal ve Hizmetlerin Etiket Tarife ve Fiyat Listeleri Tüzüğü", type: "yasa", source: "mahkemeler" },
  ];
  assert.deepEqual([...supersededCopies(titles)], ["tuzuk-869"]);
});

test("regulationsOf and parentLaw use the parent_law of the build", async () => {
  const { regulationsOf, parentLaw, resetTitleCache } = await import("../.test-build/titles.js");
  resetTitleCache?.();
  const rows = [
    { id: "yasa-fasil-352", title: "BÖLÜM 352 ÇOCUKLAR YASASI", type: "yasa", source: "gov", display: "Çocuklar Yasası (Fasıl 352)", text_status: "full" },
    { id: "tuzuk-koruyucu-aile-tuzugu", title: "Koruyucu Aile Tüzüğü", type: "tuzuk", source: "gov", text_status: "full", parent: "yasa-fasil-352" },
    { id: "tuzuk-x-degisiklik", title: "Koruyucu Aile (Değişiklik) Tüzüğü", type: "tuzuk", source: "gov", text_status: "full", parent: "yasa-fasil-352" },
  ];
  const store = { all: async () => rows, first: async () => null };
  const regs = await regulationsOf(store, "yasa-fasil-352");
  assert.deepEqual(regs.map((r) => r.id), ["tuzuk-koruyucu-aile-tuzugu"]);
  assert.deepEqual(await parentLaw(store, "tuzuk-koruyucu-aile-tuzugu"), { id: "yasa-fasil-352", title: "Çocuklar Yasası (Fasıl 352)" });
  resetTitleCache?.();
});

test("canonicalDocId drops leading zeros only", async () => {
  const { canonicalDocId } = await import("../.test-build/titles.js");
  assert.equal(canonicalDocId("yasa-09-1976"), "yasa-9-1976");
  assert.equal(canonicalDocId("yasa-10-2000"), "yasa-10-2000");
  assert.equal(canonicalDocId("yasa-fasil-154"), "yasa-fasil-154");
});

test("a copy marked duplicate_of by the build is superseded", () => {
  const titles = [
    { id: "yasa-8-2009", title: "8/2009 SAYILI AV VE AVLA İLGİLİ YABAN HAYATINI DÜZENLEME YASASI", type: "yasa", source: "gov" },
    { id: "yasa-18-2009", title: "Av ve Avla İlgili Yaban Hayatını Düzenleme Yasası", type: "yasa", source: "mahkemeler", duplicate_of: "yasa-8-2009" },
  ];
  assert.deepEqual([...supersededCopies(titles)], ["yasa-18-2009"]);
});

test("an English original gives way to the Turkish text of the same chapter, unless that is incomplete", async () => {
  const law = (id, title, content_chars, text_status = "full") => ({ id, title, type: "yasa", source: "mahkemeler", text_status, content_chars });
  const titles = [
    law("yasa-154", "Criminal Code", 200000),
    law("yasa-fasil-154", "Ceza Yasası", 210000),
    law("yasa-5", "Bankruptcy Law", 181941),
    law("yasa-fasil-5", "İflas Yasası", 18696),
    law("yasa-113b", "Companies Law (CONTINUE)", 450000),
    law("yasa-fasil-113", "Şirketler Yasası", 740000),
    law("yasa-27", "Agricultural Implements Law", 5000),
    { ...law("yasa-fasil-27", "Tarım Aletleri Yasası", 6000), duplicate_of: "yasa-fasil-24" },
    law("yasa-102", "Some Law", 5000),
    law("yasa-fasil-102", "Bir Yasa", 0, "metadata"),
    law("yasa-1", "Interpretation Law", 9000),
    law("yasa-5-1976", "Seçim ve Halkoylaması Yasası", 9000),
  ];
  assert.deepEqual([...englishOriginals(titles)], ["yasa-154", "yasa-113b"]);

  resetTitleCache?.();
  const store = { all: async () => titles, first: async () => null };
  assert.ok((await supersededStatutes(store, "Hırsızlığın cezası nedir?")).has("yasa-154"));
  assert.ok(!(await supersededStatutes(store, "What is the penalty for theft?")).has("yasa-154"));
  resetTitleCache?.();
});

test("isEnglishQuestion", () => {
  assert.equal(isEnglishQuestion("Can my landlord evict me?"), true);
  assert.equal(isEnglishQuestion("Ev sahibi beni atabilir mi"), false);
  assert.equal(isEnglishQuestion("hirsizligin cezasi ne"), false);
});
