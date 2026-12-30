import {
  articleListSql,
  articleSql,
  buildCountSql,
  buildSearchSql,
  buildSearchSqlFull,
  ARTICLE_PAIRS_PER_QUERY,
  CHUNK_PAIRS_PER_QUERY,
  chunkRowsSql,
  chunksForArticlesSql,
  tocSql,
  chunksSql,
  documentSql,
  inDocArticlesSql,
  primaryDocsSql,
  recentSql,
  STATS_SQL,
} from "./sql.js";
import { buildCitation } from "./citation.js";
import { conceptMatch, type LegalConcept, matchConcepts } from "./legal-concepts.js";
import { ANSWER_CANDIDATES, ANSWER_PASSAGES, CHILDREN_OPTIONS, LAW_PICK_OPTIONS, RERANK_CANDIDATES, RERANK_MODEL, RerankLimitError, TOC_OPTIONS, wantsRerank } from "./rerank.js";
import { findTerms, TERM_HITS, type TermHit } from "./terms.js";
import { categoryName } from "./categories.js";
import { canonicalDocId, categoryDocuments, displayNames, documentCategories, isAmendment, legislationTitles, parentLaw, regulationsOf, STATUTE_ALIASES, supersededStatutes } from "./titles.js";
import { nameKey, resolveLawsDetailed, RewriteLimitError, type RewritePrompt, statuteCatalogV4, statuteNames, titleMentions } from "./rewrite.js";
import { reciprocalRankFusion, type SemanticHit, wantsSemantic } from "./semantic.js";
import {
  baseArticleRef,
  buildMatch,
  clefPassage, passageWindows,
  foldTr,
  makeHighlights,
  makeSnippet,
  normalizeArticleRef,
  stemCoverage,
  stemMatch,
  truncate,
} from "./text.js";
import {
  type AnswerQuote,
  type AnswerResponse,
  type ApiMeta,
  type ArticleResponse,
  type Chunk,
  type ConfidenceCap,
  type DocumentDetail,
  type DocumentResponse,
  type DocumentSummary,
  type QueryRewriteInfo,
  type RecentResponse,
  type SearchGroupItem,
  type SearchParams,
  type SearchResponse,
  type SearchResult,
  type StatsResponse,
  type Store,
  type StoreRow,
  TYPE_LABELS,
} from "./types.js";

const API_NAME = "KKTC Mevzuat API";

export function apiMeta(origin: string): ApiMeta {
  return {
    api: API_NAME,
    docs: `${origin}/llms.txt`,
    openapi: `${origin}/openapi.json`,
    mcp: `${origin}/mcp`,
    hint:
      "Arama: GET /v1/search?q=nafaka. Tam metin: GET /v1/documents/{id}?format=markdown. " +
      "Madde: GET /v1/documents/{id}/articles/12. LLM kullanım talimatları: /llms.txt.",
    disclaimer:
      "Metinler resmî kaynaklardan otomatik derlenmiştir; bağlayıcı/resmî metin için source_url " +
      "alanındaki kaynağa başvurun. Yürürlük ve değişiklikler için güncel Resmî Gazete kontrol edilmelidir.",
    generated_at: new Date().toISOString(),
  };
}

function asString(value: unknown): string | null {
  return value === null || value === undefined ? null : String(value);
}

function asNumber(value: unknown): number | null {
  return value === null || value === undefined ? null : Number(value);
}

function parseJson(value: unknown): unknown {
  if (typeof value !== "string" || !value) return null;
  try {
    return JSON.parse(value);
  } catch {
    return null;
  }
}

function consolidatedThrough(extra: unknown): string | null {
  if (!extra || typeof extra !== "object") return null;
  const info = (extra as Record<string, unknown>).consolidation as { through?: unknown } | undefined;
  return info && typeof info.through === "string" ? info.through : null;
}

/**
 * "ocr" when the text was read from a scanned PDF by an OCR model (the build
 * records extra.extraction.method); null for text taken from the file itself.
 */
export function textMethod(extra: unknown): string | null {
  if (!extra || typeof extra !== "object") return null;
  const info = (extra as Record<string, unknown>).extraction as { method?: unknown } | undefined;
  return info && info.method === "ocr" ? "ocr" : null;
}

/** Shown wherever an OCR text is quoted: it may differ from the official PDF. */
export const OCR_NOTE = "taranmış PDF'ten OCR ile okunmuş metin; harf ve rakam hatası olabilir";

/** "25/2026 sayılı değişikliğe kadar" or "13.02.2024 tarihli değişikliğe kadar". */
export function consolidationLabel(through: string | null): string | null {
  if (!through) return null;
  const date = /^(\d{4})-(\d{2})-(\d{2})$/.exec(through);
  return date
    ? `${date[3]}.${date[2]}.${date[1]} tarihli değişikliğe kadar birleştirilmiş metin`
    : `${through} sayılı değişikliğe kadar birleştirilmiş metin`;
}

const LEGISLATION_TYPES = new Set([
  "yasa",
  "tuzuk",
  "anayasa",
  "yonetmelik",
  "emirname",
  "kararname",
  "andlasma",
]);
const MATCHED_TEXT_LIMIT = 8000;
const CONCEPT_BOOST = 8;
const SEMANTIC_TOP_K = 30;
/**
 * Weight of the vector channel in rank fusion (lexical 1). 17 Nov
 * eval-retrieval, 153 questions: fused statute @1 72 -> 80, @4 119 -> 120,
 * Clef reach (first 8 statutes) 132 -> 133; weight 2 dropped @1 to 46.
 * 18 Nov eval-answer: right article @1 65.3% -> 66.7%, "high" but wrong
 * 10 -> 7 (Clef 17.4 neurons per question, unchanged).
 */
const SEMANTIC_WEIGHT = 1.5;
/**
 * Query adapter blend (apps/worker/src/adapter.ts; trained on synthetic
 * questions only). eval-answer, 153 questions, against no adapter:
 * 21 Nov adapter=1: right article @1 71.7% vs 67.3%, high-but-wrong 7 vs 6;
 * 22 Nov adapter=0.7: 71.2% vs 67.3%, high-but-wrong 4 vs 6, "statute not
 * among Clef's candidates" 7 vs 13. Below the +8 criterion (+6 both nights);
 * Steve chose to adopt it on 22 Nov, to be switched off if the holdout got
 * worse. Holdout (57 answerable), same day: right article @1 73.7% vs 68.4%,
 * but high-but-wrong 4/16 vs 1/10, so it was off again. Second holdout
 * (holdout2, 36 answerable, written 22 Nov): 77.8% vs 61.1%, high-but-wrong
 * 0/14 vs 1/12. Over the three sets +15 right first articles, high-but-wrong
 * 8 vs 8; Steve chose to turn it on (22 Nov). adapter=0 switches it off.
 */
const ADAPTER_DEFAULT = 0.7;
/** Articles per document at most (the public API allows 3; the answer focus step more). */
const MAX_PASSAGES = 20;
/**
 * Articles of the chosen statute shown to Clef in the focus step (default).
 * Measured 2026-11-09 (eval-answer, 55 answerable + 7 unanswerable questions,
 * live Clef): right article first 40.0% -> 52.7% with focus=12 (16: same),
 * "high" right 20/35 -> 25/36, unanswerable "low" 6/7 unchanged, +0.7-0.9 s.
 */
export const FOCUS_DEFAULT = 12;
/** Statutes shown to Clef in the statute-choice step (lawpick). */
export const LAW_PICK_DEFAULT = 20;

/** display_title and card of statutes (built by crawler/kktc/cards.py). */
async function statuteCards(store: Store, ids: string[]): Promise<Map<string, { title?: string; card?: string }>> {
  const out = new Map<string, { title?: string; card?: string }>();
  if (!ids.length) return out;
  try {
    const rows = await store.all(`SELECT id, extra_json FROM documents WHERE id IN (${ids.map(() => "?").join(",")})`, ids);
    for (const row of rows) {
      try {
        const extra = JSON.parse(String(row.extra_json ?? "{}")) as { display_title?: string; card?: string };
        out.set(String(row.id), { title: extra.display_title, card: extra.card });
      } catch {
        // A bad row: the statute is shown by its passage.
      }
    }
  } catch (error) {
    console.warn("statute cards unavailable:", error instanceof Error ? error.message : error);
  }
  return out;
}
/**
 * focus2=1 only: below this first-step probability ("high"), the focus step
 * covers the two leading statutes. Measured 2026-11-09 against the single
 * statute focus: right article first 52.7% -> 50.9%, "high" right 28/35 ->
 * 27/36, so it stays off by default.
 */
const FOCUS_TWO_BELOW = 0.7;
/** ... if the second statute got at least this much of Clef's probability. */
const FOCUS_TWO_MIN_MASS = 0.05;

function capText(text: string, limit: number): { text: string; truncated: boolean } {
  if (text.length <= limit) return { text, truncated: false };
  const cut = text.lastIndexOf(" ", limit);
  return {
    text: `${text.slice(0, cut > limit * 0.6 ? cut : limit).trimEnd()}…`,
    truncated: true,
  };
}

function articleUrl(origin: string, id: string, baseRef: string): string {
  const ref = baseRef.replace(/^Madde\s+/, "");
  return `${origin}/v1/documents/${encodeURIComponent(id)}/articles/${encodeURIComponent(ref)}`;
}

function matchedPart(ref: string, baseRef: string): string | null {
  const suffix = ref.slice(baseRef.length).trim().replace(/^\(|\)$/g, "");
  return suffix || null;
}

export function mapSummary(row: StoreRow, origin: string): DocumentSummary {
  const id = String(row.id);
  const extra = parseJson(row.extra_json);
  const summary = {
    id,
    type: String(row.type),
    subtype: asString(row.subtype),
    title: String(row.title),
    number: asString(row.number),
    year: asNumber(row.year),
    date: asString(row.date),
    language: String(row.language ?? "tr"),
    source: String(row.source),
    source_url: String(row.source_url ?? ""),
    pdf_url: asString(row.pdf_url),
    court: asString(row.court),
    chamber: asString(row.chamber),
    parties: asString(row.parties),
    subject: asString(row.subject),
    summary: asString(row.summary),
    content_chars: Number(row.content_chars ?? 0),
    chunk_count: Number(row.chunk_count ?? 0),
    text_status: String(row.text_status ?? "metadata"),
    updated_at: asString(row.updated_at),
    extra,
    sources: parseJson(row.sources_json),
    url: `${origin}/v1/documents/${encodeURIComponent(id)}`,
  };
  return {
    ...summary,
    citation: buildCitation(summary),
    consolidated_through: consolidatedThrough(extra),
    text_method: summary.text_status === "metadata" ? null : textMethod(extra),
  };
}

/** Set once per isolate when D1's chunks_fts lacks the scope column. */
let ftsScopeMissing = false;

