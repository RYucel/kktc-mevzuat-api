import test from "node:test";
import assert from "node:assert/strict";
import { detectConcepts } from "../.test-build/legal-concepts.js";

test("a trigger matches only at the start of a word", () => {
  // "eşim" sits inside "kesimhane": a slaughterhouse query is not a family-law question
  assert.ok(!detectConcepts("Gönyeli kesimhane").some((c) => c.id === "aile"));
  assert.ok(detectConcepts("eşimden boşanmak istiyorum").some((c) => c.id === "aile"));
});
