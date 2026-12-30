import {
  clefNeurons,
  CLEF_MODEL_NEURONS_PER_MTOK,
  GEMINI_DECISION_MODELS,
  pairReranker,
  fallbackReranker,
  geminiDecide,
  geminiRewriteText,
  fallbackRewriter,
  GEMINI_REWRITE_MODELS,
  promptHasCatalog,
  rewriteInstructions,
  RERANK_MODEL,
  askInput,
  clefReranker,
  createApp,
  DECISION_MODELS,
  parseRewrite,
  type QueryRewriter,
  queryText,
  DEFAULT_REWRITE_PROMPT,
  REWRITE_PROMPTS,
  RewriteLimitError,
  SEMANTIC_DIMS,
  SEMANTIC_MODEL,
  type SemanticHit,
  timingSafeEqual,
  type Reranker,
  type FeedbackEntry,
  RerankLimitError,
  rerankInput,
  type SemanticIndex,
  type Store,
  type StoreRow,
  truncateEmbedding,
  type VectorUnit,
  type VectorWriter,
} from "@kktc/core";
import { DEFAULT_GATE_PER_MINUTE, gateExempt, passGate } from "./gate";
import { handleQuestions } from "./questions";
import { applyAdapter, handleEmbedQueries, handleVectorGet } from "./adapter";
import adapterWeights from "./adapter-weights.json";

/** Trained query adapter (scripts/train_adapter.py), or null before one is deployed. */
const ADAPTER = (adapterWeights as { w: number[][] | null }).w;

export { TrafficGate } from "./gate";

export interface Env {
  DB: D1Database;
  /** Workers AI (embeddings). Optional: without it search stays lexical. */
  AI?: Ai;
  /** Vectorize index of legislation articles (see .github/workflows/vectors.yml). */
  VECTORS?: Vectorize;
  /**
   * Second index under trial (OPUS-GOREVLER-5 item 5): 128 dimensions, units
   * with document context. Used only for admin requests with ?index=next.
   */
  VECTORS_NEXT?: Vectorize;
  /** Bearer token for /admin/vectors/*; set by the vectors workflow. */
  VECTOR_ADMIN_TOKEN?: string;
  /** "off" disables Clef answer reranking. */
  RERANK?: string;
  /** Google AI Studio key (secret). With it, Gemini Decision 2 ranks by default, clef-flash as fallback. */
  GEMINI_API_KEY?: string;
  /** "clef-flash" switches the default ranking back to clef-flash alone. */
  DECIDER?: string;
  /** Gemini Decision 2 units allowed per UTC day (public default 40000 ≈ $0.44; admin 20000). */
  GEMINI_DAILY_UNITS?: string;
  GEMINI_ADMIN_DAILY_UNITS?: string;
  /** Clef neurons allowed per UTC day (default 8000, inside the free Workers AI allocation). */
  CLEF_DAILY_NEURONS?: string;
  /** Clef neurons per UTC day for our own jobs (admin token: evals, smoke), counted apart (default 12000). */
  CLEF_ADMIN_DAILY_NEURONS?: string;
  /** "off" disables the LLM query rewrite. */
  REWRITE?: string;
  /** Workers AI model for the query rewrite (default @cf/openai/gpt-oss-20b). */
  REWRITE_MODEL?: string;
  /** Rewrites per UTC day for users (default 400) and for our own jobs (default 600). */
  REWRITE_DAILY_LIMIT?: string;
  REWRITE_ADMIN_DAILY_LIMIT?: string;
  /** "off" switches the default rewrite back to the Workers AI model alone. */
  GEMINI_REWRITE?: string;
  /** Gemini Helium rewrites per UTC day for users (default 50) and for our own jobs (default 600). */
  GEMINI_REWRITE_DAILY_LIMIT?: string;
  GEMINI_REWRITE_ADMIN_DAILY_LIMIT?: string;
  /** /admin/decide calls per UTC day (default 300). */
  DECIDE_ADMIN_DAILY_LIMIT?: string;
  /** Neurons the synthetic-question job may spend in all (default 240000, see questions.ts). */
  QUESTIONS_NEURON_CAP?: string;
  /** Per-client request limit (wrangler.toml [[ratelimits]]). */
  RATE_LIMITER?: RateLimit;
  /** Global per-minute circuit breaker (Durable Object, see gate.ts). */
  GATE?: DurableObjectNamespace;
  /** Requests reaching D1 allowed per minute across the Worker (default 100). */
  GATE_PER_MINUTE?: string;
}

