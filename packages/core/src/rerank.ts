/**
 * Answer reranking with Cloudflare Clef (a fast decision model).
 *
 * Measured on 2026-11-04 (scripts/eval-clef.mjs, 71 questions, top 10 hybrid
 * candidates): for natural-language questions Clef-flash choosing among the
 * candidates in one call put the right statute first in 63% of cases against
 * 40% for hybrid ranking, and its probability was a far more honest
 * confidence. For short keyword queries it made ranking worse (100% -> 72%),
 * so it is used only for questions (see wantsRerank). Per-candidate yes/no
 * scoring and the 27B model were both worse than one Clef-flash choice call.
 *
 * The request below is the measured configuration; change it only together
 * with a new measurement.
 */

import { wantsSemantic } from "./semantic.js";

export const RERANK_MODEL = "clef-flash";
/** Candidates sent to Clef (the measured setting). */
export const RERANK_CANDIDATES = 10;
/**
 * Passages Clef sees in the first step of /v1/answer. Measured 2026-11-16 on
 * 153 questions (scripts/eval-answer.mjs): 16 passages at 2 per statute
 * (8 statutes) against 10 at 3 (4 statutes): right article first 66.0% vs
 * 61.2%, "high" but wrong 10 vs 11, "statute not among candidates" misses
 * 14 vs 28, Clef 17.7 vs 15.1 neurons per question. 15 at 3 gave 62.1%;
 * 10 at 1 gave 52.9% (15 Nov).
 */
export const ANSWER_CANDIDATES = 16;
/**
 * Articles per document offered to Clef. Measured 2026-11-05 on 35
 * natural-language questions (scripts/eval-answer.mjs, live /v1/answer):
 *   passages=1: right article first 20.0%, in top 5 22.9%, "high" right 7/17
 *   passages=2: 45.7%, 45.7%, 13/19
 *   passages=3: 45.7%, 51.4%, 15/18 (all six "low" answers were wrong)
 * Right statute first stayed at 60% for all three; 3 costs ~0.2 s more.
 */
export const ANSWER_PASSAGES = 2; // with ANSWER_CANDIDATES (2026-11-16); 3 before
const PASSAGE_CHARS = 420;

/** The runtime's daily Clef budget is used up; answers fall back to search order. */
export class RerankLimitError extends Error {
  constructor(message = "Clef daily limit reached") {
    super(message);
    this.name = "RerankLimitError";
  }
}

export interface RerankCandidate {
  label: string;
  text: string;
}

export interface RerankResult {
  model: string;
  /** Probability that each candidate is the passage that answers. */
  probabilities: number[];
  /** Probability that none of them answers. */
  none: number;
  /** pairReranker: the two models chose different first candidates. */
  disagree?: boolean;
  /** pairReranker: the second model, and its error if it failed. */
  second?: { model: string; top?: number; error?: string };
  /** fallbackReranker: the first model failed and this one answered instead. */
  fallback_from?: { model: string; error: string };
}

export interface RerankOptions {
  /** The choice question (default: which passage answers). */
  instructions?: string;
  /** Characters of each candidate's text shown (default PASSAGE_CHARS). */
  chars?: number;
  /** The "none" option's wording. */
  none?: string;
}

export interface Reranker {
  /** The decision model this reranker asks, reported when a call fails. */
  model?: string;
  rerank(question: string, candidates: RerankCandidate[], options?: RerankOptions): Promise<RerankResult>;
  /**
   * Yes/no questions about one shared state (decision models' `noul` type):
   * returns the probability of "yes" for each question key.
   */
  ask?(state: Record<string, unknown>, questions: Record<string, string>): Promise<Record<string, number>>;
}

/** Decision-model input for yes/no questions (Clef shape; Gemini takes `state` as its `input` string). */
export function askInput(state: Record<string, unknown>, questions: Record<string, string>): Record<string, unknown> {
  return {
    state,
    questions: Object.fromEntries(Object.entries(questions).map(([k, instructions]) => [k, { type: "noul", instructions }])),
  };
}

