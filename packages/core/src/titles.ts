import { foldTr } from "./text.js";
import type { Store } from "./types.js";

const LEGISLATION = ["yasa", "tuzuk", "anayasa", "yonetmelik", "emirname", "kararname", "andlasma"];
const TTL_MS = 10 * 60 * 1000;

export interface StatuteTitle {
  id: string;
  title: string;
  type: string;
  source: string;
  /** Readable name from the build (crawler/kktc/cards.py); empty for older builds. */
  display?: string;
  number?: string | null;
  text_status?: string;
  /** Regulations: the law they are made under (crawler/kktc/parents.py). */
  parent?: string;
  /** Subject categories (crawler/kktc/categories.py); empty for older builds. */
  categories?: string[];
  /** The same statute is held under this other id (crawler/kktc/duplicates.py). */
  duplicate_of?: string;
  /** Length of the text; decides whether a translation is complete enough to stand for the English original. */
  content_chars?: number;
}

let cache: { at: number; titles: StatuteTitle[]; superseded: Set<string>; english: Set<string> } | null = null;

type TitleCache = NonNullable<typeof cache>;

/**
 * Loads under way, per store. The steps of one answer that run side by side
 * share one read of the ~5,000 titles. Not shared between requests: a Worker
 * may not wait on another request's I/O.
 */
const loading = new WeakMap<Store, Promise<TitleCache>>();

function load(store: Store): Promise<TitleCache> {
  if (cache && Date.now() - cache.at < TTL_MS) return Promise.resolve(cache);
  const running = loading.get(store);
  if (running) return running;
  const task = readTitles(store).finally(() => loading.delete(store));
  loading.set(store, task);
  return task;
}

async function readTitles(store: Store): Promise<TitleCache> {
  const now = Date.now();
  const rows = await store.all(
    `SELECT id, title, type, source, number, text_status, content_chars, json_extract(extra_json, '$.display_title') AS display, json_extract(extra_json, '$.parent_law') AS parent, json_extract(extra_json, '$.categories') AS categories, json_extract(extra_json, '$.duplicate_of') AS duplicate_of FROM documents WHERE type IN (${LEGISLATION.map(() => "?").join(",")})`,
    LEGISLATION,
  );
  const titles = rows.map((row) => ({
    id: String(row.id),
    title: String(row.title ?? ""),
    type: String(row.type ?? ""),
    source: String(row.source ?? ""),
    display: row.display ? String(row.display) : "",
    number: row.number ? String(row.number) : null,
    text_status: String(row.text_status ?? ""),
    ...(row.parent ? { parent: String(row.parent) } : {}),
    ...(row.categories ? { categories: parseCategories(row.categories) } : {}),
    ...(row.duplicate_of ? { duplicate_of: String(row.duplicate_of) } : {}),
    ...(row.content_chars ? { content_chars: Number(row.content_chars) } : {}),
  }));
  const english = englishOriginals(titles);
  cache = { at: now, titles, superseded: new Set([...supersededCopies(titles), ...english]), english };
  return cache;
}

/**
 * Regulations made under a law (from their opening text), without amendment
 * instruments, superseded copies or documents without text.
 */
export async function regulationsOf(store: Store, lawId: string): Promise<StatuteTitle[]> {
  const { titles, superseded } = await load(store);
  return titles.filter(
    (t) => t.parent === lawId && t.type === "tuzuk" && !isAmendment(t.title) && !superseded.has(t.id) && t.text_status !== "metadata",
  );
}

function parseCategories(value: unknown): string[] {
  try {
    const parsed = typeof value === "string" ? JSON.parse(value) : value;
    return Array.isArray(parsed) ? parsed.map(String) : [];
  } catch {
    return [];
  }
}

/** Documents in a subject category (statutes only; empty before a build with categories). */
export async function categoryDocuments(store: Store, category: string): Promise<Set<string>> {
  const { titles } = await load(store);
  return new Set(titles.filter((t) => t.categories?.includes(category)).map((t) => t.id));
}

/** A statute's categories (empty if unknown). */
export async function documentCategories(store: Store, id: string): Promise<string[]> {
  const { titles } = await load(store);
  return titles.find((t) => t.id === id)?.categories ?? [];
}

