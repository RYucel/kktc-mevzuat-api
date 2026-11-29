import { CATEGORIES, CATEGORY_IDS } from "./categories.js";
import {
  ApiError,
  answerQuestion,
  articleMarkdown,
  documentMarkdown,
  getArticle,
  getDocument,
  getStats,
  listArticleRefs,
  listRecent,
  searchDocuments,
} from "./operations.js";
import type { SearchParams, Store } from "./types.js";
import { changesMarkdown, getDocumentChanges, listChanges } from "./changes.js";
import { findStatutes, statuteCatalog } from "./titles.js";
import { recordFeedback } from "./feedback.js";

const PROTOCOL_VERSION = "2025-06-18";

type JsonRpcId = string | number | null;

interface JsonRpcRequest {
  jsonrpc: "2.0";
  id?: JsonRpcId;
  method: string;
  params?: Record<string, unknown>;
}

interface McpResult {
  status: number;
  body?: unknown;
}

/** belge: one statute id to restrict a search or an answer to. */
function belgeArg(args: Record<string, unknown>): Pick<SearchParams, "doc_ids"> {
  const id = typeof args.belge === "string" ? args.belge.trim() : "";
  if (!id) return {};
  if (!/^[a-z0-9][a-z0-9-]{1,120}$/.test(id)) throw new ApiError(400, "invalid_document_id", "belge geçerli bir belge kimliği olmalıdır (ör. yasa-22-1992).");
  return { doc_ids: [id] };
}