/**
 * The Clef budget is counted in neurons, not calls: the statute choice over
 * cards and the table-of-contents step make calls of very different sizes
 * (OPUS-GOREVLER-3 item 6). 8000 neurons are what ~1000 average calls
 * (~2.3K tokens each, 3,455 neurons per M tokens) used, inside the 10K free
 * daily neurons with room for query embeddings and the weekly vector sync.
 * Above the limit answers keep the search order, so Clef can never put a
 * Workers AI charge on the bill.
 */
const DEFAULT_CLEF_DAILY_NEURONS = 8000;
/**
 * Our own measurement jobs (admin token) count on a separate counter, so an
 * eval run can never use up the users' daily Clef budget (it did on
 * 2026-11-09). On eval days the two together may pass the free 10K neurons:
 * 12K neurons are about $0.13 at $0.011 per 1K neurons (the old 1500 calls).
 */
const DEFAULT_CLEF_ADMIN_DAILY_NEURONS = 12000;
/**
 * Gemini Decision 2 (default ranking since 17 Dec 2026; measured: madde 73.4%,
 * high-but-wrong 6/80 against clef-flash's 72.9% and 13/93). Units are the same
 * neuron-equivalents as CLEF_MODEL_NEURONS_PER_MTOK ($0.10 per million input
 * tokens = 9091 per million); ~39 per question, so 40000 ≈ 1,000 questions,
 * ≈ $0.44 a day. Over the limit, or out of credit, clef-flash answers.
 */
const DEFAULT_GEMINI_DAILY_UNITS = 40000;
const DEFAULT_GEMINI_ADMIN_DAILY_UNITS = 20000;
const DEFAULT_DECIDER = "gemini-decision-2";
/**
 * One-off higher admin limits for measurement days (UTC dates). None now;
 * add a dated entry for a measurement that needs more.
 */
const CLEF_ADMIN_DAY_NEURONS: Record<string, number> = {};
const CENTI = 100;
/** /admin/decide calls per UTC day (eval-clef measurements; ~2.3K tokens each). */
const DEFAULT_DECIDE_ADMIN_DAILY_LIMIT = 300;

/** Daily counter in D1 (one small write per call); `amount` is added before the check. */
async function takeDaily(db: D1Database, key: string, limit: number, amount = 1): Promise<boolean> {
  const day = new Date().toISOString().slice(0, 10);
  const bump = () =>
    db
      .prepare(
        "INSERT INTO usage_counters (day, key, n) VALUES (?, ?, ?) " +
          "ON CONFLICT(day, key) DO UPDATE SET n = n + excluded.n RETURNING n",
      )
      .bind(day, key, amount)
      .first<{ n: number }>();
  let row: { n: number } | null;
  try {
    row = await bump();
  } catch (error) {
    if (!/no such table/i.test(String(error))) throw error;
    // Created by the D1 schema on the next data import; until then, here.
    await db
      .prepare("CREATE TABLE IF NOT EXISTS usage_counters (day TEXT NOT NULL, key TEXT NOT NULL, n INTEGER NOT NULL, PRIMARY KEY (day, key))")
      .run();
    row = await bump();
  }
  return Number(row?.n ?? Infinity) <= limit;
}

/** Clef use of one request (sent back as x-clef-calls and x-clef-neurons). */
interface ClefMeter {
  calls: number;
  neurons: number;
}

/**
 * Clef calls are charged before they run, from the request size (see
 * clefNeurons: characters / 3 as tokens, plus the short choice answer).
 */
function limitedReranker(
  inner: Reranker,
  db: D1Database,
  neuronLimit: number,
  key: string,
  meter: ClefMeter,
  model: string = RERANK_MODEL,
): Reranker {
  const charge = async (input: Record<string, unknown>): Promise<number> => {
    const neurons = clefNeurons(input, model);
    let allowed: boolean;
    try {
      allowed = await takeDaily(db, key, Math.round(neuronLimit * CENTI), Math.max(1, Math.ceil(neurons * CENTI)));
    } catch (error) {
      // Without a working counter, do not spend: fail closed (reported as
      // "unavailable", not "daily_limit").
      console.warn("clef counter unavailable:", error instanceof Error ? error.message : error);
      throw new Error(`Clef counter unavailable: ${error instanceof Error ? error.message : String(error)}`);
    }
    if (!allowed) throw new RerankLimitError();
    meter.calls += 1;
    meter.neurons += neurons;
    return neurons;
  };
  return {
    model: inner.model,
    async rerank(question, candidates, options) {
      await charge(rerankInput(question, candidates, options));
      return inner.rerank(question, candidates, options);
    },
    ...(inner.ask
      ? {
          async ask(state: Record<string, unknown>, questions: Record<string, string>) {
            await charge(askInput(state, questions));
            return inner.ask!(state, questions);
          },
        }
      : {}),
  };
}