/** Statutes per category (types counted separately), for GET /v1/categories. */
export async function categoryCounts(store: Store): Promise<Map<string, Record<string, number>>> {
  const { titles, superseded } = await load(store);
  const counts = new Map<string, Record<string, number>>();
  for (const t of titles) {
    if (superseded.has(t.id) || isAmendment(t.title) || t.text_status === "metadata") continue;
    for (const c of t.categories ?? []) {
      const entry = counts.get(c) ?? {};
      entry[t.type] = (entry[t.type] ?? 0) + 1;
      counts.set(c, entry);
    }
  }
  return counts;
}

/** The law a regulation is made under, with its readable name. */
export async function parentLaw(store: Store, id: string): Promise<{ id: string; title: string } | null> {
  const { titles } = await load(store);
  const parent = titles.find((t) => t.id === id)?.parent;
  if (!parent) return null;
  const law = titles.find((t) => t.id === parent);
  return law ? { id: law.id, title: law.display || law.title } : null;
}

/** Readable names (display_title) by id, for citation lines. */
export async function displayNames(store: Store): Promise<Map<string, string>> {
  const { titles } = await load(store);
  return new Map(titles.filter((t) => t.display).map((t) => [t.id, t.display!]));
}

/** Titles of all statutes, cached per isolate for ten minutes (one small D1 read). */
export async function legislationTitles(store: Store): Promise<{ id: string; title: string; text_status?: string }[]> {
  return (await load(store)).titles;
}

/**
 * Statutes whose consolidated copy from mevzuat.gov.ct.tr is also in the
 * database, and English originals held in Turkish too. For a question asked
 * in English the originals stay (forQuestion).
 */
export async function supersededStatutes(store: Store, forQuestion?: string): Promise<Set<string>> {
  const { superseded, english } = await load(store);
  if (!forQuestion || !isEnglishQuestion(forQuestion)) return superseded;
  return new Set([...superseded].filter((id) => !english.has(id)));
}

/**
 * "yasa-09-1976" -> "yasa-9-1976" (crawler/kktc/textproc.py canonical_id):
 * documents once stored with a zero-padded number are found by either id.
 */
export function canonicalDocId(id: string): string {
  return id.replace(/(?<![0-9])0+(?=[0-9])/g, "");
}

/** "Mal ve Hizmetlerin Etiket, Tarife ve Fiyat Listeleri Tüzüğü" -> "mal ve hizmetlerin etiket tarife ve fiyat listeleri tuzugu". */
export function titleKey(title: string): string {
  return foldTr(title)
    .replace(/\([^)]*\)/g, " ")
    .replace(/[^\p{L}\s]/gu, " ")
    .replace(/\s+/g, " ")
    .trim();
}

/**
 * Amendment instruments ("... (Değişiklik) Tüzüğü"): their text only says which
 * articles of another statute change, so they never answer a question.
 */
export function isAmendment(title: string): boolean {
  return /degisiklik/.test(foldTr(title));
}

/**
 * mahkemeler.net copies of a statute whose consolidated text from
 * mevzuat.gov.ct.tr we also hold (same type and title). The mahkemeler copy is
 * the text as first published, without later amendments, and its article
 * numbers can differ: on 2026-11-10 "tuzuk-869 Madde 4" was quoted for the
 * consolidated regulation's Madde 9. Also copies the build found by text
 * under another title (duplicate_of).
 */
export function supersededCopies(titles: StatuteTitle[]): Set<string> {
  const official = new Set(titles.filter((t) => t.source === "gov").map((t) => `${t.type}|${titleKey(t.title)}`));
  return new Set(
    titles
      .filter(
        (t) => !!t.duplicate_of || (t.source !== "gov" && !isAmendment(t.title) && official.has(`${t.type}|${titleKey(t.title)}`)),
      )
      .map((t) => t.id),
  );
}

/** A translation shorter than this share of the English text is incomplete (yasa-fasil-5 "İflas Yasası": 32 of 141 articles, 0.10). */
const TRANSLATION_MIN_SHARE = 0.5;