export async function searchDocuments(
  store: Store,
  params: SearchParams,
  origin: string,
): Promise<SearchResponse> {
  assertQueryLength(params.q);
  const requestedMode = params.mode ?? "auto";
  const initialMode: "all" | "any" | "phrase" = requestedMode === "auto" ? "all" : requestedMode;
  const initialMatch = buildMatch(params.q, initialMode, params.stem === true);
  if (!initialMatch) {
    throw new ApiError(400, "empty_query", "Arama sorgusu en az bir harf/rakam içermelidir.");
  }

  // Concept expansion is for natural-language questions, not for short
  // keyword searches: "nafaka" or "kıdem tazminatı" already retrieve the right
  // documents, while expanding them adds noise.
  const queryWords = params.q.trim().split(/\s+/).filter(Boolean).length;
  const naturalQuestion = /\b(nedir|nasil|hangi|ne kadar|en az|en fazla|oran|sart|sartlari|sonuc|sonuclari|kim|nerede)\b/.test(
    foldTr(params.q),
  );
  const conceptMatches = matchConcepts(params.q);
  const detected = conceptMatches.map((match) => match.concept);
  const concepts = queryWords >= 4 || naturalQuestion ? [...detected] : [];
  // Only the leading concept(s) contribute canonical statutes; otherwise a
  // generic trigger such as "ceza" injects the Criminal Code into tax queries.
  const topConceptScore = conceptMatches[0]?.score ?? 0;
  const primaryConcepts = conceptMatches
    .filter((match) => match.score >= topConceptScore * 0.85)
    .map((match) => match.concept);

  // LLM rewrite (answers only): its legal terms become one more concept
  // channel and its statute names canonical statutes, after the dictionary's.
  // It runs while the main lexical query does (rewrite_wait=1: before it, so
  // its statutes also get the ranking boost there).
  let semanticText = params.q;
  const rewriteTask =
    params.rewrite && store.rewriter && !params.doc_ids?.length ? runRewrite(store, params) : null;
  const applyRewrite = (result: { info: QueryRewriteInfo; concept: LegalConcept | null }) => {
    const { info, concept } = result;
    if (concept) {
      if (info.terms.length) {
        concepts.push(concept);
        semanticText = `${params.q} ${info.terms.join(" ")}`;
      }
      detected.push(concept);
      if (concept.primary?.length) primaryConcepts.push(concept);
    }
    params.rewrite_sink?.push(info);
  };
  if (rewriteTask && params.rewrite_wait) applyRewrite(await rewriteTask);
  const primaryIds = [...new Set(primaryConcepts.flatMap((concept) => concept.primary ?? []))];
  const searchParams: SearchParams = {
    ...params,
    prefer: params.prefer ?? (detected.length > 0 ? "mevzuat" : undefined),
    boost_ids: primaryIds,
  };

  const fetchRows = async (match: string, overrides: Partial<SearchParams> = {}) => {
    const merged = { ...searchParams, ...overrides };
    if (!ftsScopeMissing) {
      const search = buildSearchSql(match, merged);
      try {
        return await store.all(search.sql, search.binds);
      } catch (error) {
        // D1 not yet re-imported with the FTS "scope" column: use the old
        // single query until the next full import (and remember that).
        if (!/no such column|scope/i.test(String(error instanceof Error ? error.message : error))) throw error;
        ftsScopeMissing = true;
        console.warn("chunks_fts has no scope column yet; using the full-scan search");
      }
    }
    const search = buildSearchSqlFull(match, merged);
    return store.all(search.sql, search.binds);
  };

  const run = async (match: string) => fetchRows(match);

  let rows = await run(initialMatch);
  let effectiveMatch = initialMatch;
  let effectiveMode: "all" | "any" | "phrase" = initialMode;
  let relaxed = false;
  if (requestedMode === "auto" && rows.length === 0) {
    const relaxedMatch = buildMatch(params.q, "any", params.stem === true);
    if (relaxedMatch && relaxedMatch !== initialMatch) {
      const retry = await run(relaxedMatch);
      if (retry.length > 0) {
        rows = retry;
        effectiveMatch = relaxedMatch;
        effectiveMode = "any";
        relaxed = true;
      }
    }
  }

  if (rewriteTask && !params.rewrite_wait) applyRewrite(await rewriteTask);

  // The question and its legal terms are final here, so the vector index, the
  // concept channel and the canonical statutes are asked at the same time; the
  // results are still merged in the fixed order below.
  const fuseK = Math.min(50, Math.max(1, params.semantic_top_k ?? SEMANTIC_TOP_K));
  const probeK = Math.max(fuseK, Math.min(50, params.semantic_probe_k ?? 0));
  const legislationScope = !params.type || LEGISLATION_TYPES.has(params.type);
  const useSemantic =
    !!store.semantic &&
    params.semantic !== false &&
    legislationScope &&
    params.prefer !== "ictihat" &&
    !params.court &&
    !params.doc_ids?.length &&
    wantsSemantic(params.q, requestedMode);
  // Never rejects: the index is optional (e.g. not filled yet) and lexical
  // search still works without it.
  const semanticTask: Promise<SemanticHit[]> =
    useSemantic && store.semantic
      ? store.semantic
          .query(semanticText, { topK: probeK, type: params.type, adapt: params.adapter ?? ADAPTER_DEFAULT })
          .catch((error) => {
            console.warn("semantic search unavailable:", error instanceof Error ? error.message : error);
            return [] as SemanticHit[];
          })
      : Promise.resolve([]);

  // Concept channel: "en az oran" -> "2/3'ünden fazla olamaz", "mal rejimi"...
  const conceptTask = Promise.all(concepts.map((concept) => fetchRows(conceptMatch(concept))));

  const injectPrimary =
    detected.length > 0 &&
    params.prefer !== "ictihat" &&
    (!params.type || params.type === "yasa");
  const questionMatch = stemMatch(params.q);
  const primaryTask = Promise.all(
    (injectPrimary ? primaryConcepts : []).map(async (concept) => {
      const picked: StoreRow[] = [];
      if (!concept.primary?.length) return picked;
      // Pick each canonical law's best *article* for this question, ranked on
      // the question's own word stems ("oranı" also finds "oranları") together
      // with the concept vocabulary ("2/3", "katkı payı"). Titles are excluded: the
      // concept words are in the law's title, which used to win and became
      // the quoted "answer".
      const found = new Set<string>();
      const take = (rows: StoreRow[]) => {
        for (const row of rows) {
          const id = String(row.id);
          if (found.has(id)) continue;
          found.add(id);
          picked.push(row);
        }
      };
      const within = { doc_ids: concept.primary, boost_ids: [], exclude_title: true };
      const vocabulary = conceptMatch(concept);
      take(await fetchRows(questionMatch ? `(${questionMatch}) OR ${vocabulary}` : vocabulary, within));
      const missing = concept.primary.filter((id) => !found.has(id));
      // Title fallback is safe only without source/year/court filters; the
      // primary query above already applied those filters.
      if (missing.length && !params.source && !params.year && !params.court) {
        const lookup = primaryDocsSql(missing);
        picked.push(...(await store.all(lookup.sql, lookup.binds)));
      }
      return picked;
    }),
  );
  const [conceptBatches, primaryBatches] = await Promise.all([conceptTask, primaryTask]);
  const conceptRows = conceptBatches.flat();
  const primaryRows = primaryBatches.flat();

  const primaryOrder = new Map<string, number>();
  let primaryRank = 0;
  for (const concept of primaryConcepts) {
    for (const id of concept.primary ?? []) {
      if (!primaryOrder.has(id)) primaryOrder.set(id, primaryRank++);
    }
  }
  primaryRows.sort(
    (a, b) =>
      (primaryOrder.get(String(a.id)) ?? 999) - (primaryOrder.get(String(b.id)) ?? 999),
  );

  // Every matching article per document, best first, for other_passages.
  const passagesPerDoc = Math.min(MAX_PASSAGES, Math.max(1, params.passages ?? 1));
  const refsByDoc = new Map<string, string[]>();
  const noteRef = (docId: string, ref: unknown) => {
    if (passagesPerDoc < 2) return;
    const base = baseArticleRef(asString(ref));
    if (!base) return;
    const list = refsByDoc.get(docId) ?? [];
    if (!list.includes(base)) list.push(base);
    refsByDoc.set(docId, list);
  };
  let semanticHits: SemanticHit[] = [];

  const byId = new Map<string, { row: StoreRow; score: number }>();
  for (const row of rows) {
    const id = String(row.id);
    byId.set(id, { row, score: -Number(row.rank ?? 0) });
  }
  for (const row of conceptRows) {
    const id = String(row.id);
    const score = -Number(row.rank ?? 0) + CONCEPT_BOOST;
    const existing = byId.get(id);
    if (!existing || score > existing.score) byId.set(id, { row, score });
  }
  for (const row of primaryRows) {
    const id = String(row.id);
    // Canonical statutes are an editorial decision, not a BM25 accident.
    byId.set(id, { row, score: 120 });
  }
  const byScore = (a: { row: StoreRow; score: number }, b: { row: StoreRow; score: number }) => {
    const difference = b.score - a.score;
    if (difference !== 0) return difference;
    return (
      (primaryOrder.get(String(a.row.id)) ?? 999) -
      (primaryOrder.get(String(b.row.id)) ?? 999)
    );
  };
  // category: the user's subject (OPUS-GOREVLER-4 item 20). Empty before a
  // build with categories, and then ignored.
  const categoryIds = params.category ? await categoryDocuments(store, params.category) : null;
  const categoryActive = !!categoryIds?.size;
  const hardCategory = categoryActive && params.category_mode === "hard";
  if (hardCategory) {
    for (const id of [...byId.keys()]) if (!categoryIds!.has(id)) byId.delete(id);
  }
  // doc_ids restricts the result to those statutes (concept rows may add others).
  if (params.doc_ids?.length) {
    const allowed = new Set(params.doc_ids);
    for (const id of [...byId.keys()]) if (!allowed.has(id)) byId.delete(id);
  }
  let deduped = [...byId.values()].sort(byScore);

  // Hybrid ranking: fuse the lexical order with the vector index (articles of
  // legislation only). Canonical statutes keep their editorial top place.
  const semanticInfo = { available: !!store.semantic, used: false, hits: 0, documents: 0 };
  if (useSemantic) {
    // questions=1: the synthetic-question vectors, queried alongside.
    const questionQuery =
      store.questions && params.questions
        ? store.questions.query(semanticText, { topK: fuseK, type: params.type }).catch((error) => {
            console.warn("question vectors unavailable:", error instanceof Error ? error.message : error);
            return [] as SemanticHit[];
          })
        : Promise.resolve([] as SemanticHit[]);
    // Fused: the first fuseK hits. semantic_probe_k (retrieval measurement)
    // fetches more for semantic_sink without changing the fused order.
    const probeHits = await semanticTask;
    let hits = probeHits.slice(0, fuseK);
    // terms=1: articles named by the term dictionary lead the vector hits
    // (they then also lead the focus step's candidates).
    if (params.terms) {
      const found = (await findTerms(store, params.q).catch(() => [] as TermHit[])).slice(0, TERM_HITS);
      params.term_sink?.push(...found);
      const located = await locateArticles(store, found.map((t) => ({ docId: t.doc_id, ref: t.ref })));
      const termHits: SemanticHit[] = found
        .map((t) => ({ doc_id: t.doc_id, ref: t.ref, ord: located.get(`${t.doc_id}\u0000${t.ref}`) ?? -1, type: null, score: 1 }))
        .filter((h) => h.ord >= 0);
      hits = [...termHits, ...hits.filter((h) => !termHits.some((t) => t.doc_id === h.doc_id && t.ref === baseArticleRef(h.ref)))];
    }
    if (categoryActive) {
      // hard: only the category's articles; soft: they move up (rank halved),
      // so a wrong category cannot push the right article far down.
      if (hardCategory) hits = hits.filter((h) => categoryIds!.has(h.doc_id));
      else
        hits = hits
          .map((h, i) => ({ h, key: categoryIds!.has(h.doc_id) ? i / 2 : i }))
          .sort((a, b) => a.key - b.key)
          .map(({ h }) => h);
    }
    let questionHits = await questionQuery;
    if (hardCategory) questionHits = questionHits.filter((h) => categoryIds!.has(h.doc_id));
    params.questions_sink?.push(...questionHits);
    const articleKey = (h: SemanticHit) => `${h.doc_id}\u0000${baseArticleRef(h.ref) ?? h.ref}`;
    const seenArticles = new Set(hits.map(articleKey));
    // Article hits for the focus step: the article vectors first, then question-only finds.
    semanticHits = [...hits, ...questionHits.filter((h) => !seenArticles.has(articleKey(h)))];
    params.semantic_sink?.push(...(probeK > fuseK ? probeHits : hits));
    const bestHit = new Map<string, SemanticHit>();
    for (const hit of hits) if (!bestHit.has(hit.doc_id)) bestHit.set(hit.doc_id, hit);
    const bestQuestion = new Map<string, SemanticHit>();
    for (const hit of questionHits) if (!bestQuestion.has(hit.doc_id)) bestQuestion.set(hit.doc_id, hit);
    for (const [docId, hit] of bestQuestion) if (!bestHit.has(docId)) bestHit.set(docId, hit);
    if (bestHit.size) {
      // Rows for documents the lexical channel missed, or only matched by title.
      const needed = [...bestHit.values()].filter((hit) => {
        const existing = byId.get(hit.doc_id);
        return !existing || String(existing.row.matched_kind) === "title";
      });
      for (let i = 0; i < needed.length; i += CHUNK_PAIRS_PER_QUERY) {
        const query = chunkRowsSql(
          needed.slice(i, i + CHUNK_PAIRS_PER_QUERY).map((hit) => ({ docId: hit.doc_id, ord: hit.ord })),
        );
        for (const row of await store.all(query.sql, query.binds)) {
          if (params.year && Number(row.year) !== params.year) continue;
          if (params.source && String(row.source) !== params.source) continue;
          if (params.type && String(row.type) !== params.type) continue;
          const id = String(row.id);
          const existing = byId.get(id);
          byId.set(id, { row, score: existing?.score ?? 0 });
        }
      }
      const lexicalOrder = deduped.map(({ row }) => String(row.id));
      const semanticOrder = [...new Set(hits.map((h) => h.doc_id))].filter((id) => byId.has(id));
      const questionOrder = [...bestQuestion.keys()].filter((id) => byId.has(id));
      const fused = reciprocalRankFusion(
        [lexicalOrder, semanticOrder, questionOrder],
        60,
        [1, params.semantic_weight ?? SEMANTIC_WEIGHT, params.questions_weight ?? 1],
      );
      const primaryIdSet = new Set(primaryRows.map((row) => String(row.id)));
      deduped = [...byId.values()]
        .map(({ row }) => {
          const id = String(row.id);
          // RRF on a 0-100-ish scale; canonical statutes stay at 120.
          return { row, score: primaryIdSet.has(id) ? 120 : Number(((fused.get(id) ?? 0) * 3000).toFixed(3)) };
        })
        .sort(byScore);
      semanticInfo.used = true;
      semanticInfo.hits = hits.length;
      semanticInfo.documents = semanticOrder.length;
    }
  }
  if (categoryActive && !hardCategory) {
    // soft: the category's statutes lead the lexical/fused order too (canonical
    // statutes keep their editorial 120).
    deduped = deduped
      .map((item) =>
        item.score < 120 && categoryIds!.has(String(item.row.id)) ? { row: item.row, score: Number((item.score * 1.5 + 10).toFixed(3)) } : item,
      )
      .sort(byScore);
  }
  const conceptDocuments = new Set(conceptRows.map((row) => String(row.id))).size;
  const primaryDocuments = new Set(primaryRows.map((row) => String(row.id))).size;

  let candidate = deduped.length;
  if (params.exact_count) {
    const count = buildCountSql(effectiveMatch, searchParams);
    const countRow = await store.first(count.sql, count.binds);
    candidate = Number(countRow?.n ?? 0);
  }

  const minScore = Math.max(0, Number(params.min_score ?? 0));
  const filtered = minScore > 0 ? deduped.filter((item) => item.score >= minScore) : deduped;
  const page = filtered.slice(params.offset, params.offset + params.limit);

  // Alternatives: the vector index's articles first (it ranks by meaning),
  // then the lexical, concept and canonical-statute matches.
  if (passagesPerDoc > 1) {
    // The vector index's articles first, then the statute's own best
    // articles for the question's words (found even when the global search
    // only reached the statute through another article), then the rest.
    const inDoc = await inDocArticles(store, params.q, page.map(({ row }) => row), ftsScopeMissing);
    const semanticRefs = new Map<string, string[]>();
    for (const hit of params.semantic_hits ?? semanticHits) {
      const base = baseArticleRef(asString(hit.ref));
      if (!base) continue;
      const list = semanticRefs.get(hit.doc_id) ?? [];
      if (!list.includes(base)) list.push(base);
      semanticRefs.set(hit.doc_id, list);
    }
    for (const docId of new Set([...semanticRefs.keys(), ...inDoc.keys()])) {
      const a = semanticRefs.get(docId) ?? [];
      const b = inDoc.get(docId) ?? [];
      for (let i = 0; i < Math.max(a.length, b.length); i++) {
        if (i < a.length) noteRef(docId, a[i]);
        if (i < b.length) noteRef(docId, b[i]);
      }
    }
    for (const row of [...rows, ...conceptRows, ...primaryRows]) noteRef(String(row.id), row.matched_ref);
  }
  const alternatesByDoc = new Map<string, string[]>();
  const pairs = new Map<string, { docId: string; ref: string }>();
  for (const { row } of page) {
    if (!LEGISLATION_TYPES.has(String(row.type))) continue;
    const docId = String(row.id);
    const base = baseArticleRef(asString(row.matched_ref));
    if (base) pairs.set(`${docId}\u0000${base}`, { docId, ref: base });
    if (passagesPerDoc > 1) {
      const alternates = (refsByDoc.get(docId) ?? []).filter((ref) => ref !== base).slice(0, passagesPerDoc - 1);
      alternatesByDoc.set(docId, alternates);
      for (const ref of alternates) pairs.set(`${docId}\u0000${ref}`, { docId, ref });
    }
  }
  const pairList = [...pairs.values()];
  const batches: { docId: string; ref: string }[][] = [];
  for (let i = 0; i < pairList.length; i += ARTICLE_PAIRS_PER_QUERY) {
    batches.push(pairList.slice(i, i + ARTICLE_PAIRS_PER_QUERY));
  }
  const chunkRows = (
    await Promise.all(
      batches.map((batch) => {
        const query = chunksForArticlesSql(batch);
        return store.all(query.sql, query.binds);
      }),
    )
  ).flat();
  const chunksByDoc = new Map<string, StoreRow[]>();
  for (const chunk of chunkRows) {
    const docId = String(chunk.doc_id);
    const list = chunksByDoc.get(docId) ?? [];
    list.push(chunk);
    chunksByDoc.set(docId, list);
  }

  const results: SearchResult[] = page.map(({ row, score }) => {
    const summary = mapSummary(row, origin);
    const rawRef = asString(row.matched_ref);
    const base = baseArticleRef(rawRef);
    const isArticle = !!base && LEGISLATION_TYPES.has(summary.type);
    let matchedRef = rawRef;
    let matchedPartValue: string | null = null;
    let matchedText: string | null = null;
    let matchedTextTruncated = false;
    let matchedUrl: string | null = null;
    let snippet = makeSnippet(String(row.chunk_text ?? ""), params.q);

    if (isArticle && base) {
      matchedRef = base;
      matchedPartValue = rawRef ? matchedPart(rawRef, base) : null;
      const parts = (chunksByDoc.get(summary.id) ?? []).filter(
        (chunk) => baseArticleRef(asString(chunk.ref)) === base,
      );
      if (parts.length) {
        const full = parts
          .map((chunk) => String(chunk.text))
          .join("\n\n")
          .trim();
        const capped = capText(full, MATCHED_TEXT_LIMIT);
        matchedText = capped.text;
        matchedTextTruncated = capped.truncated;
        // Show the clause from the whole article, not only the matched part.
        snippet = makeSnippet(full, params.q);
      }
      matchedUrl = articleUrl(origin, summary.id, base);
    }

    let otherPassages: SearchResult["other_passages"];
    if (passagesPerDoc > 1) {
      otherPassages = [];
      for (const ref of alternatesByDoc.get(summary.id) ?? []) {
        const full = (chunksByDoc.get(summary.id) ?? [])
          .filter((chunk) => baseArticleRef(asString(chunk.ref)) === ref)
          .map((chunk) => String(chunk.text))
          .join("\n\n")
          .trim();
        if (!full) continue;
        otherPassages.push({
          ref,
          text: capText(full, MATCHED_TEXT_LIMIT).text,
          snippet: makeSnippet(full, params.q),
          url: articleUrl(origin, summary.id, ref),
        });
      }
    }

    return {
      id: summary.id,
      type: summary.type,
      subtype: summary.subtype,
      title: summary.title,
      number: summary.number,
      year: summary.year,
      date: summary.date,
      source: summary.source,
      court: summary.court,
      citation: summary.citation,
      consolidated_through: summary.consolidated_through,
      text_status: summary.text_status,
      text_method: summary.text_method,
      content_chars: summary.content_chars,
      chunk_count: summary.chunk_count,
      matched_ref: matchedRef,
      matched_part: matchedPartValue,
      matched_kind: String(row.matched_kind ?? ""),
      matched_text: matchedText,
      matched_text_truncated: matchedTextTruncated,
      matched_url: matchedUrl,
      snippet,
      highlights: makeHighlights(snippet, params.q),
      score: Number(score.toFixed(6)),
      url: summary.url,
      source_url: summary.source_url,
      ...(otherPassages ? { other_passages: otherPassages } : {}),
    };
  });

  const groups: SearchResponse["groups"] = { mevzuat: [], ictihat: [] };
  for (const { row, score } of filtered) {
    const type = String(row.type);
    const key = type === "karar" ? "ictihat" : LEGISLATION_TYPES.has(type) ? "mevzuat" : null;
    if (!key || groups[key].length >= 3) continue;
    const summary = mapSummary(row, origin);
    groups[key].push({
      id: summary.id,
      type: summary.type,
      title: summary.title,
      citation: summary.citation,
      matched_ref: asString(row.matched_ref),
      text_status: summary.text_status,
      text_method: summary.text_method,
      score: Number(score.toFixed(6)),
    });
  }

  const nextOffset = params.offset + results.length;
  const hasMore = filtered.length > nextOffset;
  const nextParams: Record<string, string> = { q: params.q };
  if (relaxed) nextParams.mode = "any";
  else if (params.mode && params.mode !== "auto") nextParams.mode = params.mode;
  if (params.type) nextParams.type = params.type;
  if (params.year) nextParams.year = String(params.year);
  if (params.source) nextParams.source = params.source;
  if (params.court) nextParams.court = params.court;
  if (params.prefer) nextParams.prefer = params.prefer;
  if (params.exact_count) nextParams.exact_count = "1";
  if (minScore > 0) nextParams.min_score = String(minScore);
  nextParams.limit = String(params.limit);
  nextParams.offset = String(nextOffset);
  const next = hasMore ? `${origin}/v1/search?${new URLSearchParams(nextParams).toString()}` : null;

  return {
    query: params.q,
    mode: params.mode ?? "auto",
    effective_mode: effectiveMode,
    relaxed,
    concepts: detected.map((concept) => ({ id: concept.id, label: concept.label })),
    concept_expanded: concepts.length > 0,
    semantic: semanticInfo,
    ranking: semanticInfo.used ? "hybrid" : "lexical",
    concept_documents: conceptDocuments,
    primary_documents: primaryDocuments,
    filters: {
      type: params.type ?? null,
      year: params.year ?? null,
      source: params.source ?? null,
      court: params.court ?? null,
      prefer: searchParams.prefer ?? null,
      min_score: minScore,
    },
    count: results.length,
    candidate_documents: candidate,
    exact_count: Boolean(params.exact_count),
    relevant_documents: filtered.length,
    total_documents: candidate,
    min_score: minScore,
    has_more: next !== null,
    next,
    groups,
    results,
    _meta: apiMeta(origin),
  };
}