/**
 * Query rewrite with a Workers AI LLM (packages/core/src/rewrite.ts). One
 * short call (~450 input, a few hundred output tokens with low reasoning,
 * ~30-40 neurons with gpt-oss-120b); counted per day like Clef, fail-closed,
 * and cut off after REWRITE_TIMEOUT_MS so a slow model never holds the answer.
 */
/**
 * Measured 2026-11-09 (eval-answer, 62 questions, live Clef, rewrite in
 * parallel with the main search): gpt-oss-20b put the right article first in
 * 69.1% (120b: 67.3%, no rewrite: 52.7%), "high" right 36/42 (120b 35/40),
 * 5.3 s average against 7.2 s, at about half the neurons.
 */
const DEFAULT_REWRITE_MODEL = "@cf/openai/gpt-oss-20b";
/** Per-request choice (rewrite_model=20b|120b), for measuring speed against accuracy. */
const REWRITE_MODELS = { "20b": "@cf/openai/gpt-oss-20b", "120b": "@cf/openai/gpt-oss-120b" } as const;
const DEFAULT_REWRITE_DAILY_LIMIT = 400;
const DEFAULT_REWRITE_ADMIN_DAILY_LIMIT = 600;
const REWRITE_TIMEOUT_MS = 6000;
/** Shorter: the fallback model still has to run after it. */
const GEMINI_REWRITE_TIMEOUT_MS = 5000;
/**
 * Helium rewrites per UTC day. A new question costs at most about $0.016 (8,000
 * tokens of statute names at $1.50 per million, less when Google serves them
 * from its cache); a repeated question is read from D1. 50 is at most $0.8 a day.
 */
const DEFAULT_GEMINI_REWRITE_DAILY_LIMIT = 50;
const DEFAULT_GEMINI_REWRITE_ADMIN_DAILY_LIMIT = 600;

/** Text of a Workers AI text-generation result (Responses API or classic "response"). */
function modelText(output: unknown): string {
  const o = output as { response?: unknown; output?: unknown; output_text?: unknown } | null;
  if (typeof o?.output_text === "string") return o.output_text;
  if (Array.isArray(o?.output)) {
    const parts: string[] = [];
    for (const item of o!.output as { type?: string; content?: { type?: string; text?: string }[] }[]) {
      if (item?.type !== "message") continue;
      for (const c of item.content ?? []) if (typeof c?.text === "string") parts.push(c.text);
    }
    if (parts.length) return parts.join("\n");
  }
  if (typeof o?.response === "string") return o.response;
  if (o?.response && typeof o.response === "object") return JSON.stringify(o.response);
  return "";
}

/**
 * Rewrites are cached in D1 per (model, normalized question). The LLM gives a
 * slightly different answer on every call, and that alone moved article@1 by
 * up to 10 points between two eval runs on 2026-11-10; with the cache the
 * same question always searches with the same terms (and costs no LLM call).
 */
const REWRITE_CACHE_DAYS = 90;
const REWRITE_CACHE_TABLE =
  "CREATE TABLE IF NOT EXISTS rewrite_cache (model TEXT NOT NULL, q TEXT NOT NULL, terms TEXT NOT NULL, laws TEXT NOT NULL, created_at TEXT NOT NULL, PRIMARY KEY (model, q))";

function rewriteCacheKey(question: string): string {
  return question
    .toLocaleLowerCase("tr")
    .replace(/\s+/g, " ")
    .trim()
    .replace(/[\s?.!,;:]+$/u, "")
    .slice(0, 500);
}

async function readRewriteCache(db: D1Database, model: string, q: string) {
  try {
    const row = await db
      .prepare("SELECT terms, laws, created_at FROM rewrite_cache WHERE model = ? AND q = ?")
      .bind(model, q)
      .first<{ terms: string; laws: string; created_at: string }>();
    if (!row) return null;
    const age = Date.now() - Date.parse(row.created_at);
    if (!(age >= 0 && age < REWRITE_CACHE_DAYS * 86_400_000)) return null;
    const terms = JSON.parse(row.terms) as unknown;
    const laws = JSON.parse(row.laws) as unknown;
    if (!Array.isArray(terms) || !Array.isArray(laws)) return null;
    return { terms: terms.map(String), laws: laws.map(String), cached: true };
  } catch {
    return null; // no table yet, or a bad row: ask the model
  }
}