const TOOLS = [
  {
    name: "geri_bildirim",
    description:
      "sor aracının verdiği bir alıntının soruyu doğru cevaplayıp cevaplamadığını bildirir (yalnızca kullanıcı açıkça söylediğinde). " +
      "Soru metni saklanmaz; yalnızca özeti (hash), belge, madde ve karar kaydedilir.",
    inputSchema: {
      type: "object",
      properties: {
        soru: { type: "string" },
        document_id: { type: "string" },
        ref: { type: "string", description: "Alıntının maddesi (ör. 'Madde 43')." },
        verdict: { type: "string", enum: ["dogru", "yanlis"] },
      },
      required: ["soru", "document_id", "verdict"],
    },
  },
  {
    name: "yasa_bul",
    description:
      "Bir yasa veya tüzüğü adıyla, yaygın adıyla (ör. 'Ceza Yasası', 'Aile Yasası') ya da numarasıyla (22/1992) bulur; id, okunur ad, tür ve metin durumunu döndürür. " +
      "Sorunun hangi yasayla ilgili olduğunu biliyorsanız önce bunu kullanın, sonra sor aracını belge=id ile çağırın. " +
      "Yasalar için o yasa altında çıkarılan tüzükleri (regulations), tüzükler için dayanak yasayı (parent_law) da verir: usul, süre, form ve ücret gibi ayrıntılar çoğu zaman tüzüktedir.",
    inputSchema: {
      type: "object",
      properties: { ad: { type: "string", description: "Yasa/tüzük adı veya numarası." } },
      required: ["ad"],
    },
  },
  {
    name: "katalog",
    description:
      "Metni bulunan yürürlükteki yasa ve tüzüklerin listesi (değişiklik yasaları ve eski kopyalar hariç), sayfa başına 200. " +
      "Hangi yasanın bir konuyu düzenlediğine karar vermek için okuyun.",
    inputSchema: {
      type: "object",
      properties: {
        tur: { type: "string", enum: ["yasa", "tuzuk", "anayasa"] },
        kategori: { type: "string", enum: CATEGORIES.map((c) => c.id), description: "Yalnız bu konunun yasa ve tüzükleri." },
        sayfa: { type: "integer", minimum: 1, maximum: 50 },
      },
    },
  },
  {
    name: "search_mevzuat",
    description:
      "KKTC yasa, tüzük, anayasa ve mahkeme kararlarında Türkçe tam metin arama yapar. " +
      "Sonuçlardaki id ile get_document veya get_article çağırın. İlk adım olarak bunu kullanın.",
    inputSchema: {
      type: "object",
      properties: {
        query: { type: "string", description: "Arama sözcükleri; tırnak içinde tam ifade." },
        belge: { type: "string", description: "Aramayı tek bir yasa/tüzükle sınırla (yasa_bul ile bulunan id, ör. yasa-22-1992)." },
        type: {
          type: "string",
          enum: ["yasa", "tuzuk", "karar", "anayasa", "yonetmelik", "emirname", "kararname", "andlasma"],
        },
        year: { type: "integer", minimum: 1900, maximum: 2100 },
        source: { type: "string", enum: ["gov", "mahkemeler"], description: "İkisi de birleştirilmiş metin; birçok yasa (ör. Gelir Vergisi) yalnızca mahkemeler kaynağında. Genelde boş bırakın." },
        court: { type: "string", description: "Mahkeme adı içinde geçen ifade (yalnız kararlar)." },
        mode: {
          type: "string",
          enum: ["auto", "all", "any", "phrase"],
          description: "auto: önce tüm sözcükler, sonuç yoksa herhangi biri (varsayılan).",
        },
        prefer: {
          type: "string",
          enum: ["mevzuat", "ictihat"],
          description: "mevzuat: yasa/tüzük/anayasayı öne çıkar; ictihat: kararları öne çıkar.",
        },
        min_score: { type: "number", minimum: 0, description: "Bu skorun altındaki sonuçları at." },
        limit: { type: "integer", minimum: 1, maximum: 50 },
        offset: { type: "integer", minimum: 0, maximum: 1000 },
      },
      required: ["query"],
    },
  },
  {
    name: "sor",
    description:
      "Bir hukuk sorusuna metinden birebir alıntı ve hazır atıf döndürür. " +
      "Yorum üretmez; alıntılanan hükmü ve kaynağını verir. Cevap için ilk adım olarak kullanılabilir. " +
      "confidence 'low' ise bu alıntıyı cevap olarak sunmayın. Alıntıyı değiştirmeden aktarın; atıf olarak yalnızca alıntının kaynak satırını kullanın, " +
      "numara uydurmayın. excerpt=true ise alıntı maddenin bir bölümüdür; consolidated_through null ise metnin güncelliği bilinmiyor. " +
      "text_method='ocr' ise metin taranmış PDF'ten OCR ile okunmuştur ve hata içerebilir: bunu kullanıcıya söyleyin, resmî PDF'i (source_url) gösterin.",
    inputSchema: {
      type: "object",
      properties: {
        soru: { type: "string", description: "Doğal dilde hukuk sorusu." },
        belge: { type: "string", description: "Cevabı tek bir yasa/tüzükten al (yasa_bul ile bulunan id, ör. yasa-22-1992). Yasayı biliyorsanız verin." },
        type: {
          type: "string",
          enum: ["yasa", "tuzuk", "karar", "anayasa", "yonetmelik", "emirname", "kararname", "andlasma"],
        },
        prefer: { type: "string", enum: ["mevzuat", "ictihat"] },
        adet: { type: "integer", minimum: 1, maximum: 5, description: "Alıntı sayısı." },
        kategori: {
          type: "string",
          enum: CATEGORIES.map((c) => c.id),
          description:
            "Sorunun konusu: " +
            CATEGORIES.map((c) => `${c.id} (${c.name})`).join(", ") +
            ". Konuyu biliyorsanız kategori verin; emin değilseniz vermeyin. Konunun yasaları öne alınır, diğerleri dışlanmaz.",
        },
      },
      required: ["soru"],
    },
  },
  {
    name: "ictihat_ara",
    description:
      "Yalnızca KKTC mahkeme kararlarında (içtihat) arama yapar. Her sonuç hazır bir `citation` " +
      "(atıf) taşır; karara atıf yaparken künyeyi kendin oluşturma, bu alanı aynen kullan. " +
      "Mahkeme adlarını görmek için list_courts çağır. Tam metin için karar_getir.",
    inputSchema: {
      type: "object",
      properties: {
        ifade: { type: "string", description: "Aranacak sözcükler; tırnak içinde tam ifade." },
        mahkeme: {
          type: "string",
          description: "Mahkeme adı içinde geçen ifade, ör. 'Yargıtay', 'Anayasa', 'İdare'. Boş = tümü.",
        },
        yil: { type: "integer", minimum: 1900, maximum: 2100 },
        mod: { type: "string", enum: ["auto", "all", "any", "phrase"] },
        adet: { type: "integer", minimum: 1, maximum: 50 },
        sayfa: { type: "integer", minimum: 1, maximum: 50, description: "1'den başlar." },
      },
      required: ["ifade"],
    },
  },
  {
    name: "karar_getir",
    description:
      "Bir mahkeme kararının künyesini, hazır atfını ve resmî tam metnini Markdown olarak getirir.",
    inputSchema: {
      type: "object",
      properties: { id: { type: "string", description: "ictihat_ara sonucundaki id, ör. karar-e-5-1990-17712." } },
      required: ["id"],
    },
  },
  {
    name: "list_courts",
    description: "Veritabanındaki mahkemeleri karar sayısı ve yıl aralığıyla listeler.",
    inputSchema: { type: "object", properties: {} },
  },
  {
    name: "son_degisiklikler",
    description:
      "Güncel birleştirilmiş mevzuatta saptanan son değişiklikleri listeler (hangi yasanın hangi " +
      "maddeleri eklendi/değişti/kaldırıldı). Takip başlangıcından öncesi kayıtlı değildir.",
    inputSchema: {
      type: "object",
      properties: {
        since: { type: "string", description: "YYYY-AA-GG; bu tarihten sonra saptananlar." },
        type: { type: "string", enum: ["yasa", "tuzuk", "anayasa", "yonetmelik", "emirname", "kararname", "andlasma"] },
        limit: { type: "integer", minimum: 1, maximum: 200 },
      },
    },
  },
  {
    name: "degisiklikleri_getir",
    description:
      "Bir yasa/tüzüğün sürüm geçmişini getirir: her değişen maddenin önceki ve yeni metni. " +
      "Bir maddenin güncel olup olmadığını ya da yakın zamanda değişip değişmediğini sorarken kullanın.",
    inputSchema: {
      type: "object",
      properties: {
        id: { type: "string", description: "Belge id, ör. yasa-1-1998." },
        version: { type: "integer", minimum: 2, description: "Yalnız bu sürüme geçişteki değişiklikler." },
      },
      required: ["id"],
    },
  },
  {
    name: "get_document",
    description:
      "Bir belgenin künyesini ve tam metnini getirir. format=markdown LLM'e doğrudan verilebilir.",
    inputSchema: {
      type: "object",
      properties: {
        id: { type: "string", description: "Arama sonucundaki id, ör. yasa-1-1998." },
        format: { type: "string", enum: ["json", "markdown"], default: "markdown" },
      },
      required: ["id"],
    },
  },
  {
    name: "get_article",
    description:
      "Bir yasa/tüzük belgesindeki tek bir maddeyi getirir. ref: 12, Madde 12 veya 30A.",
    inputSchema: {
      type: "object",
      properties: {
        id: { type: "string" },
        ref: { type: "string" },
      },
      required: ["id", "ref"],
    },
  },
  {
    name: "list_document_articles",
    description: "Belgede bulunan madde referanslarını listeler.",
    inputSchema: {
      type: "object",
      properties: { id: { type: "string" } },
      required: ["id"],
    },
  },
  {
    name: "list_recent",
    description: "En yeni yayımlanmış belgeleri listeler (özellikle mahkeme kararları).",
    inputSchema: {
      type: "object",
      properties: {
        type: { type: "string", enum: ["yasa", "tuzuk", "karar", "anayasa"] },
        limit: { type: "integer", minimum: 1, maximum: 100 },
      },
    },
  },
  {
    name: "get_stats",
    description: "API kapsamı: belge sayıları, türler, yıllar ve tam metin durumu.",
    inputSchema: { type: "object", properties: {} },
  },
];

