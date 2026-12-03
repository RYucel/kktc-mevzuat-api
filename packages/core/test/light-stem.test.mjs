import test from "node:test";
import assert from "node:assert/strict";
import { buildMatch, lightStem } from "../.test-build/text.js";

test("light stem strips inflection so prefix search finds the base word", () => {
  const cases = {
    vizesi: "vize", ilaci: "ilac", ulkeyi: "ulke", otelin: "otel", belgesi: "belge",
    kefaletle: "kefalet", gidaya: "gida", icerigin: "iceri", yasasi: "yasa", calisanlarin: "calisan",
  };
  for (const [word, stem] of Object.entries(cases)) assert.equal(lightStem(word), stem, word);
  // short words, verbs and words without an ending stay
  for (const word of ["kira", "yasa", "faiz", "tescil", "ithal", "organik", "istenir", "edilen"]) assert.equal(lightStem(word), word, word);
});

test("stem=1 changes only the prefix terms of the match expression", () => {
  assert.equal(buildMatch("Vizesi iptal edilen yabancıdan", "all"), "vizesi* AND iptal* AND edilen* AND yabancidan*");
  assert.equal(buildMatch("Vizesi iptal edilen yabancıdan", "all", true), "vize* AND iptal* AND edilen* AND yabanci*");
  assert.equal(buildMatch("24/1982 sayılı yasa", "all", true), '"24 1982" AND sayil* AND yasa*');
});