/** The English Companies Law (chapter 113) is stored in two parts. */
const ENGLISH_PARTS: Record<string, string> = { "yasa-113a": "113", "yasa-113b": "113" };

/**
 * Colonial-era English originals ("Criminal Code", yasa-154) of a Fasıl
 * statute we also hold in Turkish (yasa-fasil-154), usually with later amendments.
 * The number is the chapter number, so the pair is certain. The original is
 * kept when the Turkish text is missing, clearly incomplete, or is another
 * statute's text under this title (duplicate_of: yasa-fasil-27).
 */
export function englishOriginals(titles: StatuteTitle[]): Set<string> {
  const byId = new Map(titles.map((t) => [t.id, t]));
  const out = new Set<string>();
  for (const t of titles) {
    const chapter = ENGLISH_PARTS[t.id] ?? /^yasa-(\d+)$/.exec(t.id)?.[1];
    const turkish = chapter ? byId.get(`yasa-fasil-${chapter}`) : undefined;
    if (!turkish || turkish.text_status !== "full" || turkish.duplicate_of || !turkish.content_chars) continue;
    if (turkish.content_chars >= TRANSLATION_MIN_SHARE * (t.content_chars ?? 0)) out.add(t.id);
  }
  return out;
}

/** "What is the penalty for theft?": two common English words, no Turkish letters. */
export function isEnglishQuestion(q: string): boolean {
  if (/[çğışöüÇĞİŞÖÜ]/.test(q)) return false;
  const words = new Set(q.toLowerCase().match(/[a-z]+/g) ?? []);
  const common = ["the", "of", "is", "are", "what", "how", "for", "can", "my", "to", "in", "if", "does", "do", "i", "a", "an", "law", "and", "when", "which", "who"];
  return common.filter((w) => words.has(w)).length >= 2;
}

/**
 * Common names that are not in the titles (checked against each title).
 * Kept small and general: what people call these statutes, not eval wording.
 */
export const STATUTE_ALIASES: Record<string, string[]> = {
  "yasa-fasil-154": ["Ceza Yasası", "Ceza Kanunu", "Fasıl 154"],
  "yasa-fasil-155": ["Ceza Muhakemeleri Usulü Yasası", "CMUY", "Fasıl 155"],
  "yasa-fasil-6": ["Hukuk Muhakemeleri Usulü Yasası", "HMUY", "Fasıl 6"],
  "yasa-fasil-148": ["Haksız Fiiller Yasası", "Fasıl 148"],
  "yasa-fasil-149": ["Sözleşmeler Yasası", "Fasıl 149"],
  "yasa-fasil-113": ["Şirketler Yasası", "Fasıl 113"],
  "yasa-fasil-195": ["Miras Yasası", "Vasiyetnameler ve Veraset Yasası", "Fasıl 195"],
  "yasa-1-1998": ["Aile Yasası", "Evlenme ve Boşanma Yasası", "Aile Hukuku"],
  "yasa-22-1992": ["İş Yasası", "İş Kanunu"],
  "yasa-40-2003": ["Tüketici Yasası", "Tüketicinin Korunması Yasası"],
  "yasa-89-2007": ["Kişisel Veriler Yasası", "KVKK"],
  "yasa-17-1981": ["Kira Yasası"],
  "yasa-24-1982": ["Gelir Vergisi Yasası"],
  "yasa-47-1992": ["KDV Yasası", "Katma Değer Vergisi Yasası"],
  "yasa-16-1976": ["Sosyal Sigortalar Yasası"],
  "yasa-73-2007": ["Sosyal Güvenlik Yasası"],
  "yasa-7-1979": ["Kamu Görevlileri Yasası", "Memurlar Yasası"],
  "yasa-35-2010": ["Kat Mülkiyeti Yasası"],
  "yasa-43-1991": ["Ceza Puanı Yasası", "Trafik Cezaları Yasası"],
  "yasa-8-2013": ["Hayvan Refahı Yasası", "Hayvan Hakları Yasası"],
  "anayasa-kktc-anayasasi": ["Anayasa", "KKTC Anayasası"],
};

