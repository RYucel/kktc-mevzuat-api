/**
 * Query rewriting with an LLM: a citizen's question ("internetten aldığım
 * ürünü iade edebilir miyim?") in the vocabulary of the statutes ("mesafeli
 * sözleşme", "cayma hakkı") plus the names of the statutes that may answer
 * it. The LLM never writes the answer: its terms and statute names only feed
 * the search (a concept channel and canonical-statute rows), and the answer
 * stays a verbatim quote.
 */

import { foldTr } from "./text.js";

export interface QueryRewrite {
  /** Legal terms and phrases (at most 8). */
  terms: string[];
  /** Statute names the LLM thinks answer the question (at most 3). */
  laws: string[];
  /** Served from the rewrite cache (no LLM call). */
  cached?: boolean;
  /** The laws were picked from the list of real statute names by the default model, so they can be trusted (law_toc). */
  from_catalog?: boolean;
}

/** The daily LLM budget is used up; the search runs without the rewrite. */
export class RewriteLimitError extends Error {
  constructor(message = "LLM daily limit reached") {
    super(message);
    this.name = "RewriteLimitError";
  }
}

/** Rewrite models a request may ask for (rewrite_model=); the gemini ones only with the admin token. */
export const REWRITE_MODEL_NAMES = ["20b", "120b", "gemini-lite", "gemini-flash", "gemini-helium"] as const;
export type RewriteModel = (typeof REWRITE_MODEL_NAMES)[number];

export interface RewriteOptions {
  model?: RewriteModel;
  prompt?: RewritePrompt;
  /** The statute names (statuteNames, statuteCatalogV4), read only when the v3 prompt needs them. */
  catalog?: (prompt: RewritePrompt) => Promise<string[]>;
}

export interface QueryRewriter {
  rewrite(question: string, options?: RewriteOptions): Promise<QueryRewrite>;
}

/** Short reason of a failed rewrite for the daily counters: "429", "timeout", "daily_limit" ... */
export function rewriteFailure(error: unknown): string {
  if (error instanceof RewriteLimitError) return "daily_limit";
  const name = (error as { name?: string } | null)?.name ?? "";
  const message = error instanceof Error ? error.message : String(error);
  if (name === "TimeoutError" || name === "AbortError" || /timeout/i.test(message)) return "timeout";
  return /^Gemini rewrite (\d{3})/.exec(message)?.[1] ?? "other";
}

/**
 * Helium with the statute list, and the previous model when it cannot answer
 * (rate limit, timeout, credit out, daily limit): the search never goes without
 * a rewrite because Google refused one. Development set, 22 Dec 2026: the
 * expected statute named for 43 of 48 questions against 3 with gpt-oss-20b, the
 * right article first for 22 against 9. A request that names a model or a
 * prompt (measuring) goes to `second` unchanged and is not replaced.
 */
export function fallbackRewriter(first: QueryRewriter, second: QueryRewriter, onFallback?: (reason: string) => Promise<unknown>): QueryRewriter {
  return {
    async rewrite(question, options) {
      if (options?.model || options?.prompt) return second.rewrite(question, options);
      try {
        return { ...(await first.rewrite(question, { ...options, model: "gemini-helium", prompt: "v3" })), from_catalog: true };
      } catch (error) {
        const reason = rewriteFailure(error);
        console.warn("gemini rewrite failed, using the fallback model:", reason);
        await onFallback?.(reason)?.catch(() => undefined);
        return second.rewrite(question, options);
      }
    },
  };
}