function rpcError(id: JsonRpcId, code: number, message: string): McpResult {
  return { status: 200, body: { jsonrpc: "2.0", id, error: { code, message } } };
}

function rpcResult(id: JsonRpcId, result: unknown): McpResult {
  return { status: 200, body: { jsonrpc: "2.0", id, result } };
}

function textResult(value: unknown, structured = true): Record<string, unknown> {
  const isString = typeof value === "string";
  return {
    content: [{ type: "text", text: isString ? value : JSON.stringify(value, null, 2) }],
    ...(structured && !isString ? { structuredContent: value } : {}),
  };
}

function toolError(error: unknown): Record<string, unknown> {
  const message = error instanceof Error ? error.message : String(error);
  return { content: [{ type: "text", text: `Hata: ${message}` }], isError: true };
}

function intArg(args: Record<string, unknown>, name: string, fallback?: number): number | undefined {
  const value = args[name];
  if (value === undefined || value === null || value === "") return fallback;
  const parsed = Number(value);
  return Number.isFinite(parsed) ? parsed : fallback;
}

function strArg(args: Record<string, unknown>, name: string): string | undefined {
  const value = args[name];
  return value === undefined || value === null ? undefined : String(value);
}

async function callTool(
  name: string,
  args: Record<string, unknown>,
  store: Store,
  origin: string,
): Promise<Record<string, unknown>> {
  switch (name) {
    case "search_mevzuat": {
      const query = strArg(args, "query") ?? "";
      if (!query.trim()) throw new ApiError(400, "missing_query", "query zorunludur.");
      const params: SearchParams = {
        q: query,
        mode: (strArg(args, "mode") as SearchParams["mode"]) || "auto",
        type: strArg(args, "type"),
        year: intArg(args, "year"),
        source: strArg(args, "source"),
        court: strArg(args, "court"),
        prefer: (strArg(args, "prefer") as SearchParams["prefer"]) || "mevzuat",
        min_score: intArg(args, "min_score", 0) ?? 0,
        limit: Math.min(50, Math.max(1, intArg(args, "limit", 10) ?? 10)),
        offset: Math.min(1000, Math.max(0, intArg(args, "offset", 0) ?? 0)),
        ...belgeArg(args),
      };
      return textResult(await searchDocuments(store, params, origin));
    }
    case "geri_bildirim": {
      return textResult(await recordFeedback(store, args as Record<string, unknown>));
    }
    case "yasa_bul": {
      const name = strArg(args, "ad") ?? strArg(args, "name") ?? "";
      if (!name.trim()) throw new ApiError(400, "missing_name", "ad zorunludur.");
      return textResult({ query: name, results: await findStatutes(store, name.slice(0, 200)) });
    }
    case "katalog": {
      const type = strArg(args, "tur");
      const page = Math.min(50, Math.max(1, intArg(args, "sayfa", 1) ?? 1));
      const category = mcpCategory(strArg(args, "kategori"));
      const { total, items } = await statuteCatalog(store, type, page, 200, category);
      return textResult({
        total,
        page,
        page_size: 200,
        ...(category ? { kategori: category } : {}),
        items: items.map((i) => ({ id: i.id, ad: i.name, tur: i.type, ...(i.categories ? { kategoriler: i.categories } : {}) })),
      });
    }
    case "sor": {
      const query = strArg(args, "soru") ?? strArg(args, "query") ?? "";
      if (!query.trim()) throw new ApiError(400, "missing_query", "soru zorunludur.");
      return textResult(
        await answerQuestion(
          store,
          {
            q: query,
            mode: "auto",
            type: strArg(args, "type"),
            prefer: (strArg(args, "prefer") as SearchParams["prefer"]) || "mevzuat",
            limit: Math.min(5, Math.max(1, intArg(args, "adet", 3) ?? 3)),
            offset: 0,
            ...belgeArg(args),
            ...(mcpCategory(strArg(args, "kategori")) ? { category: mcpCategory(strArg(args, "kategori")) } : {}),
          },
          origin,
        ),
      );
    }
    case "ictihat_ara": {
      const query = strArg(args, "ifade") ?? strArg(args, "query") ?? "";
      if (!query.trim()) throw new ApiError(400, "missing_query", "ifade zorunludur.");
      const limit = Math.min(50, Math.max(1, intArg(args, "adet", 10) ?? 10));
      const page = Math.min(50, Math.max(1, intArg(args, "sayfa", 1) ?? 1));
      const response = await searchDocuments(
        store,
        {
          q: query,
          mode: (strArg(args, "mod") as SearchParams["mode"]) || "auto",
          type: "karar",
          year: intArg(args, "yil"),
          court: strArg(args, "mahkeme") || undefined,
          limit,
          offset: Math.min(1000, (page - 1) * limit),
        },
        origin,
      );
      return textResult(response);
    }
    case "karar_getir": {
      const id = strArg(args, "id");
      if (!id) throw new ApiError(400, "missing_id", "id zorunludur.");
      const response = await getDocument(store, id, origin);
      if (!response) throw new ApiError(404, "document_not_found", `Karar bulunamadı: ${id}`);
      if (response.document.type !== "karar") {
        throw new ApiError(400, "not_a_decision", `${id} bir mahkeme kararı değil; get_document kullanın.`);
      }
      return textResult(documentMarkdown(response.document, origin), false);
    }
    case "list_courts": {
      const stats = await getStats(store, origin);
      return textResult({ courts: stats.stats.courts });
    }
    case "son_degisiklikler": {
      return textResult(
        await listChanges(
          store,
          {
            since: strArg(args, "since"),
            type: strArg(args, "type"),
            limit: Math.min(200, Math.max(1, intArg(args, "limit", 30) ?? 30)),
          },
          origin,
        ),
      );
    }
    case "degisiklikleri_getir": {
      const id = strArg(args, "id");
      if (!id) throw new ApiError(400, "missing_id", "id zorunludur.");
      const response = await getDocumentChanges(store, id, origin, intArg(args, "version"));
      if (!response) throw new ApiError(404, "document_not_found", `Belge bulunamadı: ${id}`);
      return textResult(changesMarkdown(response), false);
    }
    case "get_document": {
      const id = strArg(args, "id");
      if (!id) throw new ApiError(400, "missing_id", "id zorunludur.");
      const format = (strArg(args, "format") ?? "markdown").toLowerCase();
      const response = await getDocument(store, id, origin);
      if (!response) throw new ApiError(404, "document_not_found", `Belge bulunamadı: ${id}`);
      if (format === "markdown" || format === "md") {
        return textResult(documentMarkdown(response.document, origin), false);
      }
      return textResult(response);
    }
    case "get_article": {
      const id = strArg(args, "id");
      const ref = strArg(args, "ref");
      if (!id || !ref) throw new ApiError(400, "missing_argument", "id ve ref zorunludur.");
      const response = await getArticle(store, id, ref, origin);
      if (!response) throw new ApiError(404, "document_not_found", `Belge bulunamadı: ${id}`);
      return textResult(response);
    }
    case "list_document_articles": {
      const id = strArg(args, "id");
      if (!id) throw new ApiError(400, "missing_id", "id zorunludur.");
      const response = await listArticleRefs(store, id, origin);
      if (!response) throw new ApiError(404, "document_not_found", `Belge bulunamadı: ${id}`);
      return textResult(response);
    }
    case "list_recent": {
      const type = strArg(args, "type");
      const limit = Math.min(100, Math.max(1, intArg(args, "limit", 20) ?? 20));
      return textResult(await listRecent(store, type, limit, origin));
    }
    case "get_stats":
      return textResult(await getStats(store, origin));
    default:
      throw new ApiError(400, "unknown_tool", `Bilinmeyen araç: ${name}`);
  }
}

