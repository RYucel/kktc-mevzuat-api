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
