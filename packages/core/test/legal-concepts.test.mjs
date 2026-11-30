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