const PROMPT_V1 = [
  "Sen Kuzey Kıbrıs Türk Cumhuriyeti (KKTC) mevzuatında arama yapan bir hukuk asistanısın.",
  "Kullanıcının sorusunu cevaplamayacaksın; yalnızca aramayı iyileştireceksin.",
  "1) terms: Sorunun konusunu yasalarda geçen hukuki terimlerle anlatan 3-8 kısa Türkçe terim veya ifade",
  "   (ör. günlük dildeki 'işten atılmak' için 'hizmet akdinin feshi', 'bildirimsiz fesih').",
  "2) laws: Bu soruyu cevaplayabilecek KKTC yasalarının (veya tüzüklerinin) olası adları, en çok 3, en olasısı önce.",
  "   Emin değilsen genel yasa adını yaz (ör. 'Ceza Yasası', 'İş Yasası'). Uydurma numara yazma.",
  'Yalnızca şu biçimde JSON döndür: {"terms": ["..."], "laws": ["..."]}',
].join("\n");

/**
 * v2 (11 Nov 2026): gpt-oss-20b answered v1 with Turkish-Republic names
 * ("KDV Kanunu", "Devlet Memurları Kanunu"), invented ones and even
 * Azerbaijani; most resolved to unrelated statutes. v2 states how KKTC names
 * statutes, forbids other countries' codes and prefers no name to a guess.
 * Example names are deliberately not from the eval set.
 */
const PROMPT_V2 = [
  "Sen Kuzey Kıbrıs Türk Cumhuriyeti (KKTC) mevzuatında arama yapan bir hukuk asistanısın.",
  "Kullanıcının sorusunu cevaplamayacaksın; yalnızca aramayı iyileştireceksin. Yalnızca Türkçe yaz.",
  "1) terms: Sorunun konusunu yasa metinlerinde geçebilecek hukuki terimlerle anlatan 3-8 kısa Türkçe terim veya ifade",
  "   (ör. günlük dildeki 'işten atılmak' için 'hizmet akdinin feshi', 'bildirimsiz fesih').",
  "2) laws: Bu soruyu düzenleyen KKTC yasalarının kısa adları, en çok 2, en olasısı önce.",
  "   KKTC'de yasaların adı '... Yasası', tüzüklerin adı '... Tüzüğü' biçimindedir; 'Kanun', 'Kanunu', 'Yönetmelik', 'Kodeks' kullanılmaz.",
  "   Türkiye Cumhuriyeti'nin veya başka bir ülkenin kanunlarını yazma. Yasa numarası yazma.",
  "   Adı konuyu söyleyen 2-4 kelimeyle yaz (ör. 'Orman Yasası', 'Ticari Sicil Yasası', 'Hayvan Sağlığı Yasası').",
  "   Emin değilsen laws boş liste olsun: yanlış bir ad, boş listeden daha kötüdür.",
  'Yalnızca şu biçimde JSON döndür: {"terms": ["..."], "laws": ["..."]}',
].join("\n");

/**
 * v3 (22 Dec 2026): v1 with the names of the KKTC statutes themselves, so the
 * model picks instead of guessing ("Borçlar Yasası", "İcra ve İflas Yasası" do
 * not exist in the KKTC). The list comes from the database (statuteNames), not
 * from any question set, and stays the same between calls so Google can serve
 * it from its prefix cache.
 */
const PROMPT_V3 = [
  "Sen Kuzey Kıbrıs Türk Cumhuriyeti (KKTC) mevzuatında arama yapan bir hukuk asistanısın.",
  "Kullanıcının sorusunu cevaplamayacaksın; yalnızca aramayı iyileştireceksin. Yalnızca Türkçe yaz.",
  "KKTC hukuku Türkiye hukuku değildir: özel hukuk ve ceza hukuku büyük ölçüde İngiliz döneminden kalan yasalara dayanır.",
  "1) terms: Sorunun konusunu yasa metinlerinde geçebilecek hukuki terimlerle anlatan 3-8 kısa Türkçe terim veya ifade",
  "   (ör. günlük dildeki 'işten atılmak' için 'hizmet akdinin feshi', 'bildirimsiz fesih').",
  "2) laws: Soruyu cevaplayan kuralı içeren yasalar, en çok 3, en olasısı önce. Adları yalnızca aşağıdaki listeden, yazıldığı gibi seç.",
  "   Dava açma veya usul yasasını değil, hakkın veya yasağın kendisini düzenleyen yasayı öne koy. Listede uygun yasa yoksa boş liste ver.",
  'Yalnızca şu biçimde JSON döndür: {"terms": ["..."], "laws": ["..."]}',
].join("\n");