/**
 * Extractive answer: retrieval-only. It returns the best passages verbatim
 * with citations; it never generates or paraphrases legal text.
 */
/**
 * Defaults measured on 14 Nov 2026 (153 questions): a 900-character window
 * with Clef choosing the paragraph put the answer in the quote for 86 of 97
 * right articles (was 54); children=1 raised regulation answers from 11 to
 * 17 of 30. Callers may still turn each off (quote_chars=200..., quote_pick=0,
 * children=0).
 */
export const ANSWER_DEFAULTS = { quote_chars: 900, quote_pick: true, children: true, title_mentions: true } as const;

export async function answerQuestion(
  store: Store,
  requested: SearchParams,
  origin: string,
): Promise<AnswerResponse> {
  const params: SearchParams = {
    ...requested,
    quote_chars: requested.quote_chars ?? ANSWER_DEFAULTS.quote_chars,
    quote_pick: requested.quote_pick ?? ANSWER_DEFAULTS.quote_pick,
    children: requested.children ?? ANSWER_DEFAULTS.children,
    title_mentions: requested.title_mentions ?? ANSWER_DEFAULTS.title_mentions,
  };
  const limit = Math.min(5, Math.max(1, params.limit));
  const reranker = params.rerank !== false && wantsRerank(params.q, params.mode) ? store.rerank : undefined;
  // With reranking, Clef sees RERANK_CANDIDATES passages: either the best
  // article of that many documents, or several articles of fewer documents
  // (the right law with the wrong article was the main miss on 2026-11-04).
  // One statute named by the caller (document_id): its articles only, as many
  // as the focus step would show; no statute choice and no second step.
  const singleDoc = params.doc_ids?.length === 1;
  // lawpick: choose the statute first from statute cards (OPUS-GOREVLER-3).
  const lawPick = !!reranker && !singleDoc && params.lawpick === true;
  const lawPickCount = Math.min(30, Math.max(5, params.lawpick_n ?? LAW_PICK_DEFAULT));
  const passages = lawPick
    ? 1
    : singleDoc
    ? Math.min(RERANK_CANDIDATES, params.focus ?? FOCUS_DEFAULT)
    : reranker
      ? Math.min(3, Math.max(1, params.passages ?? ANSWER_PASSAGES))
      : 1;
  // Passages Clef sees in the first step (candidates=, 5-20; default 16 at
  // 2 per statute, i.e. 8 statutes). 14 Nov retrieval measurement: the right
  // statute is in the top 10 documents for 145/153 questions but in the
  // top 4 (10 passages at 3 per statute) for 118.
  const stageOne = Math.min(20, Math.max(5, params.candidates ?? ANSWER_CANDIDATES));
  // children: the regulation offered beside the chosen law (for see_also).
  let offeredRegulation: string | null = null;
  const semanticSink: { doc_id: string; ref: string | null }[] = [];
  const rewriteSink: QueryRewriteInfo[] = [];
  const termSink: NonNullable<SearchParams["term_sink"]> = [];
  // debug=1: milliseconds per stage. The stages run one after another; the
  // rewrite is part of "search" (it runs beside the first queries).
  const timings: Record<string, number> = {};
  let lapStart = Date.now();
  const lap = (stage: string) => {
    const now = Date.now();
    timings[stage] = (timings[stage] ?? 0) + now - lapStart;
    lapStart = now;
  };
  const statuteFirst = params.statute_first !== false && !asksRegulation(params.q);
  // Needs only the question, so it runs beside the search.
  const dedupe = params.dedupe !== false;
  const supersededTask: Promise<Set<string>> = dedupe
    ? supersededStatutes(store, params.q).catch(() => new Set<string>())
    : Promise.resolve(new Set<string>());
  const search = await searchDocuments(
    store,
    {
      ...params,
      semantic_sink: semanticSink,
      rewrite: !!reranker && params.rewrite !== false,
      rewrite_sink: rewriteSink,
      term_sink: termSink,
      statute_first: statuteFirst,
      skip_amendments: params.dedupe !== false && !/degisiklik/.test(foldTr(params.q)),
      prefer: params.prefer ?? "mevzuat",
      limit: singleDoc ? 1 : lawPick ? lawPickCount + 10 : reranker ? Math.max(limit, Math.ceil(stageOne / passages)) : limit,
      passages,
      ...(singleDoc ? { exclude_title: true } : {}),
    },
    origin,
  );

  lap("search");

  // Only quote provisions: a law's title or a document without text is not
  // an answer to anything.
  const rounds: Passage[][] = [[]];
  // Never quote an amendment instrument (its text only says what changes in
  // another statute) or a first-published copy we also hold consolidated.
  const superseded = await supersededTask;
  const wantsAmendment = /degisiklik/.test(foldTr(params.q));
  // lawpick chooses statutes by their cards, so a statute stays on the list
  // even when its best match is only its title or its definitions article
  // (with one passage per statute that dropped it entirely: 13 of 64 expected
  // statutes on 12 Nov). Such entries have no ref and are never quoted.
  const statuteOnly: Passage[] = [];
  for (const result of search.results) {
    if (result.text_status === "metadata") continue;
    if (dedupe && (superseded.has(result.id) || (!wantsAmendment && isAmendment(result.title)))) continue;
    const quotable =
      !!result.snippet && result.matched_kind !== "title" && !skipBoilerplate(result.matched_ref, result.matched_text || result.snippet, params);
    if (lawPick && !quotable && LEGISLATION_TYPES.has(result.type)) {
      statuteOnly.push({ result, ref: null, text: result.snippet || result.title, snippet: result.snippet || "", url: result.url });
    }
    if (quotable) {
      rounds[0].push({
        result,
        ref: result.matched_ref,
        text: result.matched_text || result.snippet,
        snippet: result.snippet,
        url: result.matched_url ?? result.url,
      });
    }
    (result.other_passages ?? []).forEach((other, i) => {
      if (skipBoilerplate(other.ref, other.text, params)) return;
      (rounds[i + 1] ??= []).push({ result, ref: other.ref, text: other.text, snippet: other.snippet, url: other.url });
    });
  }
  // Best article of every document first, then each document's second, ...
  // With statute_first, regulations only fill slots the laws left free.
  let candidates: Passage[] = statuteFirst ? lawsBeforeRegulations(rounds.flat()) : rounds.flat();
  let probabilities: number[] | null = null;
  let rerank: AnswerResponse["rerank"];
  let lawTwo = false;
  // 29 Dec 2026: right article first 22 -> 33 of 48 (development set), 27 -> 31 of 36 (older questions, with Helium).
  const lawTocOn = params.law_toc ?? rewriteSink[0]?.from_catalog === true;
  // children=1: a regulation of the chosen law that joined the focus step.
  if (lawPick && reranker && candidates.length + statuteOnly.length > 1) {
    // One entry per statute in search order, regulations last (at most 8 unless asked for).
    const asks = asksRegulation(params.q);
    let regulations = 0;
    const rank = new Map(search.results.map((r, i) => [r.id, i]));
    const merged = [...candidates, ...statuteOnly]
      .filter((c, i, all) => all.findIndex((o) => o.result.id === c.result.id) === i)
      .sort((a, b) => (rank.get(a.result.id) ?? 0) - (rank.get(b.result.id) ?? 0));
    candidates = (statuteFirst ? lawsBeforeRegulations(merged) : merged)
      .filter((c) => LEGISLATION_TYPES.has(c.result.type))
      .filter((c) => asks || !statuteFirst || c.result.type !== "tuzuk" || ++regulations <= 8)
      .slice(0, lawPickCount);
    const cards = await statuteCards(store, candidates.map((c) => c.result.id));
    try {
      const result = await reranker.rerank(
        params.q,
        candidates.map((c) => {
          const card = cards.get(c.result.id);
          return {
            label: card?.title || c.result.citation || c.result.title,
            // Statutes without a usable card are shown by their best passage.
            text: card?.card && card.card.length >= 80 ? card.card : clefPassage(c.text, params.q),
          };
        }),
        LAW_PICK_OPTIONS,
      );
      const order = candidates
        .map((c, i) => ({ c, i, p: result.probabilities[i] ?? 0 }))
        .sort((a, b) => b.p - a.p || a.i - b.i);
      candidates = order.map((o) => o.c);
      probabilities = order.map((o) => o.p);
      // Two statutes nearly tied: look for the article in both.
      lawTwo = (probabilities[1] ?? 0) >= 0.5 * (probabilities[0] ?? 0) && (probabilities[1] ?? 0) >= FOCUS_TWO_MIN_MASS;
      rerank = {
        model: result.model,
        applied: true,
        ...(result.second ? { second: result.second, disagree: result.disagree === true } : {}),
        ...(result.fallback_from ? { fallback_from: result.fallback_from } : {}),
        law_pick: true,
        candidates: order.length,
        passages_per_document: 1,
        top_probability: round3(order[0]?.p ?? 0),
        none_probability: round3(result.none),
        ...(params.debug
          ? { debug_laws: order.map((o) => ({ document_id: o.c.result.id, probability: round3(o.p) })) }
          : {}),
      };
    } catch (error) {
      console.warn("law pick failed:", error instanceof Error ? error.message : error);
      rerank = {
        model: reranker.model ?? RERANK_MODEL,
        applied: false,
        error: error instanceof RerankLimitError ? "daily_limit" : "unavailable",
      };
    }
  } else if (reranker && (candidates.length > 1 || lawTocOn)) {
    // law_toc: the rewrite usually names the right statute, but the search
    // finds the wrong article in it (21 of 26 misses with Helium, 22 Dec 2026).
    // Choose articles from the statute's own list and let them compete.
    const lawToc = lawTocOn ? await namedStatuteArticles(store, reranker, params, origin, rewriteSink[0], search.results, semanticSink, candidates) : null;
    lap("law_toc");
    const added = lawToc?.passages ?? [];
    const isAdded = (c: Passage) => added.some((a) => a.result.id === c.result.id && a.ref === c.ref);
    candidates = [...added, ...candidates.filter((c) => !isAdded(c)).slice(0, stageOne)];
    try {
      const texts = await clefTexts(candidates, params, store);
      const result = await reranker.rerank(
        params.q,
        candidates.map((c, i) => ({
          label: `${c.result.citation ?? c.result.title}${c.ref ? `, ${c.ref}` : ""}`,
          text: texts[i],
        })),
      );
      const order = candidates
        .map((c, i) => ({ c, i, p: result.probabilities[i] ?? 0 }))
        .sort((a, b) => b.p - a.p || a.i - b.i);
      candidates = order.map((o) => o.c);
      probabilities = order.map((o) => o.p);
      rerank = {
        model: result.model,
        applied: true,
        ...(result.second ? { second: result.second, disagree: result.disagree === true } : {}),
        ...(result.fallback_from ? { fallback_from: result.fallback_from } : {}),
        candidates: order.length,
        passages_per_document: passages,
        ...(lawToc && params.debug ? { law_toc: lawToc.info } : {}),
        top_probability: round3(order[0]?.p ?? 0),
        none_probability: round3(result.none),
        ...(params.debug
          ? {
              debug_candidates: order.map((o) => ({
                document_id: o.c.result.id,
                ref: o.c.ref,
                probability: round3(o.p),
                shown: texts[o.i],
              })),
            }
          : {}),
      };
    } catch (error) {
      // Quota, timeout or an unexpected answer: keep today's ranking.
      console.warn("rerank failed:", error instanceof Error ? error.message : error);
      rerank = {
        model: reranker.model ?? RERANK_MODEL,
        applied: false,
        error: error instanceof RerankLimitError ? "daily_limit" : "unavailable",
        ...(params.debug ? { error_detail: (error instanceof Error ? error.message : String(error)).slice(0, 300) } : {}),
      };
      candidates = rounds[0];
    }
  }

  lap("rank");

  // Focus: Clef found the statute but often not the article (the right law
  // with the wrong article was the largest miss on 2026-11-09). Ask again
  // among up to `focus` articles of the chosen statute; when Clef was not
  // sure of it (below "high"), of the two leading statutes together.
  const focusCount = singleDoc ? 0 : (params.focus ?? FOCUS_DEFAULT);
  if (focusCount > 1 && reranker && rerank?.applied && probabilities && candidates.length) {
    const probs = probabilities;
    const none = rerank.none_probability ?? 0;
    const massOf = (id: string) => candidates.reduce((sum, c, i) => sum + (c.result.id === id ? probs[i] ?? 0 : 0), 0);
    const laws: SearchResult[] = [];
    for (const c of candidates) {
      if (!LEGISLATION_TYPES.has(c.result.type) || (!c.ref && !lawPick) || laws.some((law) => law.id === c.result.id)) continue;
      laws.push(c.result);
      if (laws.length === 2) break;
    }
    const first = candidates[0].result;
    if (laws[0]?.id === first.id && (none < (probs[0] ?? 0) || params.focus_any !== false)) {
      const second = laws[1];
      const both =
        !!second &&
        (lawTwo || (params.focus_two === true && (probs[0] ?? 0) < FOCUS_TWO_BELOW && massOf(second.id) >= FOCUS_TWO_MIN_MASS));
      let targets = both
        ? [
            { law: first, count: Math.ceil(focusCount * 0.6) },
            { law: second, count: focusCount - Math.ceil(focusCount * 0.6) },
          ]
        : [{ law: first, count: focusCount }];
      // children=1: the law's regulations compete with the law itself.
      if (params.children && !both && first.type === "yasa") {
        const child = await chooseRegulation(store, reranker, params, origin, first, rerank);
        if (child) {
          offeredRegulation = child.regulation.id;
          const lead = Math.ceil(focusCount * 0.6);
          targets = child.leads
            ? [
                { law: child.regulation, count: lead },
                { law: first, count: focusCount - lead },
              ]
            : [
                { law: first, count: lead },
                { law: child.regulation, count: focusCount - lead },
              ];
        }
      }
      lap("children");
      const focus = await focusStatutes(store, reranker, params, origin, targets, candidates, semanticSink);
      lap("focus");
      rerank.focus = focus.info;
      if (focus.passages) {
        const focused = new Set(targets.map((t) => t.law.id));
        const rest = candidates
          .map((c, i) => ({ c, p: probs[i] ?? 0 }))
          .filter(({ c }) => !focused.has(c.result.id));
        // Reported probability: the article's within the focused statutes,
        // capped by how sure the first step was about those statutes.
        const mass = targets.reduce((sum, t) => sum + massOf(t.law.id), 0);
        candidates = [...focus.passages.map((f) => f.passage), ...rest.map((r) => r.c)];
        probabilities = [...focus.passages.map((f) => Math.min(f.p, mass)), ...rest.map((r) => r.p)];
        rerank.top_probability = round3(probabilities[0] ?? 0);
        if (params.debug) {
          rerank.debug_candidates = [
            ...focus.passages.map((f) => ({ document_id: f.passage.result.id, ref: f.passage.ref, probability: round3(f.p), shown: f.shown })),
            ...(rerank.debug_candidates ?? []),
          ];
        }
      }
    }
  }

  // Statutes listed only for the statute choice are never quoted.
  if (lawPick && candidates.some((c) => !c.ref)) {
    const keep = candidates.map((c, i) => ({ c, p: probabilities?.[i] })).filter(({ c }) => !!c.ref);
    candidates = keep.map((k) => k.c);
    if (probabilities) {
      probabilities = keep.map((k) => k.p ?? 0);
      if (rerank) rerank.top_probability = round3(probabilities[0] ?? 0);
    }
  }
  const quotes: AnswerQuote[] = [];
  const parents = new Map<string, { id: string; title: string } | null>();
  for (const passage of candidates.slice(0, limit)) {
    if (passage.result.type === "tuzuk" && !parents.has(passage.result.id)) {
      parents.set(passage.result.id, await parentLaw(store, passage.result.id).catch(() => null));
    }
  }
  const later = await laterAmendments(store, candidates.slice(0, limit).map((c) => c.result.id));
  const names = await displayNames(store).catch(() => new Map<string, string>());
  for (const [index, passage] of candidates.entries()) {
    if (quotes.length >= limit) break;
    const result = passage.result;
    // quote_chars / quote_pick (OPUS-GOREVLER-4 item 12): the 320-character
    // window missed the answer in 42 of 94 right articles on 13 Nov.
    const shown = await quoteWindow(passage, params, quotes.length === 0 ? reranker : undefined, rerank);
    quotes.push({
      document_id: result.id,
      title: result.title,
      ref: passage.ref,
      citation: result.citation,
      text: shown,
      url: passage.url,
      source_url: result.source_url,
      text_status: result.text_status,
      text_method: result.text_method,
      source: result.source,
      consolidated_through: result.consolidated_through,
      excerpt: shown.startsWith("…") || shown.endsWith("…"),
      kaynak: sourceLine(names.get(result.id) ?? result.citation ?? result.title, passage.ref, result),
      ...(parents.get(result.id) ? { parent_law: parents.get(result.id)! } : {}),
      ...(() => {
        const article = (passage.ref ?? "").match(/^Madde\s+(\d+)/)?.[1];
        const hits = (later.get(result.id) ?? []).filter((a) => !a.articles.length || !article || a.articles.includes(article));
        return hits.length ? { amended_after: hits } : {};
      })(),
      // Measured on the quoted window itself: that is what the reader gets.
      coverage: stemCoverage(shown, params.q),
      score: result.score,
      ...(probabilities ? { probability: round3(probabilities[index]) } : {}),
    });
  }

  // The law was quoted while a regulation made under it was a close second
  // (OPUS-GOREVLER-5 item 10): four of the ten confident wrong answers on
  // 14 Nov quoted the law for a detail its regulation settles.
  let regulationClose = false;
  if (quotes[0] && offeredRegulation && quotes[0].document_id !== offeredRegulation && probabilities) {
    const i = candidates.findIndex((c) => c.result.id === offeredRegulation && !!c.ref);
    const p = i >= 0 ? (probabilities[i] ?? 0) : 0;
    if (i >= 0 && p > 0.05) {
      const reg = candidates[i];
      quotes[0].see_also = {
        document_id: reg.result.id,
        title: names.get(reg.result.id) ?? reg.result.title,
        ref: reg.ref,
        url: reg.url,
        probability: round3(p),
      };
      regulationClose = p >= (probabilities[0] ?? 0) / 2;
    }
  }

  // Confidence describes the quoted passage, not the ranking score (canonical
  // laws carry a fixed editorial score that says nothing about the passage).
  const top = quotes[0];
  const covered = top ? top.coverage.total === 0 || top.coverage.found / top.coverage.total >= 0.5 : false;
  const base: AnswerResponse["confidence"] = !top
    ? "low"
    : rerank?.applied
      ? // Clef's probability is the measured, better-calibrated signal here.
        rerankConfidence(rerank.top_probability ?? 0, rerank.none_probability ?? 0)
      : top.text_status === "full" && covered && top.coverage.found >= Math.min(2, top.coverage.total)
      ? "high"
      : top.coverage.found > 0
        ? "medium"
        : "low";
  // "high" also needs independent support; each reason below caps it at "medium".
  const caps: ConfidenceCap[] = [];
  if (base === "high" && top) {
    // A regulation quoted for a general question: the parent law may say otherwise or more.
    // Not when the regulation was offered as one made under the chosen law (children=1).
    // Also when the regulation was offered as one made under the chosen law
    // (children): on 14 Nov that exemption let a regulation answer a question
    // about the law itself with "high" (deniz/katı atık).
    if (statuteFirst && top && candidates[0]?.result.type === "tuzuk") caps.push("regulation");
    // The LLM named the statutes it expects to answer, and Clef chose another one:
    // on 2026-11-10 four of the six confident wrong answers were exactly this
    // (Kira (Denetim) -> İskan Yasası, KDV -> KDV İadesi, Hayvan Refahı -> Ceza).
    // Not when an authoritative concept the question names has the quoted statute as its own:
    // the cached rewrite of "milletvekili dokunulmazlığı ne zaman kaldırılır" named
    // laws that do not exist and capped the Anayasa m.84 answer (30 Nov 2026).
    if (
      params.agree !== false &&
      params.rewrite_laws !== false &&
      rerank?.applied &&
      rewriteDisagrees(rewriteSink[0], top.document_id, params.strong_laws === true) &&
      !conceptBacks(params.q, top.document_id)
    )
      caps.push("rewrite_disagrees");
    // reg_cap=1 (measuring): a regulation under the quoted law was nearly as likely.
    if (params.reg_cap === true && regulationClose) caps.push("regulation_exists");
    // A later amendment may have changed the quoted article (regulations; OPUS-GOREVLER-4 item 11).
    if (params.amended !== false && top.amended_after?.length) caps.push("possibly_amended");
    // Part of the statute is missing: another article (or a later paragraph) may change the answer.
    if (top.text_status !== "full") caps.push("partial_text");
    // OCR text: a misread digit changes a rate, a term or an article number.
    if (top.text_method === "ocr") caps.push("ocr_text");
    // Clef failed (daily Workers AI quota, timeout): the ranking is search order and
    // nothing checked that the passage answers. Measured 30 Nov 2026 with the quota
    // spent (21 of 153 questions reranked): 31 of 63 "high" answers were wrong.
    if (rerank && rerank.applied === false && rerank.error) caps.push("unreranked");
    // pair= (measuring): a second decision model chose another first candidate,
    // in the first ranking or in the focus step.
    if (rerank?.disagree || rerank?.focus?.disagree) caps.push("models_disagree");
  }
  // verify=1: "which candidate fits best" always has a winner, even when
  // none answers. One more, cheap question about the quoted window alone.
  let verifiedLow = false;
  if (params.verify && top && reranker?.ask && rerank && (base === "high" || base === "medium")) {
    try {
      const answer = await reranker.ask(
        { soru: params.q, madde: `${top.citation ?? top.title}${top.ref ? `, ${top.ref}` : ""}`, metin: top.text.slice(0, VERIFY_CHARS) },
        VERIFY_QUESTIONS,
      );
      rerank.verify = {
        applied: true,
        answers: round3(answer.answers ?? 0),
        refers: round3(answer.refers ?? 0),
        // Confidence with every other cap but before this check (for choosing thresholds).
        before: capConfidence(base, caps),
      };
      const p = answer.answers ?? 0;
      if (p < (params.verify_low ?? 0.15)) verifiedLow = true;
      else if (base === "high" && p < (params.verify_high ?? 0.5)) caps.push("unverified");
    } catch (error) {
      rerank.verify = { applied: false, error: error instanceof RerankLimitError ? "daily_limit" : "unavailable" };
    }
  }
  // The user chose a subject and the answer is from a statute outside it.
  const chosenCategory = params.category ? await documentCategories(store, top?.document_id ?? "") : [];
  const outsideCategory = !!(params.category && top && chosenCategory.length && !chosenCategory.includes(params.category));
  if (outsideCategory && base === "high") caps.push("outside_category");
  let confidence = capConfidence(base, caps);
  if (verifiedLow && confidence !== "low") {
    caps.push("unverified");
    confidence = "low";
  }
  // The focus step asked again among the statute's articles and Clef found
  // none of them answering ("none" at least the best article). Measured 19-20
  // Dec 2026 (two runs of 214 questions): such answers were right 0 of 7 times
  // at "high" or "medium" (Ceza m.205 for premeditated killing with p=0.81,
  // focus none 0.86); at "low" 3 of 16.
  const focusInfo = rerank?.focus;
  if (
    params.focus_none !== false &&
    confidence !== "low" &&
    focusInfo?.applied &&
    (focusInfo.none_probability ?? 0) >= (focusInfo.top_probability ?? 1)
  ) {
    caps.push("focus_none");
    confidence = "low";
  }
  // "Türkiye'de bedelli askerlik ücreti" is not answered by a KKTC statute,
  // however well one matches (10 Nov: Askerlik Yasası m.17 with p=0.81).
  if (params.jurisdiction !== false && confidence !== "low" && foreignJurisdiction(params.q)) {
    caps.push("foreign_jurisdiction");
    confidence = "low";
  }

  lap("quote");
  return {
    query: params.q,
    answer: top?.text ?? null,
    answer_type: "extractive",
    quotes,
    citations: [...new Set(quotes.map((quote) => quote.citation))],
    confidence,
    ...(caps.length ? { confidence_caps: caps } : {}),
    ...(params.category
      ? { category: { id: params.category, name: categoryName(params.category), mode: params.category_mode ?? "soft", outside: outsideCategory } }
      : {}),
    ...(rewriteSink[0] ? { query_rewrite: rewriteSink[0] } : {}),
    ...(rerank ? { rerank } : {}),
    ...(params.debug && params.terms ? { terms_matched: termSink.map((t) => ({ term: t.term, document_id: t.doc_id, ref: t.ref, status: t.status })) } : {}),
    ...(params.debug ? { timings: { ...timings, ...(rewriteSink[0]?.ms !== undefined ? { rewrite: rewriteSink[0].ms } : {}) } } : {}),
    concepts: search.concepts,
    disclaimer:
      "Bu yanıt metinden birebir alıntıdır; hukuki yorum veya bağlayıcı görüş değildir. " +
      "Resmî/bağlayıcı metin için source_url bağlantısına başvurun.",
    _meta: apiMeta(origin),
  };
}

