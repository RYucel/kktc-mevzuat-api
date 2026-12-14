import test from "node:test";
import assert from "node:assert/strict";
import { detectConcepts } from "../.test-build/legal-concepts.js";

test("a trigger matches only at the start of a word", () => {
  // "eşim" sits inside "kesimhane": a slaughterhouse query is not a family-law question
  assert.ok(!detectConcepts("Gönyeli kesimhane").some((c) => c.id === "aile"));
  assert.ok(detectConcepts("eşimden boşanmak istiyorum").some((c) => c.id === "aile"));
});

test("parliamentary immunity questions go to the Anayasa", () => {
  for (const q of ["milletvekili dokunulmazlığı ne zaman kaldırılır", "yasama dokunulmazlığı", "milletvekilliğinin düşmesi"]) {
    const concepts = detectConcepts(q);
    assert.equal(concepts[0]?.id, "yasama-dokunulmazligi", q);
    assert.deepEqual(concepts[0].primary, ["anayasa-kktc-anayasasi"]);
  }
});

test("a named concept backs its primary statute against a disagreeing rewrite", async () => {
  const { conceptBacks } = await import("../.test-build/operations.js");
  assert.ok(conceptBacks("milletvekili dokunulmazlığı ne zaman kaldırılır", "anayasa-kktc-anayasasi"));
  assert.ok(!conceptBacks("milletvekili dokunulmazlığı ne zaman kaldırılır", "yasa-56-1983"));
  assert.ok(!conceptBacks("Gönyeli kesimhane", "yasa-1-1998"));
});

test("only authoritative concepts back their statute", async () => {
  const { conceptBacks } = await import("../.test-build/operations.js");
  // "aile" has yasa-1-1998 as primary but is not authoritative
  assert.ok(!conceptBacks("boşanma davası nasıl açılır", "yasa-1-1998"));
});

test("words that only start like a trigger do not match it", () => {
  const ids = (q) => detectConcepts(q).map((c) => c.id);
  assert.ok(!ids("kamu harcamalarının denetimi").includes("vergi"));
  assert.ok(!ids("ihracat teşviki nasıl alınır").includes("kamu-gorevlisi"));
  assert.ok(!ids("başvuru elektronik posta aracılığıyla yapılır mı").includes("trafik"));
  assert.ok(!ids("şirket yöneticisinin sorumluluğu").includes("kat-mulkiyeti"));
  assert.ok(ids("harç ne kadar").includes("vergi"));
  assert.ok(ids("memur ihraç cezası").includes("kamu-gorevlisi"));
  assert.ok(ids("aracın muayenesi ne zaman yapılır").includes("trafik"));
  assert.ok(ids("apartman yöneticisi aidat toplayabilir mi").includes("kat-mulkiyeti"));
});

test("a gun or animal licence is not a building permit", () => {
  const ids = (q) => detectConcepts(q).map((c) => c.id);
  assert.ok(!ids("ruhsatsız tabanca taşımanın cezası").includes("imar"));
  assert.ok(!ids("damızlık aygır ruhsatı ne zamana kadar geçerli").includes("imar"));
  assert.ok(ids("inşaat ruhsatı almadan ev yapılabilir mi").includes("imar"));
});

test("vocabulary gaps found in the eval (8 Dec 2026)", async () => {
  const { detectConcepts, LEGAL_CONCEPTS } = await import("../.test-build/legal-concepts.js");
  const ids = (q) => detectConcepts(q).map((c) => c.id);
  assert.ok(ids("Dış ticaret kurallarını çiğneyen biri aynı suç için iki kez cezalandırılabilir mi?").includes("ayni-suc-iki-ceza"));
  assert.ok(ids("İzinsiz reklam mesajı gönderilmesine karşı ne yapabilirim?").includes("kisisel-veri"));
  assert.ok(LEGAL_CONCEPTS.find((c) => c.id === "kisisel-veri").expand.includes("doğrudan pazarlama"));
  assert.ok(!ids("İki kez evlenmek suç mu?").includes("ayni-suc-iki-ceza"));
});

test("buying online or by phone is a consumer question", () => {
  for (const q of [
    "İnternetten veya telefonla yaptığım alışverişten vazgeçebilir miyim?",
    "İnternetten aldığım ürünü iade edebilir miyim?",
    "Online alışverişte cayma süresi kaç gün?",
  ]) {
    assert.equal(detectConcepts(q)[0]?.id, "tuketici", q);
  }
  // not every "alışveriş": a tax refund question stays a tax question
  assert.ok(!detectConcepts("Maaşlı biri olarak yaptığım alışverişlerden yüzde kaç vergi iadesi alabilirim?").some((c) => c.id === "tuketici"));
  // nor every "telefonla"
  assert.ok(!detectConcepts("Bahis şirketleri telefonla bahis alabilir mi?").some((c) => c.id === "tuketici"));
});

test("an accident at home is an occupier's liability question", () => {
  for (const q of [
    "Evime çağırdığım tesisatçı düşüp yaralanırsa ev sahibi olarak sorumlu muyum?",
    "Evime tamir için çağırdığım tesisatçı düşüp yaralanırsa ev sahibi olarak sorumlu olur muyum?",
    "Evime gelen ustaya, işte yaralanırsa benden tazminat istemeyeceğine dair bir belge imzalatırsam bu geçerli olur mu?",
  ]) {
    assert.equal(detectConcepts(q)[0]?.id, "zilyet-sorumluluk", q);
  }
  // a plumber's licence is not
  assert.ok(!detectConcepts("Tesisatçı ruhsatı nasıl alınır?").some((c) => c.id === "zilyet-sorumluluk"));
});