/**
 * v4 (22 Dec 2026): v3 with the list of statuteCatalogV4: shorter names, and
 * more of the laws citizens ask about. To be measured against v3 before it becomes the default.
 */
const PROMPT_V4 = PROMPT_V3.replace("yazıldığı gibi seç.", "yazıldığı gibi seç (sondaki 'Yasası' kelimesi listede yazılmadı).");

export const REWRITE_PROMPT_NAMES = ["v1", "v2", "v3", "v4"] as const;
export type RewritePrompt = (typeof REWRITE_PROMPT_NAMES)[number];
export const REWRITE_PROMPTS: Record<RewritePrompt, string> = { v1: PROMPT_V1, v2: PROMPT_V2, v3: PROMPT_V3, v4: PROMPT_V4 };

/** Whether a prompt version lists the statute names. */
export const promptHasCatalog = (prompt: RewritePrompt): boolean => prompt === "v3" || prompt === "v4";

/** The instructions of a prompt version, with the statute names for v3 and v4. */
export function rewriteInstructions(prompt: RewritePrompt, catalog?: string[]): string {
  if (!promptHasCatalog(prompt) || !catalog?.length) return REWRITE_PROMPTS[prompt];
  return `${REWRITE_PROMPTS[prompt]}\n\nYasalar:\n${catalog.join("\n")}`;
}

/** Statutes that set up an office, a budget or a loan, or approve an agreement: never the answer to a citizen's question by name. */
const NOT_LISTED = /degisiklik|butce|onay|uygun bulun|kurulus|teskilat|personel|gecici|ek odenek|borclanma|istikraz|baremler|protokol|\blaw\b/;

/**
 * Acts left out of the v4 list: budgets, loans, treaties and protocols,
 * temporary rules, and acts that only amend, repeal or pardon. Laws that set
 * up an office stay in (v3 dropped them, and with them the traffic office,
 * public broadcasting and temporary staff laws).
 */
const NOT_LISTED_V4 =
  /\(?degisiklik\)?|butce|\bonay\b|onaylanma|uygun bulun|ek odenek|borclanma|istikraz|protokol|anlasma|gecici (?:kural|hukum)|uygulanmasinin durdurul|yururlukten kald|kaldirilmasi hakkinda|tadil eden|degistiren yasa|ozel af|bayrami af|icin af|tasarisi|\blaw\b/;
const LOWER_WORDS = new Set(["ve", "ile", "veya", "ilgili", "ilişkin", "hakkında"]);

/** One name in fewer tokens: capitals split into more tokens, and "Yasası" and "(Kuruluş, Görev ve Çalışma Esasları)" say nothing. */
export function compactName(title: string): string {
  const name = title
    .replace(/^\s*(?:\d+\/\d{4}\s+SAYILI|BÖLÜM\s+\d+|FASIL\s+\d+)\s+/i, "")
    .replace(/\s+/g, " ")
    .trim();
  const letters = [...name.replace(/[^\p{L}]/gu, "")];
  const upper = letters.filter((c) => c === c.toLocaleUpperCase("tr")).length;
  const text =
    upper > 0.7 * letters.length
      ? name
          .toLocaleLowerCase("tr")
          .split(" ")
          .map((w) => (LOWER_WORDS.has(w) ? w : w.replace(/\p{L}/u, (c) => c.toLocaleUpperCase("tr"))))
          .join(" ")
      : name;
  const short = text
    .replace(/\s+Yasas[ıi]$/iu, "")
    .replace(/\s*\(\s*Kurulu[^)]*\)?$/iu, "")
    .trim();
  return short.length >= 2 ? short : text;
}