async function writeRewriteCache(db: D1Database, model: string, q: string, terms: string[], laws: string[]) {
  const write = () =>
    db
      .prepare("INSERT OR REPLACE INTO rewrite_cache (model, q, terms, laws, created_at) VALUES (?, ?, ?, ?, ?)")
      .bind(model, q, JSON.stringify(terms), JSON.stringify(laws), new Date().toISOString())
      .run();
  try {
    await write();
    // Questions are not kept longer than they are used (promised on /kullanim).
    await db
      .prepare("DELETE FROM rewrite_cache WHERE created_at < ?")
      .bind(new Date(Date.now() - REWRITE_CACHE_DAYS * 86_400_000).toISOString())
      .run();
  } catch (error) {
    if (!/no such table/i.test(String(error))) throw error;
    await db.prepare(REWRITE_CACHE_TABLE).run();
    await write();
  }
}

function llmRewriter(
  ai: Ai,
  db: D1Database,
  model: string,
  limit: number,
  key: string,
  /** Google key. For requests that name a model it is passed for the admin token only (rewrite_model=gemini-*). */
  geminiKey?: string,
): QueryRewriter {
  return {
    async rewrite(question, options) {
      const asked = options?.model;
      const gemini =
        geminiKey && asked && asked in GEMINI_REWRITE_MODELS
          ? GEMINI_REWRITE_MODELS[asked as keyof typeof GEMINI_REWRITE_MODELS]
          : undefined;
      const chosen = gemini ?? (asked === "20b" || asked === "120b" ? REWRITE_MODELS[asked] : model);
      const prompt = options?.prompt ?? DEFAULT_REWRITE_PROMPT;
      // The prompt version is part of the cache key ("v1" keeps the old keys).
      const cacheModel = prompt === "v1" ? chosen : `${chosen}#${prompt}`;
      const cacheKey = rewriteCacheKey(question);
      const hit = await readRewriteCache(db, cacheModel, cacheKey);
      if (hit) return hit;
      const keep = async (text: string) => {
        const parsed = parseRewrite(text);
        if (!parsed) throw new Error(`rewrite unparsable: ${text.slice(0, 200)}`);
        try {
          await writeRewriteCache(db, cacheModel, cacheKey, parsed.terms, parsed.laws);
        } catch (error) {
          console.warn("rewrite cache write failed:", error instanceof Error ? error.message : error);
        }
        return parsed;
      };
      let allowed: boolean;
      try {
        allowed = await takeDaily(db, gemini ? `${key}-gemini` : key, limit);
      } catch (error) {
        throw new Error(`rewrite counter unavailable: ${error instanceof Error ? error.message : String(error)}`);
      }
      if (!allowed) throw new RewriteLimitError();
      if (gemini) {
        const instructions = rewriteInstructions(prompt, promptHasCatalog(prompt) ? await options?.catalog?.(prompt) : undefined);
        const text = await geminiRewriteText(geminiKey!, gemini, instructions, question.slice(0, 500), {
          signal: AbortSignal.timeout(GEMINI_REWRITE_TIMEOUT_MS),
        });
        return keep(text);
      }
      const run = ai.run(chosen as Parameters<Ai["run"]>[0], {
        instructions: REWRITE_PROMPTS[prompt],
        input: `Soru: ${question.slice(0, 500)}`,
        reasoning: { effort: "low" },
      } as never);
      const timeout = new Promise<never>((_, reject) => setTimeout(() => reject(new Error("rewrite timeout")), REWRITE_TIMEOUT_MS));
      const output = await Promise.race([run, timeout]);
      return keep(modelText(output));
    },
  };
}

function bearerIsAdmin(request: Request, env: Env): boolean {
  const token = env.VECTOR_ADMIN_TOKEN;
  const header = request.headers.get("authorization");
  return !!token && !!header && timingSafeEqual(header, `Bearer ${token}`);
}

/** 429 for clients over the per-minute limit; health, admin and our own jobs are exempt. */
async function rateLimited(request: Request, env: Env): Promise<Response | null> {
  if (!env.RATE_LIMITER) return null;
  const path = new URL(request.url).pathname;
  if (path === "/health" || path.startsWith("/admin/") || bearerIsAdmin(request, env)) return null;
  const client = request.headers.get("cf-connecting-ip") ?? "unknown";
  const { success } = await env.RATE_LIMITER.limit({ key: client });
  if (success) return null;
  return new Response(
    JSON.stringify({
      error: {
        code: "rate_limited",
        message: "Çok fazla istek. Lütfen bir dakika sonra tekrar deneyin.",
      },
    }),
    { status: 429, headers: { "content-type": "application/json; charset=utf-8", "retry-after": "60" } },
  );
}

