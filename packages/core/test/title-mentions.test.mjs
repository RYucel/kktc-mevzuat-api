import assert from "node:assert/strict";
import test from "node:test";
import { titleMentions } from "../.test-build/rewrite.js";

const titles = [
  { id: "tuzuk-hal-hakem-heyeti-tuzugu", title: "HAL HAKEM HEYETİ TÜZÜĞÜ" },
  { id: "yasa-9-2023", title: "9/2023 SAYILI HAL YASASI" },
  { id: "yasa-18-1978", title: "Sayıştay Yasası" },
  { id: "yasa-fasil-170", title: "Elektrik Yasası" },
  { id: "yasa-17-1981", title: "Kira (Denetim) Yasası" },
];

test("a question naming a statute in its own words finds it", () => {
  assert.deepEqual(titleMentions(titles, "Haldeki bir anlaşmazlık için hakem heyetine nasıl başvurulur?"), ["tuzuk-hal-hakem-heyeti-tuzugu"]);
  assert.deepEqual(titleMentions(titles, "Sayıştay hangi kurumların hesaplarını denetler?"), ["yasa-18-1978"]);
});

test("short one-word titles and near words name nothing", () => {
  assert.deepEqual(titleMentions(titles, "Haldeki fiyatlar kim belirler?"), []);
  assert.deepEqual(titleMentions(titles, "Elektronik tebligatı kimler alabilir?"), []);
  assert.deepEqual(titleMentions(titles, "Kira bedeli nasıl artırılır?"), []);
});

test("title mentions are on by default for answers", async () => {
  const { ANSWER_DEFAULTS } = await import("../.test-build/operations.js");
  assert.equal(ANSWER_DEFAULTS.title_mentions, true);
});