/** The v4 list with the statute of each name, sorted; the first statute keeps a repeated name. */
export function statuteCatalogV4(titles: { id: string; title: string; text_status?: string }[]): { id: string; name: string }[] {
  const byKey = new Map<string, { id: string; name: string }>();
  for (const { id, title, text_status } of titles) {
    // a statute without text cannot be quoted, so naming it leads nowhere
    if (text_status === "metadata" || (!id.startsWith("yasa-") && !id.startsWith("anayasa"))) continue;
    if (NOT_LISTED_V4.test(foldTr(title))) continue;
    const name = compactName(title);
    const key = nameKey(name);
    if (!key || name.length > 160 || byKey.has(key)) continue;
    byKey.set(key, { id, name });
  }
  return [...byKey.entries()].sort((a, b) => (a[0] < b[0] ? -1 : 1)).map(([, entry]) => entry);
}

/** Letters and digits only, without the closing "Yasası": the list's name and the model's copy of it compare equal. */
export function nameKey(name: string): string {
  return foldTr(name)
    .replace(/[^\p{L}\p{N}]+/gu, " ")
    .trim()
    .replace(/ yasasi$/, "");
}

/**
 * Names of the principal statutes for the v3 prompt, sorted and without
 * duplicates: laws only (no regulations), no amendment, budget, organisation
 * or approval acts, no English originals.
 */
export function statuteNames(titles: { id: string; title: string }[]): string[] {
  const byKey = new Map<string, string>();
  for (const { id, title } of titles) {
    if (!id.startsWith("yasa-") && !id.startsWith("anayasa")) continue;
    const name = title
      .replace(/^\s*(?:\d+\/\d{4}\s+SAYILI|BÖLÜM\s+\d+|FASIL\s+\d+)\s+/i, "")
      .replace(/\s+/g, " ")
      .trim();
    const key = foldTr(name);
    if (!name || name.length > 120 || NOT_LISTED.test(key) || byKey.has(key)) continue;
    byKey.set(key, name);
  }
  return [...byKey.entries()].sort((a, b) => (a[0] < b[0] ? -1 : 1)).map(([, name]) => name);
}
export const DEFAULT_REWRITE_PROMPT: RewritePrompt = "v1";
/** The default prompt (kept for callers that predate versions). */
export const REWRITE_INSTRUCTIONS = REWRITE_PROMPTS[DEFAULT_REWRITE_PROMPT];

/** Pulls {terms, laws} out of the model's text; null if it is not usable. */
export function parseRewrite(text: string): QueryRewrite | null {
  const match = /\{[\s\S]*\}/.exec(text);
  if (!match) return null;
  let data: unknown;
  try {
    data = JSON.parse(match[0]);
  } catch {
    return null;
  }
  const list = (value: unknown, max: number, chars = 80) =>
    (Array.isArray(value) ? value : [])
      .filter((v): v is string => typeof v === "string")
      // Letters, digits and spaces only: the terms go into FTS expressions.
      .map((v) => v.replace(/[^\p{L}\p{N}\s]/gu, " ").replace(/\s+/g, " ").trim())
      .filter((v) => v.length >= 2 && v.length <= chars)
      .slice(0, max);
  const result = { terms: list((data as { terms?: unknown }).terms, 8), laws: list((data as { laws?: unknown }).laws, 3, 160) };
  return result.terms.length || result.laws.length ? result : null;
}

/** Gemini model ids by rewrite_model name. */
export const GEMINI_REWRITE_MODELS = {
  "gemini-lite": "gemini-3.5-flash-lite",
  "gemini-flash": "gemini-3.8-flash",
  "gemini-helium": "gemini-helium",
} as const;

/**
 * One rewrite with Google's generateContent, as the model's text. gpt-oss-20b
 * wrote nonsense for most everyday-language questions ("gilâz irtibat",
 * "Kohlenbauverordnung"; development set, 22 Dec 2026). The key goes in a
 * header, never in the URL. https://ai.google.dev/api/generate-content
 */