function nameWords(text: string): string[] {
  return foldTr(text)
    .split(/[^\p{L}\p{N}]+/u)
    .filter((w) => w.length >= 2 && !["yasasi", "yasa", "tuzugu", "tuzuk", "kanunu", "kanun", "ve", "ile", "sayili", "kktc"].includes(w));
}

export interface StatuteHit {
  id: string;
  name: string;
  title: string;
  type: string;
  text_status: string;
  /** Laws: regulations made under it (yasa_bul). */
  regulations?: { id: string; name: string }[];
  /** Regulations: the law it is made under. */
  parent_law?: { id: string; name: string };
  categories?: string[];
}

/** Statutes whose name, readable name or common name matches (yasa_bul / GET /v1/statutes). */
export async function findStatutes(store: Store, name: string, limit = 10): Promise<StatuteHit[]> {
  const { titles, superseded } = await load(store);
  const words = nameWords(name);
  const number = name.match(/\b(\d{1,4})\s*\/\s*(\d{4})\b/);
  if (!words.length && !number) return [];
  const scored: { t: StatuteTitle; score: number }[] = [];
  for (const t of titles) {
    if (superseded.has(t.id) || isAmendment(t.title)) continue;
    if (number && t.number === `${Number(number[1])}/${number[2]}`) {
      scored.push({ t, score: 100 });
      continue;
    }
    let best = 0;
    for (const candidate of [t.title, t.display ?? "", ...(STATUTE_ALIASES[t.id] ?? [])]) {
      if (!candidate) continue;
      const cw = nameWords(candidate);
      const found = words.filter((w) => cw.some((c) => c.startsWith(w.slice(0, Math.min(5, w.length))))).length;
      if (!found) continue;
      const score = found / words.length - 0.02 * Math.max(0, cw.length - found) + (t.text_status === "metadata" ? -0.2 : 0);
      best = Math.max(best, score);
    }
    if (best >= 0.5) scored.push({ t, score: best });
  }
  return scored
    .sort((a, b) => b.score - a.score || (a.t.display || a.t.title).length - (b.t.display || b.t.title).length)
    .slice(0, limit)
    .map(({ t }) => {
      // A law's regulations (from their opening text), for searching one of them with `belge`.
      const regulations =
        t.type === "yasa"
          ? titles
              .filter((r) => r.parent === t.id && r.type === "tuzuk" && !isAmendment(r.title) && !superseded.has(r.id) && r.text_status !== "metadata")
              .slice(0, 30)
              .map((r) => ({ id: r.id, name: r.display || r.title }))
          : [];
      const parent = t.parent ? titles.find((p) => p.id === t.parent) : undefined;
      return {
        id: t.id,
        name: t.display || t.title,
        title: t.title,
        type: t.type,
        text_status: t.text_status ?? "",
        ...(regulations.length ? { regulations } : {}),
        ...(parent ? { parent_law: { id: parent.id, name: parent.display || parent.title } } : {}),
        ...(t.categories?.length ? { categories: t.categories } : {}),
      };
    });
}

/** Statutes with text, without amendments and superseded copies, by name (katalog / GET /v1/statutes). */
export async function statuteCatalog(
  store: Store,
  type?: string,
  page = 1,
  pageSize = 200,
  category?: string,
): Promise<{ total: number; items: StatuteHit[] }> {
  const { titles, superseded } = await load(store);
  const all = titles
    .filter(
      (t) =>
        (!type || t.type === type) &&
        (!category || !!t.categories?.includes(category)) &&
        t.text_status !== "metadata" &&
        !superseded.has(t.id) &&
        !isAmendment(t.title),
    )
    .map((t) => ({
      id: t.id,
      name: t.display || t.title,
      title: t.title,
      type: t.type,
      text_status: t.text_status ?? "",
      ...(t.categories?.length ? { categories: t.categories } : {}),
    }))
    .sort((a, b) => a.name.localeCompare(b.name, "tr"));
  return { total: all.length, items: all.slice((page - 1) * pageSize, page * pageSize) };
}

/** Test hook. */
export function resetTitleCache(): void {
  cache = null;
}