/** Probability of "yes" from a `noul` answer ({ type: "noul", noul: 0.9 } or { probability }, ...). */
function yesProbability(answer: unknown): number | null {
  if (typeof answer === "number" && Number.isFinite(answer)) return answer > 1 ? answer / 100 : answer;
  if (typeof answer === "boolean") return answer ? 1 : 0;
  if (!answer || typeof answer !== "object") return null;
  const a = answer as Record<string, unknown>;
  const probs = a.probabilities as Record<string, unknown> | undefined;
  if (probs && typeof probs === "object") {
    for (const key of ["yes", "true", "evet"]) if (typeof probs[key] === "number") return probs[key] as number;
    for (const key of ["no", "false", "hayır"]) if (typeof probs[key] === "number") return 1 - (probs[key] as number);
  }
  for (const key of [typeof a.type === "string" ? a.type : "", "noul", "probability", "p", "yes", "value", "score"]) {
    if (key && key in a) {
      const p = yesProbability(a[key]);
      if (p !== null) return p;
    }
  }
  return null;
}

/** { answers: { k: <noul answer> } } -> { k: p(yes) }; null when nothing parsed. */
export function parseAsk(output: unknown, keys: string[]): Record<string, number> | null {
  const o = output as { answers?: Record<string, unknown>; output?: { answers?: Record<string, unknown> } } | null;
  const answers = o?.answers ?? o?.output?.answers;
  if (!answers) return null;
  const result: Record<string, number> = {};
  for (const key of keys) {
    const p = yesProbability(answers[key]);
    if (p !== null) result[key] = Math.min(1, Math.max(0, p));
  }
  return Object.keys(result).length ? result : null;
}

/** Statute choice over statute cards (OPUS-GOREVLER-3 item 3). */
export const LAW_PICK_OPTIONS: RerankOptions = {
  instructions: "Bu soruyu hangi yasa ya da tüzük düzenler? Adına ve konu özetine göre en uygun olanı seç.",
  chars: 600,
  none: "Hiçbiri bu konuyu düzenlemiyor",
};

/** children=1: a law and the regulations made under it (OPUS-GOREVLER-4 item 8). */
export const CHILDREN_OPTIONS: RerankOptions = {
  instructions:
    "Bu sorunun cevabı yasanın kendisinde mi, yoksa bu yasa altında çıkarılan tüzüklerden birinde mi? Ayrıntı, usul, süre, form ve ücret soruları çoğu zaman tüzüktedir.",
  chars: 500,
  none: "Hiçbiri bu konuyu düzenlemiyor",
};

/** Article choice over a statute's table of contents (OPUS-GOREVLER-3 item 5). */
export const TOC_OPTIONS: RerankOptions = {
  instructions: "Bu soruyu yasanın hangi maddesi düzenler? Madde başlıklarına göre en uygun olanı seç.",
  chars: 90,
  none: "Hiçbiri",
};

/** Runs one decision-model request (Workers AI binding in the Worker). */
export type DecideFn = (model: string, input: Record<string, unknown>) => Promise<unknown>;

const QUESTION_WORD =
  /(?:^|\s)(?:m[ıiuü](?:d[ıiuü]r|y[ıiuü]m|y[ıiuü]z|s[ıiuü]n(?:[ıiuü]z)?)?|nas[ıi]l|neden|ni[çc]in|hangi\w*|kim\w*|ka[çc]\w*|ne|nedir|nelerdir|nereye|nerede)(?=\s|$|[?.,])/i;

/**
 * Natural-language questions only. Keyword lookups ("nafaka", "kıdem
 * tazminatı") are already answered well by the canonical-statute ranking,
 * and Clef measurably hurt them.
 */
export function wantsRerank(query: string, mode?: string): boolean {
  if (!wantsSemantic(query, mode)) return false;
  const text = query.trim();
  const words = text.split(/\s+/).filter(Boolean).length;
  return words >= 4 || text.endsWith("?") || QUESTION_WORD.test(text.toLocaleLowerCase("tr"));
}