type Passage = { result: SearchResult; ref: string | null; text: string; snippet: string; url: string };

async function focusStatutes(
  store: Store,
  reranker: NonNullable<Store["rerank"]>,
  params: SearchParams,
  origin: string,
  targets: { law: SearchResult; count: number }[],
  seen: Passage[],
  semanticHits: { doc_id: string; ref: string | null }[],
): Promise<{ info: NonNullable<NonNullable<AnswerResponse["rerank"]>["focus"]>; passages?: { passage: Passage; p: number; shown?: string }[] }> {
  const info: NonNullable<NonNullable<AnswerResponse["rerank"]>["focus"]> = {
    document_id: targets[0].law.id,
    ...(targets.length > 1 ? { document_ids: targets.map((t) => t.law.id) } : {}),
    candidates: 0,
    applied: false,
  };
  const tocInfo: NonNullable<typeof info.toc> = [];
  const lists = await Promise.all(
    targets.map(async ({ law, count }) => {
      // Articles Clef already saw for this statute lead the vector hits.
      const hints = [
        ...seen.filter((c) => c.result.id === law.id).map((c) => ({ doc_id: law.id, ref: c.ref })),
        ...semanticHits.filter((hit) => hit.doc_id === law.id),
      ];
      const tocRun = params.toc
        ? tocArticles(store, reranker, params, origin, law, hints.map((h) => h.ref)).then((t) => {
            tocInfo.push(t.info);
            return t.passages;
          })
        : Promise.resolve([] as Passage[]);
      const search = await searchDocuments(
        store,
        {
          q: params.q,
          mode: params.mode,
          doc_ids: [law.id],
          exclude_title: true,
          semantic_hits: hints,
          passages: count,
          limit: 1,
          offset: 0,
        },
        origin,
      );
      // What Clef already saw for this statute comes first and always stays in;
      // then the articles chosen from the table of contents (toc=1).
      const fromToc = await tocRun;
      const passages: Passage[] = [...seen.filter((c) => c.result.id === law.id && !!c.ref), ...fromToc];
      const result = search.results.find((r) => r.id === law.id);
      if (result?.matched_ref && result.matched_kind !== "title") {
        passages.push({
          result: law,
          ref: result.matched_ref,
          text: result.matched_text || result.snippet,
          snippet: result.snippet,
          url: result.matched_url ?? result.url,
        });
      }
      for (const other of result?.other_passages ?? []) {
        passages.push({ result: law, ref: other.ref, text: other.text, snippet: other.snippet, url: other.url });
      }
      return passages
        .filter((p, i) => passages.findIndex((q) => q.ref === p.ref) === i && !skipBoilerplate(p.ref, p.text, params))
        .slice(0, Math.max(count, 2) + fromToc.length);
    }),
  );
  if (params.toc && params.debug) info.toc = tocInfo;
  const unique = lists.flat();
  info.candidates = unique.length;
  if (unique.length < 2) return { info };
  try {
    const texts = await clefTexts(unique, params, store);
    const answer = await reranker.rerank(
      params.q,
      unique.map((c, i) => ({
        label: `${c.result.citation ?? c.result.title}${c.ref ? `, ${c.ref}` : ""}`,
        text: texts[i],
      })),
    );
    const order = unique
      .map((passage, i) => ({ passage, i, p: answer.probabilities[i] ?? 0 }))
      .sort((a, b) => b.p - a.p || a.i - b.i);
    info.applied = true;
    info.top_probability = round3(order[0]?.p ?? 0);
    info.none_probability = round3(answer.none);
    if (answer.second) info.disagree = answer.disagree === true;
    // "None of these articles": keep the first step's choice.
    if (answer.none >= (order[0]?.p ?? 0)) return { info };
    return { info, passages: order.map(({ passage, p, i }) => ({ passage, p, shown: texts[i] })) };
  } catch (error) {
    info.error = error instanceof RerankLimitError ? "daily_limit" : "unavailable";
    return { info };
  }
}