async function handleOne(
  request: JsonRpcRequest,
  store: Store,
  origin: string,
): Promise<McpResult> {
  const id = request.id ?? null;
  try {
    switch (request.method) {
      case "initialize": {
        const requested = String(request.params?.protocolVersion ?? "");
        const supported = ["2025-06-18", "2025-03-26", "2024-11-05"];
        return rpcResult(id, {
          protocolVersion: supported.includes(requested) ? requested : PROTOCOL_VERSION,
          capabilities: { tools: { listChanged: false } },
          serverInfo: { name: "kktc-mevzuat", version: "1.2.0" },
          instructions:
            "KKTC güncel mevzuatı ve içtihadı. Doğrudan alıntı için sor, mevzuat için search_mevzuat, " +
            "mahkeme kararları için ictihat_ara kullanın; sonuç id'siyle get_document/get_article " +
            "veya karar_getir çağırın. " +
            "Atıf yaparken sonuçtaki citation alanını aynen kullanın, künye uydurmayın. " +
            "Bir maddenin yakın zamanda değişip değişmediği için degisiklikleri_getir kullanın. " +
            "Yanıtlarda source_url verin; bağlayıcı metin resmî kaynaktır. " +
            "Tam talimatlar: " + origin + "/llms.txt",
        });
      }
      case "ping":
        return rpcResult(id, {});
      case "tools/list":
        return rpcResult(id, { tools: TOOLS });
      case "tools/call": {
        const name = String(request.params?.name ?? "");
        const args = (request.params?.arguments as Record<string, unknown>) ?? {};
        try {
          const result = await callTool(name, args, store, origin);
          return rpcResult(id, result);
        } catch (error) {
          return rpcResult(id, toolError(error));
        }
      }
      case "resources/list":
        return rpcResult(id, { resources: [] });
      case "resources/templates/list":
        return rpcResult(id, { resourceTemplates: [] });
      case "prompts/list":
        return rpcResult(id, { prompts: [] });
      default:
        return rpcError(id, -32601, `Method not found: ${request.method}`);
    }
  } catch (error) {
    return rpcError(id, -32603, error instanceof Error ? error.message : "Internal error");
  }
}