export function rerankInput(question: string, candidates: RerankCandidate[], options: RerankOptions = {}): Record<string, unknown> {
  const ids = candidates.map((_, i) => `c${i + 1}`);
  const criteria: Record<string, string> = Object.fromEntries(candidates.map((c, i) => [ids[i], c.label]));
  criteria.none = options.none ?? "Hiçbiri soruyu cevaplamıyor";
  const chars = options.chars ?? PASSAGE_CHARS;
  return {
    state: {
      soru: question.trim(),
      adaylar: candidates.map((c, i) => ({ id: ids[i], madde: c.label, metin: c.text.replace(/\s+/g, " ").trim().slice(0, chars) })),
    },
    questions: {
      pick: {
        type: "choice",
        instructions: options.instructions ?? "Bu adaylardan hangisi soruyu doğrudan cevaplayan yasa maddesidir?",
        criteria,
      },
    },
  };
}

/** Clef-flash price on Workers AI: neurons per million tokens. */
export const CLEF_NEURONS_PER_MTOK = 3455;
/**
 * Decision models an admin request may choose (?clef=), with their input
 * price in neurons per million tokens: clef-2 is $0.24 per million input
 * tokens (Workers AI model page, 14 Dec 2026) = 21,818 neurons at $0.011 per
 * 1K neurons, about 6.3 times clef-flash.
 */
export const CLEF_MODEL_NEURONS_PER_MTOK: Record<string, number> = {
  "clef-flash": CLEF_NEURONS_PER_MTOK,
  "clef-2": 21818,
  // Google's Decisions API ($0.10 per million input tokens, 15 Dec 2026), billed by
  // Google, not Workers AI; counted in the same neuron units only to keep the
  // daily limit meaningful.
  "gemini-decision-2": 9091,
};

/** Models answered by Google's Decisions API rather than Workers AI. */
export const GEMINI_DECISION_MODELS = new Set(["gemini-decision-2"]);

/**
 * The Clef request ({ state, questions }) as a Decisions API call: the same
 * question types and criteria; the state goes in as the shared input text. The
 * answer has the same shape ({ answers: { pick: { choice, probabilities } } }),
 * so parseRerank and parseAsk read it as they are.
 * https://aistudio.google.com/docs/decisions-api
 */
export function geminiDecide(apiKey: string, fetcher: typeof fetch = fetch): DecideFn {
  return async (model, input) => {
    const { state, questions } = input as { state?: unknown; questions?: unknown };
    const response = await fetcher("https://generativelanguage.googleapis.com/v1beta/decisions", {
      method: "POST",
      headers: { "content-type": "application/json", "x-goog-api-key": apiKey },
      body: JSON.stringify({ model, input: JSON.stringify(state ?? {}), questions }),
    });
    if (!response.ok) throw new Error(`Decisions API ${response.status}: ${(await response.text()).slice(0, 200)}`);
    return response.json();
  };
}
/** Tokens of the choice answer (one choice and its probabilities). */
const ANSWER_TOKENS = 40;

/** Estimated neurons of one Clef call: request characters / 3 as tokens, plus the answer. */
export function clefNeurons(input: Record<string, unknown>, model = RERANK_MODEL): number {
  const tokens = JSON.stringify(input).length / 3 + ANSWER_TOKENS;
  return (tokens * (CLEF_MODEL_NEURONS_PER_MTOK[model] ?? CLEF_NEURONS_PER_MTOK)) / 1_000_000;
}

/** Workers AI shape: { answers: { pick: { type: "choice", choice, probabilities: { c1: 0.1, ..., none } } } }. */
export function parseRerank(output: unknown, count: number, model = RERANK_MODEL): RerankResult | null {
  const pick = (output as { answers?: { pick?: { probabilities?: Record<string, unknown> } } } | null)?.answers?.pick;
  const probs = pick?.probabilities;
  if (!probs || typeof probs !== "object") return null;
  const probabilities: number[] = [];
  for (let i = 1; i <= count; i++) {
    const value = Number(probs[`c${i}`] ?? 0);
    probabilities.push(Number.isFinite(value) ? value : 0);
  }
  const none = Number(probs.none ?? 0);
  if (probabilities.every((p) => p === 0) && !none) return null;
  return { model, probabilities, none: Number.isFinite(none) ? none : 0 };
}