const SOURCE_NAMES: Record<string, string> = { gov: "mevzuat.gov.ct.tr", mahkemeler: "mevzuat.mahkemeler.net" };

/** "İş Yasası (22/1992) m.43, 25/2026 sayılı değişikliğe kadar birleştirilmiş metin, mevzuat.gov.ct.tr". */
export function sourceLine(
  name: string,
  ref: string | null,
  result: { source?: string | null; consolidated_through?: string | null; text_status?: string | null; text_method?: string | null },
): string {
  const article = ref ? ref.replace(/^Madde\s+/, "m.").replace(/\s*\((\d+)\/\d+\)$/, "") : null;
  const parts = [article ? `${name} ${article}` : name];
  parts.push(consolidationLabel(result.consolidated_through ?? null) ?? "güncelliği kaynakta belirtilmemiş metin");
  if (result.text_status && result.text_status !== "full") parts.push("kısmi metin");
  if (result.text_method === "ocr") parts.push(OCR_NOTE);
  const source = result.source ? SOURCE_NAMES[result.source] ?? result.source : null;
  if (source) parts.push(source);
  return parts.join(", ");
}

/** First chunk ord of each (document, article). */
async function locateArticles(store: Store, pairs: { docId: string; ref: string }[]): Promise<Map<string, number>> {
  const out = new Map<string, number>();
  if (!pairs.length) return out;
  const where = pairs.map(() => "(doc_id = ? AND (ref = ? OR ref LIKE ?))").join(" OR ");
  const rows = await store.all(
    `SELECT doc_id, ref, ord FROM chunks WHERE kind = 'article' AND (${where}) ORDER BY ord`,
    pairs.flatMap((p) => [p.docId, p.ref, `${p.ref} (%`]),
  );
  for (const row of rows) {
    const key = `${String(row.doc_id)}\u0000${baseArticleRef(asString(row.ref))}`;
    if (!out.has(key)) out.set(key, Number(row.ord));
  }
  return out;
}

/** quote_pick: the paragraph choice question. */
const QUOTE_PICK_OPTIONS = {
  instructions: "Sorunun cevabı maddenin hangi fıkrasında? Cevabı doğrudan veren fıkrayı seç.",
  chars: 450,
  none: "Hiçbir fıkra soruyu cevaplamıyor",
};

/**
 * The text shown for a quote. Default: the search snippet (320 characters
 * around the question's words). quote_chars=N: the whole article when it is at
 * most N characters, otherwise an N-character window. quote_pick=1 (first
 * quote only): for a longer article, Clef chooses the paragraph ("(1)", "(2)",
 * ...) that answers, and that paragraph is shown.
 */