/** Handle a Streamable HTTP MCP POST body (single request or JSON-RPC batch). */
export async function handleMcp(payload: unknown, store: Store, origin: string): Promise<McpResult> {
  if (Array.isArray(payload)) {
    const responses: unknown[] = [];
    for (const item of payload) {
      if (!isRequest(item)) continue;
      if (item.id === undefined) continue;
      const result = await handleOne(item, store, origin);
      if (result.body !== undefined) responses.push(result.body);
    }
    if (!responses.length) return { status: 202 };
    return { status: 200, body: responses };
  }
  if (!isRequest(payload)) {
    return rpcError(null, -32600, "Invalid Request");
  }
  if (payload.id === undefined) {
    // Notification (e.g. notifications/initialized): acknowledge without a body.
    return { status: 202 };
  }
  return handleOne(payload, store, origin);
}

function isRequest(value: unknown): value is JsonRpcRequest {
  if (!value || typeof value !== "object") return false;
  const candidate = value as Record<string, unknown>;
  return candidate.jsonrpc === "2.0" && typeof candidate.method === "string";
}

/** MCP kategori: an unknown id is an error (the schema lists the ids). */
function mcpCategory(value: string | undefined): string | undefined {
  const id = (value ?? "").trim().toLowerCase();
  if (!id) return undefined;
  if (!CATEGORY_IDS.has(id)) throw new ApiError(400, "invalid_category", `kategori şunlardan biri olmalıdır: ${[...CATEGORY_IDS].join(", ")}.`);
  return id;
}