/** Verdicts per UTC day (POST /v1/feedback, MCP geri_bildirim). */
const DEFAULT_FEEDBACK_DAILY_LIMIT = 500;
const FEEDBACK_TABLE =
  "CREATE TABLE IF NOT EXISTS feedback (day TEXT NOT NULL, q_hash TEXT NOT NULL, document_id TEXT NOT NULL, ref TEXT, verdict TEXT NOT NULL, created_at TEXT NOT NULL)";

class D1Store implements Store {
  /** D1 rows read by this request (sent back as x-d1-rows-read). */
  rowsRead = 0;
  queries = 0;

  constructor(
    private readonly db: D1Database,
    readonly semantic?: SemanticIndex,
    readonly rerank?: Reranker,
    readonly rewriter?: QueryRewriter,
    readonly questions?: SemanticIndex,
  ) {}

  async all(sql: string, binds: unknown[] = []): Promise<StoreRow[]> {
    let result: D1Result;
    try {
      result = await this.db.prepare(sql).bind(...binds).all();
    } catch (error) {
      // "D1 DB is overloaded. Too many resources consumed within a 10 second
      // window": a short burst; one retry after a pause usually succeeds.
      if (!/overloaded|Too many resources/i.test(String(error))) throw error;
      await new Promise((resolve) => setTimeout(resolve, 600));
      result = await this.db.prepare(sql).bind(...binds).all();
    }
    this.queries += 1;
    this.rowsRead += Number((result.meta as { rows_read?: number } | undefined)?.rows_read ?? 0);
    return (result.results ?? []) as StoreRow[];
  }

  /** One small write per verdict; capped per day, fail-closed. */
  async feedback(entry: FeedbackEntry): Promise<boolean> {
    const limit = this.feedbackLimit;
    let allowed: boolean;
    try {
      allowed = limit > 0 && (await takeDaily(this.db, "feedback", limit));
    } catch {
      return false;
    }
    if (!allowed) return false;
    const now = new Date().toISOString();
    const insert = () =>
      this.db
        .prepare("INSERT INTO feedback (day, q_hash, document_id, ref, verdict, created_at) VALUES (?, ?, ?, ?, ?, ?)")
        .bind(now.slice(0, 10), entry.q_hash, entry.document_id, entry.ref, entry.verdict, now)
        .run();
    try {
      await insert();
    } catch (error) {
      if (!/no such table/i.test(String(error))) throw error;
      await this.db.prepare(FEEDBACK_TABLE).run();
      await insert();
    }
    return true;
  }

  feedbackLimit = DEFAULT_FEEDBACK_DAILY_LIMIT;

  async first(sql: string, binds: unknown[] = []): Promise<StoreRow | null> {
    // .all() rather than .first(): only .all() reports rows_read.
    const rows = await this.all(sql, binds);
    return rows[0] ?? null;
  }
}

/** Dimensions of the trial index (VECTORS_NEXT). */
const NEXT_DIMS = 128;

async function embedFull(ai: Ai, texts: string[]): Promise<number[][]> {
  const output = (await ai.run(SEMANTIC_MODEL as Parameters<Ai["run"]>[0], { text: texts } as never)) as {
    data?: number[][];
  };
  if (!output?.data || output.data.length !== texts.length) {
    throw new Error("Workers AI returned no embeddings.");
  }
  return output.data;
}

async function embed(ai: Ai, texts: string[], dims = SEMANTIC_DIMS): Promise<number[][]> {
  return (await embedFull(ai, texts)).map((vector) => truncateEmbedding(vector, dims));
}

/** One query embedding per request, shared by the article and question indexes (both cut from it). */
type QueryEmbeddings = Map<string, Promise<number[]>>;

class VectorizeSemantic implements SemanticIndex, VectorWriter {
  constructor(
    private readonly ai: Ai,
    private readonly index: Vectorize,
    readonly dims: number = SEMANTIC_DIMS,
    private readonly shared: QueryEmbeddings = new Map(),
  ) {}