export async function geminiRewriteText(
  apiKey: string,
  model: string,
  instructions: string,
  question: string,
  options: { signal?: AbortSignal; fetcher?: typeof fetch } = {},
): Promise<string> {
  const list = { type: "array", items: { type: "string" } };
  const response = await (options.fetcher ?? fetch)(`https://generativelanguage.googleapis.com/v1beta/models/${model}:generateContent`, {
    method: "POST",
    headers: { "content-type": "application/json", "x-goog-api-key": apiKey },
    signal: options.signal,
    body: JSON.stringify({
      systemInstruction: { parts: [{ text: instructions }] },
      contents: [{ role: "user", parts: [{ text: `Soru: ${question}` }] }],
      generationConfig: {
        maxOutputTokens: 1024,
        // 3.8 Flash refuses "minimal" (HTTP 400); Flash-Lite and Helium take it.
        thinkingConfig: { thinkingLevel: /flash-lite|helium/.test(model) ? "MINIMAL" : "LOW" },
        responseMimeType: "application/json",
        responseJsonSchema: { type: "object", properties: { terms: list, laws: list }, required: ["terms", "laws"] },
      },
    }),
  });
  if (!response.ok) throw new Error(`Gemini rewrite ${response.status}: ${(await response.text()).slice(0, 200)}`);
  const data = (await response.json()) as { candidates?: { content?: { parts?: { text?: string; thought?: boolean }[] } }[] };
  return (data.candidates?.[0]?.content?.parts ?? [])
    .filter((part) => !part.thought && typeof part.text === "string")
    .map((part) => part.text)
    .join("");
}

const GENERIC = new Set([
  "yasa", "yasasi", "yasalari", "tuzuk", "tuzugu", "sayili", "ve", "ile", "bolum", "fasil",
  "kktc", "kuzey", "kibris", "turk", "cumhuriyeti", "hakkinda", "iliskin", "kanun", "kanunu",
]);

/** Common abbreviations in questions and LLM names (general, not eval-specific). */
const ABBREVIATIONS: [RegExp, string][] = [
  [/\bkdv\b/g, "katma deger vergisi"],
  [/\bcmuy\b/g, "ceza muhakemeleri usulu"],
  [/\bhmuy\b/g, "hukuk muhakemeleri usulu"],
];

function expand(folded: string): string {
  return ABBREVIATIONS.reduce((text, [re, full]) => text.replace(re, full), folded);
}

function words(text: string): string[] {
  return expand(foldTr(text))
    .split(/[^\p{L}\p{N}]+/u)
    .filter((w) => w.length >= 2 && !GENERIC.has(w) && !/^\d+$/.test(w));
}

const isRegulation = (folded: string) => /\btuzu/.test(folded);

/**
 * Statute ids for the LLM's names, matched on word-prefixes of the titles:
 * "Tüketicinin Korunması Yasası" finds "Tüketicileri Koruma Yasası", and one
 * wrong word is tolerated in longer names.
 * A law outranks a regulation (tüzük) unless the name says tüzük; amendment
 * laws only when the name asks for one; shorter titles win ties.
 */