async function quoteWindow(
  passage: Passage,
  params: SearchParams,
  reranker: Store["rerank"] | undefined,
  rerank: AnswerResponse["rerank"] | undefined,
): Promise<string> {
  const width = params.quote_chars;
  if (!width) return passage.snippet;
  const full = passage.text.replace(/…\s*$/, "").replace(/\s+/g, " ").trim();
  if (full.length <= width) return full;
  if (params.quote_pick && reranker) {
    const parts = full.split(/(?=\(\d{1,2}\)\s)/).map((p) => p.trim()).filter((p) => p.length > 20);
    if (parts.length >= 2 && parts.length <= 30) {
      try {
        const answer = await reranker.rerank(
          params.q,
          parts.map((p, i) => ({ label: `${passage.ref ?? ""} fıkra ${i + 1}`, text: p })),
          QUOTE_PICK_OPTIONS,
        );
        let best = 0;
        answer.probabilities.forEach((p, i) => {
          if (p > (answer.probabilities[best] ?? 0)) best = i;
        });
        const p = answer.probabilities[best] ?? 0;
        if (rerank) rerank.quote_pick = { paragraphs: parts.length, chosen: best + 1, probability: round3(p) };
        if (p > answer.none) {
          const chosen = parts[best];
          const text = chosen.length <= width ? chosen : makeSnippet(chosen, params.q, width);
          const startsArticle = full.startsWith(chosen);
          return `${startsArticle || text.startsWith("…") ? "" : "…"}${text}${full.endsWith(chosen) || text.endsWith("…") ? "" : "…"}`;
        }
      } catch {
        // fall back to the window below
      }
    }
  }
  return makeSnippet(full, params.q, width);
}

/** amended_after of the quoted documents (build: crawler/kktc/amendments.py). */
async function laterAmendments(store: Store, ids: string[]): Promise<Map<string, { id: string; date: string; articles: string[] }[]>> {
  const out = new Map<string, { id: string; date: string; articles: string[] }[]>();
  const unique = [...new Set(ids)];
  if (!unique.length) return out;
  try {
    const rows = await store.all(
      `SELECT id, json_extract(extra_json, '$.amended_after') AS later FROM documents WHERE id IN (${unique.map(() => "?").join(",")}) AND json_extract(extra_json, '$.amended_after') IS NOT NULL`,
      unique,
    );
    for (const row of rows) {
      try {
        const list = JSON.parse(String(row.later)) as { id: string; date: string; articles?: string[] }[];
        out.set(String(row.id), list.map((a) => ({ id: a.id, date: a.date, articles: a.articles ?? [] })));
      } catch {
        // a bad row: no warning rather than a wrong one
      }
    }
  } catch (error) {
    console.warn("amendments unavailable:", error instanceof Error ? error.message : error);
  }
  return out;
}

/** children=1: regulations offered with their law (at most), and the share a regulation needs to join. */
const CHILDREN_MAX = 12;
const CHILD_JOIN = 0.5;

/**
 * children=1 (OPUS-GOREVLER-4 item 8): the chosen law and the regulations made
 * under it, by their cards, in one choice. The regulation joins the focus
 * step when it wins, or gets at least half of the law's probability.
 */
async function chooseRegulation(
  store: Store,
  reranker: NonNullable<Store["rerank"]>,
  params: SearchParams,
  origin: string,
  law: SearchResult,
  rerank: NonNullable<AnswerResponse["rerank"]>,
): Promise<{ regulation: SearchResult; leads: boolean } | null> {
  let regulations = await regulationsOf(store, law.id).catch(() => []);
  rerank.children = { law: law.id, regulations: regulations.length };
  if (!regulations.length) return null;
  const cards = await statuteCards(store, [law.id, ...regulations.map((r) => r.id)]);
  if (regulations.length > CHILDREN_MAX) {
    // Many regulations (Motorlu Araçlar: 38): the ones whose name and card share most words with the question.
    const words = (r: { id: string; title: string }) => {
      const card = cards.get(r.id);
      return stemCoverage(`${card?.title ?? r.title} ${card?.card ?? ""}`, params.q).found;
    };
    regulations = regulations
      .map((r, i) => ({ r, i, n: words(r) }))
      .sort((a, b) => b.n - a.n || a.i - b.i)
      .slice(0, CHILDREN_MAX)
      .map((x) => x.r);
  }
  const options = [law.id, ...regulations.map((r) => r.id)];
  const titles = new Map(regulations.map((r) => [r.id, r.display || r.title]));
  try {
    const result = await reranker.rerank(
      params.q,
      options.map((id) => {
        const card = cards.get(id);
        const name = card?.title || (id === law.id ? law.citation ?? law.title : titles.get(id)) || id;
        return { label: name, text: card?.card ?? "" };
      }),
      CHILDREN_OPTIONS,
    );
    const pLaw = result.probabilities[0] ?? 0;
    let best = 1;
    for (let i = 2; i < options.length; i++) if ((result.probabilities[i] ?? 0) > (result.probabilities[best] ?? 0)) best = i;
    const pReg = result.probabilities[best] ?? 0;
    rerank.children.law_probability = round3(pLaw);
    if (pReg < CHILD_JOIN * pLaw || pReg <= result.none) return null;
    const query = documentSql(options[best]);
    const row = await store.first(query.sql, query.binds);
    if (!row) return null;
    rerank.children.chosen = options[best];
    rerank.children.probability = round3(pReg);
    const summary = mapSummary(row, origin);
    return { regulation: { ...summary, score: 0, snippet: "", highlights: [] } as unknown as SearchResult, leads: pReg > pLaw };
  } catch (error) {
    rerank.children.error = error instanceof RerankLimitError ? "daily_limit" : "unavailable";
    return null;
  }
}