export function clefReranker(decide: DecideFn, model = RERANK_MODEL): Reranker {
  return {
    model,
    async ask(state, questions) {
      const output = await decide(model, { model, ...askInput(state, questions) });
      const result = parseAsk(output, Object.keys(questions));
      if (!result) throw new Error("Clef evet/hayır yanıtı çözümlenemedi.");
      return result;
    },
    async rerank(question, candidates, options) {
      const output = await decide(model, { model, ...rerankInput(question, candidates, options) });
      const result = parseRerank(output, candidates.length, model);
      if (!result) throw new Error("Clef yanıtı çözümlenemedi.");
      return result;
    },
  };
}

/**
 * Two decision models on the same question (admin measurement, ?pair=).
 * "agree": the first model's ranking, plus whether the second model's first
 * choice differs. "mean": both models' probabilities averaged. If the second
 * model fails, the first model's answer is used as it is (recorded).
 * The first model's yes/no questions (ask) are used unchanged.
 */
export function pairReranker(first: Reranker, second: Reranker, mode: "agree" | "mean" = "agree"): Reranker {
  const top = (p: number[]) => p.reduce((best, x, i) => (x > p[best] ? i : best), 0);
  return {
    model: `${first.model ?? RERANK_MODEL}+${second.model ?? "?"}${mode === "mean" ? "(mean)" : ""}`,
    ...(first.ask ? { ask: first.ask.bind(first) } : {}),
    async rerank(question, candidates, options) {
      const [a, b] = await Promise.allSettled([
        first.rerank(question, candidates, options),
        second.rerank(question, candidates, options),
      ]);
      if (a.status === "rejected") throw a.reason;
      const one = a.value;
      if (b.status === "rejected") {
        const error = b.reason instanceof RerankLimitError ? "daily_limit" : "unavailable";
        return { ...one, second: { model: second.model ?? "?", error } };
      }
      const two = b.value;
      const disagree = top(one.probabilities) !== top(two.probabilities);
      const info = { model: second.model ?? two.model, top: top(two.probabilities) };
      if (mode === "agree") return { ...one, disagree, second: info };
      return {
        model: `${one.model}+${two.model}(mean)`,
        probabilities: one.probabilities.map((p, i) => (p + (two.probabilities[i] ?? 0)) / 2),
        none: (one.none + two.none) / 2,
        disagree,
        second: info,
      };
    },
  };
}

/**
 * The first model, and the second one only when the first fails (Gemini
 * Decision 2 out of credit, over its own daily limit, a timeout): the answer
 * then carries fallback_from. Yes/no questions (ask) the same way.
 */
export function fallbackReranker(
  first: Reranker,
  backup: Reranker,
  onFallback?: (reason: "daily_limit" | "unavailable", message: string) => unknown,
): Reranker {
  const why = (error: unknown) => (error instanceof RerankLimitError ? "daily_limit" : "unavailable");
  const note = async (error: unknown) => {
    const message = error instanceof Error ? error.message : String(error);
    console.warn(`${first.model ?? "first reranker"} failed, using ${backup.model ?? "backup"}:`, message);
    try {
      await onFallback?.(why(error), message);
    } catch {
      // counting must never break an answer
    }
  };
  return {
    model: first.model,
    async rerank(question, candidates, options) {
      try {
        return await first.rerank(question, candidates, options);
      } catch (error) {
        await note(error);
        const answer = await backup.rerank(question, candidates, options);
        return { ...answer, fallback_from: { model: first.model ?? "?", error: why(error) } };
      }
    },
    ...(first.ask && backup.ask
      ? {
          async ask(state: Record<string, unknown>, questions: Record<string, string>) {
            try {
              return await first.ask!(state, questions);
            } catch (error) {
              await note(error);
              return backup.ask!(state, questions);
            }
          },
        }
      : {}),
  };
}