export function resolveLawsDetailed(
  titles: { id: string; title: string }[],
  names: string[],
  perName = 1,
): { id: string; strong: boolean }[] {
  const out: { id: string; strong: boolean }[] = [];
  for (const name of names) {
    const nameWords = words(name);
    const stems = nameWords.map((w) => w.slice(0, Math.min(4, w.length)));
    if (!stems.length) continue;
    const foldedName = foldTr(name);
    const wantsAmendment = /degisiklik/.test(foldedName);
    const wantsRegulation = isRegulation(foldedName);
    const best: { id: string; score: number; len: number; strong: boolean }[] = [];
    for (const { id, title } of titles) {
      const folded = foldTr(title);
      if (!wantsAmendment && /degisiklik/.test(folded)) continue;
      const titleWords = words(title);
      const found = stems.filter((stem) => titleWords.some((w) => w.startsWith(stem))).length;
      // The name's first word (its subject: "Hayvan", "Kira") must be there.
      if (!titleWords.some((w) => w.startsWith(stems[0]))) continue;
      // One wrong word only in names of three or more words: in two-word names
      // it matched unrelated laws ("Karayolları Trafik" -> "Karasuları").
      const needed = stems.length >= 3 ? stems.length - 1 : stems.length;
      if (found < needed || titleWords.length > stems.length + 4) continue;
      const exact = nameWords.filter((w) => titleWords.includes(w)).length;
      // The document type decides, not only the title: a mahkemeler regulation
      // is titled "Katma Değer Vergisi Yasası" (tuzuk-201-2020) and tied with
      // the law itself (11 Nov 2026).
      const regulation = isRegulation(folded) || id.startsWith("tuzuk-");
      const kind = regulation === wantsRegulation ? 0.5 : 0;
      // Strong: every word of the name is in the title and the title adds at
      // most two words ("Kira (Denetim) Yasası" for "Kira Yasası"). One-word
      // overlaps ("Hayvan Koruma Kanunu" -> "Abone ve Tüketici Hakları") are weak.
      const strong = found === stems.length && titleWords.length <= stems.length + 2;
      best.push({ id, score: found + 0.3 * exact + kind - 0.1 * Math.max(0, titleWords.length - found), len: folded.length, strong });
    }
    best.sort((a, b) => b.score - a.score || a.len - b.len);
    for (const hit of best.slice(0, perName)) if (!out.some((o) => o.id === hit.id)) out.push({ id: hit.id, strong: hit.strong });
  }
  return out;
}

export function resolveLaws(titles: { id: string; title: string }[], names: string[], perName = 1): string[] {
  return resolveLawsDetailed(titles, names, perName).map((hit) => hit.id);
}

/**
 * Statutes the question names itself, independent of the LLM rewrite: every
 * content word of the title starts a word of the question ("Haldeki …
 * hakem heyetine" names "Hal Hakem Heyeti Tüzüğü"). The rewrite missed such
 * names (gpt-oss-20b answered "Adli İşlemler Kanunu" for the Hal Hakem Heyeti
 * question, 20 Dec 2026), and the statute never reached the candidates.
 * One-word titles only for words of 6 letters or more ("Sayıştay Yasası"),
 * so "Hal", "İş" or "Kira" alone name nothing. Longest titles first, at most
 * `limit`; a title inside a longer hit is dropped ("Hal Yasası" under "Hal
 * Hakem Heyeti Tüzüğü").
 */
export function titleMentions(titles: { id: string; title: string }[], question: string, limit = 2): string[] {
  const qWords = words(question);
  if (!qWords.length) return [];
  const found: { id: string; n: number; words: string[] }[] = [];
  for (const { id, title } of titles) {
    if (/degisiklik/.test(foldTr(title))) continue;
    const tWords = [...new Set(words(title))];
    if (!tWords.length || tWords.length > 6) continue;
    if (tWords.length === 1 && tWords[0].length < 6) continue;
    const ok = tWords.every((w) => {
      // Drop the last letter for the inflection ("Heyeti" -> "heyetine");
      // two letters made "Elektrik" a prefix of "elektronik".
      const stem = w.length <= 4 ? w : w.slice(0, w.length - 1);
      return qWords.some((q) => q.startsWith(stem));
    });
    if (ok) found.push({ id, n: tWords.length, words: tWords });
  }
  found.sort((a, b) => b.n - a.n);
  const out: typeof found = [];
  for (const hit of found) {
    if (out.some((o) => hit.words.every((w) => o.words.includes(w)))) continue;
    if (!out.some((o) => o.id === hit.id)) out.push(hit);
    if (out.length >= limit) break;
  }
  return out.map((o) => o.id);
}