  async query(text: string, options: { topK: number; type?: string; adapt?: number }): Promise<SemanticHit[]> {
    // The API rejects longer questions; this keeps any other caller bounded too.
    const input = queryText(text.slice(0, 1000));
    let full = this.shared.get(input);
    if (!full) {
      full = embedFull(this.ai, [input]).then(([v]) => v);
      this.shared.set(input, full);
      full.catch(() => this.shared.delete(input));
    }
    let vector = truncateEmbedding(await full, this.dims);
    if (options.adapt && ADAPTER && ADAPTER.length === this.dims) vector = applyAdapter(vector, ADAPTER, options.adapt);
    const result = await this.index.query(vector, {
      topK: Math.min(options.topK, 50),
      returnMetadata: "all",
      ...(options.type ? { filter: { type: options.type } } : {}),
    });
    return result.matches.map((match) => {
      const metadata = (match.metadata ?? {}) as Record<string, unknown>;
      return {
        doc_id: String(metadata.doc_id ?? ""),
        ord: Number(metadata.ord ?? 0),
        ref: metadata.ref ? String(metadata.ref) : null,
        type: metadata.type ? String(metadata.type) : null,
        score: match.score,
      };
    }).filter((hit) => hit.doc_id);
  }

  async similarity(question: string, texts: string[]): Promise<number[]> {
    const input = queryText(question.slice(0, 1000));
    let full = this.shared.get(input);
    if (!full) {
      full = embedFull(this.ai, [input]).then(([v]) => v);
      this.shared.set(input, full);
      full.catch(() => this.shared.delete(input));
    }
    const q = truncateEmbedding(await full, this.dims);
    const out: number[] = [];
    // Documents are embedded without the instruction, as in the index.
    for (let i = 0; i < texts.length; i += 50) {
      for (const v of await embed(this.ai, texts.slice(i, i + 50), this.dims)) {
        out.push(v.reduce((sum, x, k) => sum + x * (q[k] ?? 0), 0));
      }
    }
    return out;
  }

  async upsert(units: VectorUnit[]): Promise<number> {
    const vectors = await embed(this.ai, units.map((unit) => unit.text), this.dims);
    await this.index.upsert(
      units.map((unit, i) => ({
        id: unit.id,
        values: vectors[i],
        metadata: { doc_id: unit.doc_id, ord: unit.ord, ref: unit.ref ?? "", type: unit.type },
      })),
    );
    return units.length;
  }

  async remove(ids: string[]): Promise<number> {
    // Small batches: a 500-id delete failed on 9 November 2026.
    for (let i = 0; i < ids.length; i += 100) {
      await this.index.deleteByIds(ids.slice(i, i + 100));
    }
    return ids.length;
  }
}