/** Articles per table-of-contents call, and calls per statute (OPUS-GOREVLER-3 item 5). */
const TOC_PART = 60;
const TOC_MAX_PARTS = 3;
/** Articles taken from the table of contents into the focus step. */
const TOC_PICK = 5;
const TOC_HEADING = /^\s*([A-ZÇĞİÖŞÜ][^\n.:;]{2,80}?)\s+\d{1,4}[A-Z]?\s*[.(]/u;

/** "Madde 203: Taammüden Katil", or the article's first words when it has no heading. */
export function tocLabel(ref: string, head: string): string {
  const match = TOC_HEADING.exec(head);
  let heading = match ? match[1].replace(/\s+/g, " ").replace(/(?<=[a-zçğıöşü])-\s*(?=[a-zçğıöşü])/gu, "").trim() : "";
  if (heading.split(" ").length > 10) heading = "";
  const text = heading || head.replace(/\s+/g, " ").trim().slice(0, 80);
  return `${ref}: ${text}`;
}

/** law_toc=1: statutes read (the rewrite's first two), articles taken from each, and list parts per statute (420 articles). */
const LAW_TOC_PICKS = [5, 3];
const LAW_TOC_MAX_PARTS = 7;
/**
 * Characters of each article shown in the list: the margin heading and the
 * first words; more in short statutes (9 articles of the Limitation Act are
 * shown almost whole), within about 16,000 characters per statute.
 */
const TOC_HEAD_CHARS = { min: 160, max: 500, statute: 16_000 };

/**
 * law_toc=1: for the statutes the question or its rewrite names, the articles
 * chosen from the complete article list, with the rewrite's legal terms beside
 * the question ("süre yeniden mi başlar" + "zamanaşımı, borcun kabulü"). They
 * join the first ranking, which reads their text. A failed call adds nothing.
 */
async function namedStatuteArticles(
  store: Store,
  reranker: NonNullable<Store["rerank"]>,
  params: SearchParams,
  origin: string,
  rewrite: QueryRewriteInfo | undefined,
  results: SearchResult[],
  semanticHits: { doc_id: string; ref: string | null }[],
  candidates: Passage[],
): Promise<{ info: { document_id: string; articles: number; calls: number; refs: string[]; error?: string }[]; passages: Passage[] }> {
  const named = (rewrite?.strong_documents ?? [])
    .map((id) => results.find((r) => r.id === id))
    .filter((r): r is SearchResult => !!r && LEGISLATION_TYPES.has(r.type) && r.text_status !== "metadata")
    .slice(0, LAW_TOC_PICKS.length);
  const question = rewrite?.terms.length ? `${params.q} (${rewrite.terms.join(", ")})` : params.q;
  const runs = await Promise.all(
    named.map((law, i) => {
      const hints = [...candidates.filter((c) => c.result.id === law.id).map((c) => c.ref), ...semanticHits.filter((h) => h.doc_id === law.id).map((h) => h.ref)];
      return tocArticles(store, reranker, params, origin, law, hints, {
        question,
        heads: true,
        maxParts: LAW_TOC_MAX_PARTS,
        pick: LAW_TOC_PICKS[i],
      }).catch((error) => {
        console.warn("article list failed:", error instanceof Error ? error.message : error);
        return { info: { document_id: law.id, articles: 0, calls: 0, refs: [], error: "unavailable" }, passages: [] as Passage[] };
      });
    }),
  );
  return { info: runs.map((r) => r.info), passages: runs.flatMap((r) => r.passages) };
}

/**
 * The right article is often not a candidate at all, because candidates come
 * from word and vector matches ("önceden planlayarak öldürme" vs "Taammüden
 * Katil"). Clef chooses from the statute's article headings instead; the
 * chosen articles join the focus candidates, and the last step still reads
 * their text. Statutes longer than TOC_PART * TOC_MAX_PARTS articles send the
 * parts that hold the search hints (and the first part).
 */
async function tocArticles(
  store: Store,
  reranker: NonNullable<Store["rerank"]>,
  params: SearchParams,
  origin: string,
  law: SearchResult,
  hintRefs: (string | null)[],
  options: { question?: string; maxParts?: number; pick?: number; heads?: boolean } = {},
): Promise<{ info: { document_id: string; articles: number; calls: number; refs: string[]; error?: string }; passages: Passage[] }> {
  const maxParts = options.maxParts ?? TOC_MAX_PARTS;
  const info = { document_id: law.id, articles: 0, calls: 0, refs: [] as string[] } as {
    document_id: string;
    articles: number;
    calls: number;
    refs: string[];
    error?: string;
  };
  const query = options.heads ? tocSql(law.id, TOC_HEAD_CHARS.max) : tocSql(law.id);
  const rows = await store.all(query.sql, query.binds);
  const entries: { ref: string; label: string; head: string }[] = [];
  for (const row of rows) {
    const ref = baseArticleRef(asString(row.ref));
    const head = String(row.head ?? "");
    if (!ref || entries.some((e) => e.ref === ref) || skipBoilerplate(ref, head, params)) continue;
    entries.push({ ref, label: tocLabel(ref, head), head: head.replace(/\s+/g, " ").trim() });
  }
  info.articles = entries.length;
  const headChars = Math.round(Math.min(TOC_HEAD_CHARS.max, Math.max(TOC_HEAD_CHARS.min, TOC_HEAD_CHARS.statute / Math.max(1, entries.length))));
  if (entries.length < 2) return { info, passages: [] };
  const parts: { ref: string; label: string; head: string }[][] = [];
  for (let i = 0; i < entries.length; i += TOC_PART) parts.push(entries.slice(i, i + TOC_PART));
  let chosen = parts;
  if (parts.length > maxParts) {
    const hinted = new Set(hintRefs.map((ref) => (ref ? baseArticleRef(ref) : null)).filter(Boolean) as string[]);
    const score = (part: { ref: string }[]) => part.filter((e) => hinted.has(e.ref)).length;
    chosen = parts
      .map((part, i) => ({ part, i, n: score(part) }))
      .sort((a, b) => b.n - a.n || a.i - b.i)
      .slice(0, maxParts)
      .sort((a, b) => a.i - b.i)
      .map((x) => x.part);
  }
  info.calls = chosen.length;
  const picks: { ref: string; p: number }[] = [];
  try {
    const answers = await Promise.all(
      chosen.map((part) => reranker.rerank(
          options.question ?? params.q,
          // heads: the article's first words as text, so the label is not sent twice.
          part.map((e) => (options.heads ? { label: e.ref, text: e.head } : { label: e.label, text: "" })),
          options.heads ? { ...TOC_OPTIONS, chars: headChars } : TOC_OPTIONS,
        ),
      ),
    );
    answers.forEach((answer, k) => {
      chosen[k].forEach((e, i) => {
        const p = answer.probabilities[i] ?? 0;
        if (p > 0.02) picks.push({ ref: e.ref, p });
      });
    });
  } catch (error) {
    info.error = error instanceof RerankLimitError ? "daily_limit" : "unavailable";
    return { info, passages: [] };
  }
  const top = picks.sort((a, b) => b.p - a.p).slice(0, options.pick ?? TOC_PICK);
  info.refs = top.map((t) => t.ref);
  if (!top.length) return { info, passages: [] };
  const textQuery = chunksForArticlesSql(top.map((t) => ({ docId: law.id, ref: t.ref })));
  const chunks = await store.all(textQuery.sql, textQuery.binds);
  const passages: Passage[] = [];
  for (const { ref } of top) {
    const full = chunks
      .filter((chunk) => baseArticleRef(asString(chunk.ref)) === ref)
      .map((chunk) => String(chunk.text))
      .join("\n\n")
      .trim();
    if (!full) continue;
    passages.push({
      result: law,
      ref,
      text: capText(full, MATCHED_TEXT_LIMIT).text,
      snippet: makeSnippet(full, params.q),
      url: articleUrl(origin, law.id, ref),
    });
  }
  return { info, passages };
}

/** verify=1 (OPUS-GOREVLER-4 item 5): the quoted window and two yes/no questions. */
const VERIFY_CHARS = 900;
const VERIFY_QUESTIONS = {
  answers: "Bu metin, soruyu doğrudan ve tek başına cevaplıyor mu? Yalnızca konuya değinmesi yetmez; sorulan şeyin cevabı metinde olmalı.",
  refers: "Metin, cevabı vermek için başka bir maddeye veya fıkraya atıf yapıyor mu?",
};

function round3(value: number): number {
  return Math.round(value * 1000) / 1000;
}

/**
 * Thresholds from the 2026-11-04 measurement: for questions, Clef's top
 * probability >= 0.7 was right about two times in three and >= 0.9 four in
 * five; below ~0.35 the top passage was usually wrong.
 */
/**
 * The preamble ("Başlangıç"), the short title and the definitions article
 * ("Tefsir": "Bu Yasada metin başka türlü gerektirmedikçe ...") name every
 * subject of a statute, so they match many questions and answer none of them
 * (10 Nov: Kat Mülkiyeti Tüzüğü "Başlangıç" quoted for a meeting-frequency
 * question). Kept when the question asks what a term means.
 */
export function isBoilerplate(ref: string | null, text: string): boolean {
  if (ref === "Başlangıç") return true;
  const head = foldTr(text.slice(0, 260));
  return /\btefsir\b|metin baska turlu gerek|\bkisa isim\b/.test(head);
}

function skipBoilerplate(ref: string | null, text: string, params: SearchParams): boolean {
  if (params.boilerplate === true || asksDefinition(params.q)) return false;
  return isBoilerplate(ref, text);
}

const FOREIGN = [
  "turkiye", "almanya", "ingiltere", "birlesik krallik", "fransa", "amerika", "abd", "yunanistan", "japonya",
  "hollanda", "kanada", "avustralya", "isvicre", "italya", "rusya", "kore", "cin", "ispanya", "avrupa birligi",
  "guney kibris", "kibris cumhuriyeti", "rum yonetimi", "belcika", "avusturya", "isvec", "norvec", "danimarka",
  "iran", "israil", "misir", "azerbaycan", "ukrayna", "polonya", "portekiz", "irlanda", "hindistan", "brezilya",
];
const FOREIGN_RE = new RegExp(`\\b(?:${FOREIGN.join("|")})(?:'|’)?(?:n)?(?:de|da|te|ta|deki|daki|teki|taki)\\b`);

/** The question asks about another country's law ("Almanya'da ...") and not about KKTC. */
export function foreignJurisdiction(question: string): boolean {
  const q = foldTr(question);
  if (/\bkktc\b|kuzey kibris|(?<!guney )\bkibris(?:'|’)?ta\b/.test(q)) return false;
  return FOREIGN_RE.test(q);
}

export function asksDefinition(question: string): boolean {
  return /ne demek|tanim|anlami|ne denir|kime denir|kapsamina ne girer/.test(foldTr(question));
}

/** The question itself asks for a regulation, so regulations are not ranked lower. */
export function asksRegulation(question: string): boolean {
  return /t[uü]z[uü][kğ]|y[oö]netmeli[kğ]|usul ve esas/.test(question.toLocaleLowerCase("tr"));
}

/** Stable: laws (and the constitution) first, regulations after, each in their order. */
export function lawsBeforeRegulations<T extends { result: { type: string } }>(candidates: T[]): T[] {
  return [...candidates.filter((c) => c.result.type !== "tuzuk"), ...candidates.filter((c) => c.result.type === "tuzuk")];
}

export function capRegulation(confidence: AnswerResponse["confidence"], regulation: boolean): AnswerResponse["confidence"] {
  return capConfidence(confidence, regulation ? ["regulation"] : []);
}

/** Any cap turns "high" into "medium"; "medium" and "low" stay. */
export function capConfidence(confidence: AnswerResponse["confidence"], caps: readonly ConfidenceCap[]): AnswerResponse["confidence"] {
  return caps.length && confidence === "high" ? "medium" : confidence;
}

/** The rewrite named statutes (that resolved to documents) and the answer is from none of them. */
/** An authoritative legal concept the question names has this statute as its primary one. */
export function conceptBacks(query: string, documentId: string): boolean {
  return matchConcepts(query).some(
    (match) => match.concept.authoritative === true && (match.concept.primary?.includes(documentId) ?? false),
  );
}

export function rewriteDisagrees(info: QueryRewriteInfo | undefined, documentId: string, strongOnly = false): boolean {
  if (!info || info.error) return false;
  const named = strongOnly ? (info.strong_documents ?? []) : info.documents;
  return named.length > 0 && !named.includes(documentId);
}

export function rerankConfidence(top: number, none: number): AnswerResponse["confidence"] {
  if (none >= top) return "low";
  if (top >= 0.7) return "high";
  if (top >= 0.35) return "medium";
  return "low";
}

const CAP_LABELS: Record<ConfidenceCap, string> = {
  regulation: "cevap bir tüzükten; ana yasayı da kontrol edin",
  rewrite_disagrees: "beklenen yasalardan biri değil",
  partial_text: "kaynak metin eksik",
  foreign_jurisdiction: "soru başka bir ülkenin hukukunu soruyor",
  unverified: "alıntının soruyu doğrudan cevapladığı doğrulanamadı",
  possibly_amended: "metinden sonra çıkan bir değişiklik bu maddeyi değiştirmiş olabilir",
  outside_category: "seçtiğiniz konunun dışındaki bir yasadan",
  regulation_exists: "ayrıntı bu yasaya dayanan tüzükte olabilir",
  ocr_text: "metin taranmış PDF'ten OCR ile okundu; resmî PDF'le karşılaştırın",
  unreranked: "sıralama modeli şu an kullanılamadı; alıntının soruyu cevapladığı doğrulanmadı",
  models_disagree: "iki sıralama modeli farklı pasajı seçti",
  focus_none: "yasanın maddeleri arasında yeniden sorulunca hiçbiri soruyu cevaplamadı",
};

export function answerMarkdown(response: AnswerResponse): string {
  const lines: string[] = ["## Alıntı yanıt", ""];
  if (!response.quotes.length) {
    lines.push("_Bu soru için alıntılanabilir bir hüküm bulunamadı._");
  } else {
    const quote = response.quotes[0];
    lines.push(`> ${quote.text.replace(/\n+/g, " ")}`, "");
    if (quote.excerpt) lines.push("_Alıntı maddenin bir bölümüdür; maddenin tamamı için API bağlantısına bakın._", "");
    lines.push(`- **Kaynak:** ${quote.kaynak}`);
    if (quote.ref) lines.push(`- **Madde:** ${quote.ref}`);
    if (quote.amended_after?.length) {
      lines.push(
        `- **Uyarı:** Bu metinden sonra çıkan değişiklik(ler) maddeyi değiştirmiş olabilir: ${quote.amended_after
          .map((a) => `${a.date.split("-").reverse().join(".")} (\`${a.id}\`)`)
          .join(", ")}. Resmî Gazete'den kontrol edin.`,
      );
    }
    if (response.category?.outside)
      lines.push(`- **Not:** Bu alıntı seçtiğiniz konunun (${response.category.name}) dışındaki bir yasadan; soruyu doğru konu altında sorduğunuzu kontrol edin.`);
    if (quote.see_also)
      lines.push(`- **Ayrıntı için:** ${quote.see_also.title}${quote.see_also.ref ? `, ${quote.see_also.ref}` : ""} — ${quote.see_also.url}`);
    if (quote.parent_law) lines.push(`- **Dayanak yasa:** ${quote.parent_law.title} (\`${quote.parent_law.id}\`)`);
    if (quote.text_method === "ocr")
      lines.push(
        `- **Uyarı:** Bu metin taranmış resmî PDF'ten OCR ile okunmuştur; harf, rakam ve tablo hatası olabilir. Oran, süre, tutar ve madde numarasını alıntılamadan önce resmî PDF'le karşılaştırın: ${quote.source_url}`,
      );
    lines.push(`- **Güncellik:** ${consolidationLabel(quote.consolidated_through) ?? "Metnin hangi değişikliklere kadar güncel olduğu kaynakta belirtilmiyor; Resmî Gazete'den kontrol edin."}`);
    lines.push(`- **Kaynak:** ${quote.source_url}`);
    lines.push(`- **API:** ${quote.url}`);
    lines.push(`- **Güven:** ${response.confidence}${response.confidence_caps?.length ? ` (${response.confidence_caps.map((c) => CAP_LABELS[c]).join("; ")})` : ""}`);
    if (response.quotes.length > 1) {
      lines.push("", "### Diğer ilgili pasajlar", "");
      for (const other of response.quotes.slice(1)) {
        lines.push(`- ${other.citation}${other.ref ? `, ${other.ref}` : ""} — ${other.url}`);
      }
    }
  }
  lines.push("", `> ${response.disclaimer}`, "", `API: ${response._meta.docs}`);
  return lines.join("\n");
}

/** The document row, by its id or (for ids once zero-padded) its canonical id. */
async function findDocument(store: Store, id: string): Promise<{ row: StoreRow; id: string } | null> {
  const query = documentSql(id);
  const row = await store.first(query.sql, query.binds);
  if (row) return { row, id };
  const canonical = canonicalDocId(id);
  if (canonical === id) return null;
  const again = documentSql(canonical);
  const other = await store.first(again.sql, again.binds);
  return other ? { row: other, id: canonical } : null;
}

export async function getDocument(
  store: Store,
  id: string,
  origin: string,
  includeChunks = false,
): Promise<DocumentResponse | null> {
  const found = await findDocument(store, id);
  if (!found) return null;
  const { row } = found;
  id = found.id;

  const chunkQuery = chunksSql(id);
  const chunkRows = await store.all(chunkQuery.sql, chunkQuery.binds);
  const chunks: Chunk[] = chunkRows.map((chunk) => ({
    ord: Number(chunk.ord),
    kind: String(chunk.kind),
    ref: asString(chunk.ref),
    text: String(chunk.text),
  }));

  const body = chunks.filter((chunk) => chunk.kind !== "title");
  const content = body.map((chunk) => chunk.text).join("\n\n").trim();
  const summary = mapSummary(row, origin);
  const document: DocumentDetail = {
    ...summary,
    content,
    ...(includeChunks ? { chunks } : {}),
  };
  return { document, _meta: apiMeta(origin) };
}

export async function getArticle(
  store: Store,
  id: string,
  rawRef: string,
  origin: string,
): Promise<ArticleResponse | null> {
  const ref = normalizeArticleRef(rawRef);
  if (!ref) {
    throw new ApiError(
      400,
      "invalid_ref",
      'Madde referansı "12", "Madde 12" veya "30A" biçiminde olmalıdır.',
    );
  }
  const found = await findDocument(store, id);
  if (!found) return null;
  const { row } = found;
  id = found.id;

  const query = articleSql(id, ref);
  const partRows = await store.all(query.sql, query.binds);
  if (!partRows.length) {
    const listQuery = articleListSql(id);
    const list = await store.all(listQuery.sql, listQuery.binds);
    const refs = Array.from(
      new Set(list.map((item) => baseArticleRef(asString(item.ref))).filter(Boolean)),
    ).slice(0, 40);
    throw new ApiError(
      404,
      "article_not_found",
      `${id} içinde ${ref} bulunamadı. Mevcut referanslar: ${refs.join(", ") || "yok"}.`,
    );
  }

  const parts: Chunk[] = partRows.map((chunk) => ({
    ord: Number(chunk.ord),
    kind: String(chunk.kind),
    ref: asString(chunk.ref),
    text: String(chunk.text),
  }));
  return {
    document: mapSummary(row, origin),
    ref,
    parts,
    text: parts.map((part) => part.text).join("\n\n").trim(),
    _meta: apiMeta(origin),
  };
}

export async function listArticleRefs(
  store: Store,
  id: string,
  origin: string,
): Promise<{ document: DocumentSummary; articles: string[]; _meta: ApiMeta } | null> {
  const found = await findDocument(store, id);
  if (!found) return null;
  const { row } = found;
  id = found.id;
  const query = articleListSql(id);
  const rows = await store.all(query.sql, query.binds);
  const articles = Array.from(
    new Set(rows.map((item) => baseArticleRef(asString(item.ref))).filter(Boolean)),
  ) as string[];
  const unique = Array.from(new Set(articles));
  return { document: mapSummary(row, origin), articles: unique, _meta: apiMeta(origin) };
}

export async function listRecent(
  store: Store,
  type: string | undefined,
  limit: number,
  origin: string,
): Promise<RecentResponse> {
  const query = recentSql(type, limit);
  const rows = await store.all(query.sql, query.binds);
  const results = rows.map((row) => mapSummary(row, origin));
  return { count: results.length, results, _meta: apiMeta(origin) };
}

export async function getStats(store: Store, origin: string): Promise<StatsResponse> {
  const metaRows = await store.all(STATS_SQL.meta);
  const meta: Record<string, unknown> = {};
  for (const row of metaRows) {
    try {
      meta[String(row.key)] = JSON.parse(String(row.value));
    } catch {
      meta[String(row.key)] = row.value;
    }
  }
  // New builds carry the whole stats payload in one meta row. Fall back to the
  // seven live GROUP BY queries only for databases built before that change.
  if (meta.stats && typeof meta.stats === "object") {
    const { stats: _precomputed, ...base } = meta;
    return {
      stats: {
        ...base,
        ...(meta.stats as Record<string, unknown>),
        history: meta.history,
        type_labels: TYPE_LABELS,
      },
      _meta: apiMeta(origin),
    };
  }

  const [types, years, sources, status, latest, courts] = await Promise.all([
    store.all(STATS_SQL.types),
    store.all(STATS_SQL.years),
    store.all(STATS_SQL.sources),
    store.all(STATS_SQL.status),
    store.all(STATS_SQL.latest),
    store.all(STATS_SQL.courts),
  ]);
  return {
    stats: {
      ...meta,
      by_type: types,
      by_year: years,
      by_source: sources,
      text_status: status,
      latest_by_type: latest,
      courts,
      type_labels: TYPE_LABELS,
    },
    _meta: apiMeta(origin),
  };
}

export function documentMarkdown(doc: DocumentDetail, origin: string): string {
  const label = TYPE_LABELS[doc.type] ?? doc.type;
  const lines = [`# ${doc.title}`, ""];
  lines.push(`- **Atıf:** ${doc.citation}`);
  const consolidated = consolidationLabel(doc.consolidated_through);
  if (consolidated) lines.push(`- **Güncellik:** ${consolidated}`);
  lines.push(`- **Tür:** ${label}`);
  if (doc.number) lines.push(`- **Sayı:** ${doc.number}`);
  if (doc.date) lines.push(`- **Tarih:** ${doc.date}`);
  if (doc.court) lines.push(`- **Mahkeme:** ${doc.court}`);
  if (doc.parties) lines.push(`- **Taraflar:** ${doc.parties}`);
  if (doc.subject) lines.push(`- **Konu:** ${doc.subject}`);
  lines.push(`- **Kaynak:** ${doc.source} — ${doc.source_url}`);
  if (doc.text_method === "ocr")
    lines.push(`- **Metin:** ${OCR_NOTE}; alıntılamadan önce resmî PDF'le karşılaştırın`);
  lines.push("", "> Resmî ve bağlayıcı metin için yukarıdaki kaynak bağlantısını kullanın.", "");
  if (doc.summary) lines.push(`**Özet:** ${doc.summary}`, "");
  lines.push("---", "", doc.content || "_Bu belge için tam metin henüz indekslenmemiştir._");
  lines.push("", "---", `API: ${doc.url} · ${origin}/llms.txt`);
  return lines.join("\n");
}

export function articleMarkdown(
  doc: DocumentSummary,
  ref: string,
  text: string,
  origin: string,
): string {
  return [
    `# ${doc.title} — ${ref}`,
    "",
    `- **Belge:** ${doc.title}`,
    ...(doc.number ? [`- **Sayı:** ${doc.number}`] : []),
    `- **Kaynak:** ${doc.source_url}`,
    `- **API:** ${doc.url}/articles/${encodeURIComponent(ref.replace(/^Madde\s+/i, ""))}`,
    "",
    text || "_Metin bulunamadı._",
    "",
    "---",
    `Resmî metin için kaynak bağlantısına başvurun. · ${origin}/llms.txt`,
  ].join("\n");
}

/**
 * Longest question accepted. Every search embeds the question (Workers AI,
 * billed per token) and turns its words into FTS terms; without a cap one
 * 16 KB URL cost ~250 times a normal question, and the global gate counts
 * requests, not their size.
 */
export const MAX_QUERY_CHARS = 500;

export function assertQueryLength(query: string): void {
  if (query.length > MAX_QUERY_CHARS) {
    throw new ApiError(400, "query_too_long", `Soru en fazla ${MAX_QUERY_CHARS} karakter olabilir.`);
  }
}

export class ApiError extends Error {
  constructor(
    public status: number,
    public code: string,
    message: string,
  ) {
    super(message);
  }
}

export function short(text: string, limit = 600): string {
  return truncate(text, limit);
}

/** The rewrite of one question with resolved statutes (admin measurement; no search, no Clef). */
export async function rewriteQuestion(store: Store, params: SearchParams): Promise<QueryRewriteInfo> {
  assertQueryLength(params.q);
  if (!store.rewriter) throw new ApiError(501, "rewrite_unavailable", "LLM çevirisi bu çalışma ortamında yok.");
  return (await runRewrite(store, params)).info;
}

async function runRewrite(
  store: Store,
  params: SearchParams,
): Promise<{ info: QueryRewriteInfo; concept: LegalConcept | null }> {
  const info: QueryRewriteInfo = { terms: [], laws: [], documents: [] };
  try {
    const listed = async () => {
      const superseded = await supersededStatutes(store);
      return (await legislationTitles(store)).filter((t) => !superseded.has(t.id));
    };
    const catalog = async (prompt: RewritePrompt) =>
      prompt === "v4" ? statuteCatalogV4(await listed()).map((entry) => entry.name) : statuteNames(await listed());
    const started = Date.now();
    const rewrite = await store.rewriter!.rewrite(params.q, { model: params.rewrite_model, prompt: params.rewrite_prompt, catalog });
    if (params.debug) info.ms = Date.now() - started;
    info.terms = rewrite.terms;
    info.laws = rewrite.laws;
    if (rewrite.cached) info.cached = true;
    if (rewrite.from_catalog) info.from_catalog = true;
    if (rewrite.laws.length || params.title_mentions) {
      // Resolve names to the consolidated copy, not a first-published duplicate.
      const superseded = params.dedupe !== false ? await supersededStatutes(store) : new Set<string>();
      const titles = (await legislationTitles(store))
        .filter((t) => !superseded.has(t.id))
        .flatMap((t) => [t, ...(STATUTE_ALIASES[t.id] ?? []).map((alias) => ({ id: t.id, title: alias }))]);
      // A name copied from the v4 list is that very statute; others are matched by their words.
      const byName = params.rewrite_prompt === "v4" ? new Map(statuteCatalogV4(titles).map((e) => [nameKey(e.name), e.id])) : null;
      const hits = byName
        ? rewrite.laws.flatMap((law) => {
            const id = byName.get(nameKey(law));
            return id ? [{ id, strong: true }] : resolveLawsDetailed(titles, [law]);
          }).filter((hit, i, all) => all.findIndex((o) => o.id === hit.id) === i)
        : resolveLawsDetailed(titles, rewrite.laws);
      info.documents = hits.map((hit) => hit.id);
      info.strong_documents = hits.filter((hit) => hit.strong).map((hit) => hit.id);
      if (params.title_mentions) {
        // Statutes the question names itself, after the rewrite's (see titleMentions).
        info.mentioned = titleMentions(titles, params.q).filter((id) => !info.documents.includes(id));
        info.documents.push(...info.mentioned);
        info.strong_documents.push(...info.mentioned);
      }
    }
    // With strong_laws, only names that match a title in full boost the search;
    // weak matches pushed unrelated statutes into the candidates (11 Nov 2026).
    const primary = params.rewrite_laws === false ? [] : params.strong_laws ? (info.strong_documents ?? []) : info.documents;
    if (!info.terms.length && !primary.length) return { info, concept: null };
    return { info, concept: { id: "llm", label: "LLM", triggers: [], expand: info.terms, primary, weight: 1 } };
  } catch (error) {
    info.error = error instanceof RewriteLimitError ? "daily_limit" : "unavailable";
    console.warn("query rewrite failed:", error instanceof Error ? error.message : error);
    return { info, concept: null };
  }
}

/** Statutes whose articles are searched again, per answer. */
const IN_DOC_STATUTES = 4;

/** Best articles for the question's stems inside the top statutes (doc id -> base refs, best first). */
async function inDocArticles(
  store: Store,
  q: string,
  rows: StoreRow[],
  ftsScopeMissing: boolean,
): Promise<Map<string, string[]>> {
  const result = new Map<string, string[]>();
  const stems = stemMatch(q);
  if (!stems || ftsScopeMissing) return result;
  const docIds = [...new Set(rows.filter((row) => LEGISLATION_TYPES.has(String(row.type))).map((row) => String(row.id)))].slice(
    0,
    IN_DOC_STATUTES,
  );
  if (!docIds.length) return result;
  const query = inDocArticlesSql(stems, docIds);
  let found: StoreRow[];
  try {
    found = await store.all(query.sql, query.binds);
  } catch (error) {
    // Extra candidates only; the answer still works without them.
    console.warn("in-statute article search failed", error);
    return result;
  }
  for (const row of found) {
    const base = baseArticleRef(asString(row.ref));
    if (!base) continue;
    const docId = String(row.doc_id);
    const list = result.get(docId) ?? [];
    if (!list.includes(base)) list.push(base);
    result.set(docId, list);
  }
  return result;
}

/**
 * Retrieval measurement (OPUS-GOREVLER-5 item 1): what the first stage finds,
 * per channel, with no Clef call. The rewrite is the answer flow's (cached).
 * `doc`: also the article order inside that statute, as the focus step builds it.
 */
export async function retrieveDebug(
  store: Store,
  q: string,
  origin: string,
  options: {
    doc?: string;
    category?: string;
    category_mode?: "soft" | "hard";
    semantic_top_k?: number;
    semantic_weight?: number;
    questions?: boolean;
    questions_weight?: number;
    adapter?: number;
  } = {},
): Promise<{
  questions?: { doc_id: string; ref: string | null }[];
  docs: { id: string; type: string; refs: string[] }[];
  lexical_docs: string[];
  semantic: { doc_id: string; ref: string | null }[];
  rewrite: { documents: string[]; terms: string[] } | null;
  law_articles?: string[];
}> {
  const statuteFirst = !asksRegulation(q);
  const semanticSink: { doc_id: string; ref: string | null }[] = [];
  const rewriteSink: QueryRewriteInfo[] = [];
  const base: SearchParams = {
    q,
    mode: "auto",
    prefer: "mevzuat",
    statute_first: statuteFirst,
    skip_amendments: !/degisiklik/.test(foldTr(q)),
    passages: 3,
    limit: 30,
    offset: 0,
    ...(options.category ? { category: options.category, category_mode: options.category_mode ?? "soft" } : {}),
  };
  const questionsSink: { doc_id: string; ref: string | null }[] = [];
  const [fused, lexical] = await Promise.all([
    searchDocuments(
      store,
      {
        ...base,
        rewrite: !!store.rerank,
        rewrite_sink: rewriteSink,
        semantic_sink: semanticSink,
        // The fused order as live answers see it; 50 vector hits for the vector metrics.
        semantic_top_k: options.semantic_top_k,
        semantic_probe_k: 50,
        semantic_weight: options.semantic_weight,
        questions: options.questions,
        questions_weight: options.questions_weight,
        adapter: options.adapter,
        questions_sink: questionsSink,
      },
      origin,
    ),
    searchDocuments(store, { ...base, semantic: false, rewrite: false }, origin),
  ]);
  const refsOf = (r: SearchResult) =>
    [r.matched_kind !== "title" ? r.matched_ref : null, ...(r.other_passages ?? []).map((o) => o.ref)].filter(
      (x): x is string => !!x,
    );
  const out: Awaited<ReturnType<typeof retrieveDebug>> = {
    docs: fused.results.map((r) => ({ id: r.id, type: r.type, refs: refsOf(r) })),
    lexical_docs: lexical.results.map((r) => r.id),
    semantic: semanticSink.map((h) => ({ doc_id: h.doc_id, ref: h.ref })),
    ...(options.questions ? { questions: questionsSink.map((h) => ({ doc_id: h.doc_id, ref: h.ref })) } : {}),
    rewrite: rewriteSink[0] && !rewriteSink[0].error ? { documents: rewriteSink[0].documents, terms: rewriteSink[0].terms } : null,
  };
  if (options.doc) {
    const law = canonicalDocId(options.doc);
    const hints = semanticSink.filter((h) => h.doc_id === law);
    const inLaw = await searchDocuments(
      store,
      { q, mode: "auto", doc_ids: [law], exclude_title: true, semantic_hits: hints, passages: 12, limit: 1, offset: 0 },
      origin,
    );
    const r = inLaw.results.find((x) => x.id === law);
    out.law_articles = r ? refsOf(r) : [];
  }
  return out;
}


/**
 * What Clef sees of each passage: the window sharing the question's words
 * (clefPassage), or with window=semantic the window closest in meaning. One
 * embedding call for all windows; on any failure, the word window.
 */
async function clefTexts(passages: { text: string }[], params: SearchParams, store: Store): Promise<string[]> {
  if (params.window === false) return passages.map((p) => p.text);
  const lexical = passages.map((p) => clefPassage(p.text, params.q));
  const similarity = store.semantic?.similarity?.bind(store.semantic);
  if (!params.window_semantic || !similarity) return lexical;
  const windows = passages.map((p) => passageWindows(p.text));
  const flat = windows.flatMap((w) => (w.length > 1 ? w : []));
  if (!flat.length) return lexical;
  try {
    const scores = await similarity(params.q, flat);
    let k = 0;
    return windows.map((w, i) => {
      if (w.length <= 1) return lexical[i];
      let best = 0;
      for (let j = 0; j < w.length; j++) if ((scores[k + j] ?? -1) > (scores[k + best] ?? -1)) best = j;
      k += w.length;
      return w[best];
    });
  } catch (error) {
    console.warn("semantic window failed:", error instanceof Error ? error.message : error);
    return lexical;
  }
}