export default {
  async fetch(request: Request, env: Env, ctx: ExecutionContext): Promise<Response> {
    const limited = await rateLimited(request, env);
    if (limited) return limited;
    const path = new URL(request.url).pathname;
    if ((path === "/admin/embed-queries" || path === "/admin/vectors/get") && request.method === "POST") {
      if (!bearerIsAdmin(request, env)) {
        return new Response(JSON.stringify({ error: { code: "unauthorized", message: "Yetkisiz." } }), {
          status: 401,
          headers: { "content-type": "application/json; charset=utf-8" },
        });
      }
      if (path === "/admin/vectors/get") return handleVectorGet(request, env.VECTORS);
      if (!env.AI) return new Response(JSON.stringify({ error: "ai_unavailable" }), { status: 501 });
      const ai = env.AI;
      // ~1,000 calls of 64 questions cover the 42.9K synthetic questions; capped per day.
      return handleEmbedQueries(
        request,
        (texts) => embedFull(ai, texts),
        () => takeDaily(env.DB, "embed-admin", 1500),
      );
    }
    if (path === "/admin/questions") {
      if (!bearerIsAdmin(request, env)) {
        return new Response(JSON.stringify({ error: { code: "unauthorized", message: "Yetkisiz." } }), {
          status: 401,
          headers: { "content-type": "application/json; charset=utf-8" },
        });
      }
      return handleQuestions(request, env);
    }
    if (!gateExempt(path) && !bearerIsAdmin(request, env)) {
      const decision = await passGate(env.GATE, Number(env.GATE_PER_MINUTE ?? DEFAULT_GATE_PER_MINUTE));
      if (!decision.allowed) {
        return new Response(
          JSON.stringify({
            error: {
              code: "busy",
              message: "Hizmet şu an yoğun. Lütfen biraz sonra tekrar deneyin.",
              retry_after: decision.retryAfter,
            },
          }),
          {
            status: 503,
            headers: { "content-type": "application/json; charset=utf-8", "retry-after": String(decision.retryAfter) },
          },
        );
      }
    }
    // ?index=next (admin only): the trial index, for its sync and for measuring it.
    const nextIndex = new URL(request.url).searchParams.get("index") === "next" && bearerIsAdmin(request, env);
    const shared: QueryEmbeddings = new Map();
    const semantic = !env.AI
      ? undefined
      : nextIndex
        ? env.VECTORS_NEXT
          ? new VectorizeSemantic(env.AI, env.VECTORS_NEXT, NEXT_DIMS)
          : undefined
        : env.VECTORS
          ? new VectorizeSemantic(env.AI, env.VECTORS, SEMANTIC_DIMS, shared)
          : undefined;
    // The trial index now holds one vector per article made of its synthetic
    // questions (OPUS-GOREVLER-5 item 6); searched only with questions=1.
    const questions = env.AI && env.VECTORS_NEXT && !nextIndex ? new VectorizeSemantic(env.AI, env.VECTORS_NEXT, NEXT_DIMS, shared) : undefined;
    const decide = env.AI
      ? (model: string, input: Record<string, unknown>) =>
          env.AI!.run(`@cf/cloudflare/${model}` as Parameters<Ai["run"]>[0], input as never)
      : undefined;
    // Clef answer reranking (see packages/core/src/rerank.ts); RERANK=off disables it.
    const admin = bearerIsAdmin(request, env);
    const clefLimit = admin
      ? (CLEF_ADMIN_DAY_NEURONS[new Date().toISOString().slice(0, 10)] ??
        Number(env.CLEF_ADMIN_DAILY_NEURONS ?? DEFAULT_CLEF_ADMIN_DAILY_NEURONS))
      : Number(env.CLEF_DAILY_NEURONS ?? DEFAULT_CLEF_DAILY_NEURONS);
    const meter: ClefMeter = { calls: 0, neurons: 0 };
    // New keys in hundredths of a neuron (the old "clef" and "clef-admin" counted calls).
    // Admin measurements may try another decision model (?clef=clef-2); it is
    // charged at its own price against the same daily limit.
    // ?clef=gemini-decision-2 (admin only) asks Google's Decisions API instead,
    // when the GEMINI_API_KEY secret is set.
    const asked = new URL(request.url).searchParams.get("clef") ?? "";
    const gemini = GEMINI_DECISION_MODELS.has(asked) && env.GEMINI_API_KEY ? geminiDecide(env.GEMINI_API_KEY) : undefined;
    const clefModel =
      admin && asked in CLEF_MODEL_NEURONS_PER_MTOK && (!GEMINI_DECISION_MODELS.has(asked) || gemini) ? asked : RERANK_MODEL;
    const decideWith = clefModel === asked && gemini ? gemini : decide;
    const counterKey = admin ? "clef-admin-cn" : "clef-cn";
    const single =
      decideWith && env.RERANK !== "off" && clefLimit > 0
        ? limitedReranker(clefReranker(decideWith, clefModel), env.DB, clefLimit, counterKey, meter, clefModel)
        : undefined;
    // ?pair=gemini-decision-2 (admin only, measuring): a second decision model
    // ranks the same candidates; &pair_mode=mean averages the two, otherwise a
    // disagreement only caps "high". Both are charged against the same limit.
    const paired = new URL(request.url).searchParams.get("pair") ?? "";
    const pairMode = new URL(request.url).searchParams.get("pair_mode") === "mean" ? "mean" : "agree";
    const pairDecide =
      admin && paired !== clefModel && paired in CLEF_MODEL_NEURONS_PER_MTOK
        ? GEMINI_DECISION_MODELS.has(paired)
          ? env.GEMINI_API_KEY
            ? geminiDecide(env.GEMINI_API_KEY)
            : undefined
          : decide
        : undefined;
    // Default ranking: Gemini Decision 2 with its own daily limit, clef-flash when
    // it fails. Not when an admin measurement names a model (?clef=, ?pair=).
    const geminiDefault =
      !asked && !paired && single && env.GEMINI_API_KEY && (env.DECIDER ?? DEFAULT_DECIDER) === "gemini-decision-2";
    const geminiLimit = admin
      ? Number(env.GEMINI_ADMIN_DAILY_UNITS ?? DEFAULT_GEMINI_ADMIN_DAILY_UNITS)
      : Number(env.GEMINI_DAILY_UNITS ?? DEFAULT_GEMINI_DAILY_UNITS);
    const rerank =
      single && pairDecide
        ? pairReranker(single, limitedReranker(clefReranker(pairDecide, paired), env.DB, clefLimit, counterKey, meter, paired), pairMode)
        : geminiDefault && geminiLimit > 0
          ? fallbackReranker(
              limitedReranker(
                clefReranker(geminiDecide(env.GEMINI_API_KEY!), "gemini-decision-2"),
                env.DB,
                geminiLimit,
                admin ? "gemini-admin-cn" : "gemini-cn",
                meter,
                "gemini-decision-2",
              ),
              single,
              // Counted per day (gemini-fallback-unavailable / -daily_limit); the
              // gemini-watch workflow fails when Gemini keeps failing (credit out).
              (reason) => takeDaily(env.DB, `gemini-fallback-${reason}`, Number.MAX_SAFE_INTEGER),
            )
          : single;
    const rewriteLimit = admin
      ? Number(env.REWRITE_ADMIN_DAILY_LIMIT ?? DEFAULT_REWRITE_ADMIN_DAILY_LIMIT)
      : Number(env.REWRITE_DAILY_LIMIT ?? DEFAULT_REWRITE_DAILY_LIMIT);
    const baseRewriter =
      env.AI && env.REWRITE !== "off" && rewriteLimit > 0
        ? llmRewriter(env.AI, env.DB, env.REWRITE_MODEL ?? DEFAULT_REWRITE_MODEL, rewriteLimit, admin ? "llm-admin" : "llm", admin ? env.GEMINI_API_KEY : undefined)
        : undefined;
    const geminiRewriteLimit = admin
      ? Number(env.GEMINI_REWRITE_ADMIN_DAILY_LIMIT ?? DEFAULT_GEMINI_REWRITE_ADMIN_DAILY_LIMIT)
      : Number(env.GEMINI_REWRITE_DAILY_LIMIT ?? DEFAULT_GEMINI_REWRITE_DAILY_LIMIT);
    const rewriter =
      baseRewriter && env.AI && env.GEMINI_API_KEY && env.GEMINI_REWRITE !== "off" && geminiRewriteLimit > 0
        ? fallbackRewriter(
            llmRewriter(env.AI, env.DB, DEFAULT_REWRITE_MODEL, geminiRewriteLimit, admin ? "llm-admin" : "llm", env.GEMINI_API_KEY),
            baseRewriter,
            // Per day in usage_counters; printed by the gemini-watch workflow.
            (reason) => takeDaily(env.DB, `gemini-rewrite-fallback-${reason}`, Number.MAX_SAFE_INTEGER),
          )
        : baseRewriter;
    const store = new D1Store(env.DB, semantic, rerank, rewriter, questions);
    const app = createApp({
      store,
      runtime: semantic ? "cloudflare-d1+vectorize" : "cloudflare-d1",
      vectors: semantic,
      adminToken: env.VECTOR_ADMIN_TOKEN,
      decide: env.AI
        ? async (model, input) => {
            // Admin-only, but a leaked token must not mean unbounded Workers
            // AI spend: counted per UTC day like Clef, fail-closed.
            const limit = Number(env.DECIDE_ADMIN_DAILY_LIMIT ?? DEFAULT_DECIDE_ADMIN_DAILY_LIMIT);
            let allowed: boolean;
            try {
              allowed = limit > 0 && (await takeDaily(env.DB, "decide-admin", limit));
            } catch (error) {
              throw new Error(`decide counter unavailable: ${error instanceof Error ? error.message : String(error)}`);
            }
            if (!allowed) throw new Error("decide daily limit reached");
            return env.AI!.run(DECISION_MODELS[model] as Parameters<Ai["run"]>[0], input as never);
          }
        : undefined,
    });
    // D1's free tier is 5M rows read a day; this header shows what each
    // request costs (0 when served from the edge cache).
    const response = await app.fetch(request, env, ctx);
    const out = new Response(response.body, response);
    out.headers.set("x-d1-rows-read", String(store.rowsRead));
    out.headers.set("x-d1-queries", String(store.queries));
    out.headers.set("x-clef-calls", String(meter.calls));
    // Daily confidence and cap counts of user answers (numbers only, no questions).
    const confidence = response.headers.get("x-answer-confidence");
    if (confidence && !admin && response.status === 200) {
      const keys = [`answer-${confidence}`, ...(response.headers.get("x-answer-caps") ?? "").split(",").filter(Boolean).map((cap) => `cap-${cap}`)];
      ctx.waitUntil(
        Promise.all(keys.map((key) => takeDaily(env.DB, key, Number.MAX_SAFE_INTEGER))).catch((error) =>
          console.warn("answer counters:", error instanceof Error ? error.message : error),
        ),
      );
    }
    out.headers.set("x-clef-neurons", meter.neurons.toFixed(2));
    return out;
  },
};
