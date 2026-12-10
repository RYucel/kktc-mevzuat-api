"""Bulgu kayıtları, örneklem kararları, kesinlik oranı ve Markdown özeti."""

from __future__ import annotations

import hashlib
import json
from collections import Counter, defaultdict
from pathlib import Path

import extract

VERDICTS = ("gercek_hata", "cikarici_hatasi", "bolme_hatasi", "ocr_hatasi", "belirsiz")

CODES = {
    "internal_missing": "İç atıf: madde aralığın içinde ama böyle bir madde yok (çoğu zaman bölmede kaybolmuş madde)",
    "internal_beyond": "İç atıf: belgenin son maddesinden sonra (çoğu zaman değişiklik metninin esas metne atfı)",
    "internal_no_sections": "İç atıf: belge maddelere bölünemedi",
    "external_no_doc": "Dış atıf: “N/YYYY sayılı … Yasası” külliyatta bulunamadı",
    "external_bad_alias": "Dış atıf: fixes/aliases.json bilinmeyen bir kimliğe işaret ediyor",
    "parent_missing": "Tüzüğün dayandığı yasa metinden çıkarılamadı",
    "parent_not_in_index": "Tüzüğün dayanak yasası külliyatta yok",
    "duplicate_section": "Aynı madde numarası iki kez",
    "section_order": "Madde numarası geriye gidiyor (önceki maddeden küçük)",
    "ref_to_repealed": "Mülga ya da iptal edilmiş maddeye atıf",
}


def _fid(doc: str, code: str, site: str, target: str, occ: int) -> str:
    return hashlib.sha1(f"{doc}|{code}|{site}|{target}|{occ}".encode()).hexdigest()[:12]


def fault_records(d, f_int, f_ext, f_par, f_ord, f_rep, thm, shard) -> list[dict]:
    p = d.parsed
    nums = [s.number for s in p.sections]
    max_num = max(nums) if nums else 0
    int_meta = [m for m in d.ref_meta if m["lean"] == "internal"]
    ext_meta = [m for m in d.ref_meta if m["lean"] == "external"]
    occ: Counter = Counter()
    out: list[dict] = []

    def add(code, site, target, theorem, article=None, snip="", extra=None):
        key = (code, site, target)
        occ[key] += 1
        rec = {
            "id": _fid(d.id, code, site, target, occ[key]),
            "code": code,
            "doc": d.id,
            "title": d.title,
            "type": d.type,
            "site": site,
            "target": target,
            "article": article,
            "snippet": snip,
            "theorem": theorem,
            "shard": shard,
            "source": d.source,
            "source_url": d.source_url,
            "text_method": d.text_method,
            "consolidated_through": d.consolidated_through,
        }
        if extra:
            rec.update(extra)
        out.append(rec)

    bad = set(f_int)
    for (site, target, pos), m in zip(d.internal, int_meta):
        if (site, target) not in bad:
            continue
        r = m["ref"]
        code = "internal_no_sections" if not nums else ("internal_beyond" if r.number > max_num else "internal_missing")
        add(code, site, target, thm["internal"], r.article, extract.snippet(p.site_texts.get(site, ""), r.start, r.end))
    bad = set(f_ext)
    for (site, target, pos), m in zip(d.external, ext_meta):
        if (site, target) not in bad:
            continue
        r = m["ref"]
        code = "external_bad_alias" if m.get("resolved") else "external_no_doc"
        add(code, site, target, thm["external"], f"{r.target} sayılı yasa, {r.article}",
            extract.snippet(p.site_texts.get(site, ""), r.start, r.end))
    for site, target in f_par:
        add("parent_missing" if not target else "parent_not_in_index", site, target, thm["parent"], None, d.title[:160])
    seen = Counter()
    for key, o, prev in f_ord:
        seen[key] += 1
        code = "duplicate_section" if o == prev else "section_order"
        secs = [s for s in p.sections if s.key == key]
        nth = min(seen[key], len(secs) - 1) if code == "duplicate_section" else 0
        text = secs[nth].text if secs else ""
        add(code, key, key, thm["order"], key.split(":", 1)[1], extract.snippet(text, 0, 0, 160))
    rep = set(f_rep)
    for (site, target, pos), m in zip(d.internal, int_meta):
        if (site, target) not in rep:
            continue
        r = m["ref"]
        status = next((s.status for s in p.sections if s.key == target), None)
        add("ref_to_repealed", site, target, thm["repealed"], r.article,
            extract.snippet(p.site_texts.get(site, ""), r.start, r.end), {"target_status": status})
    return out


# ---------------------------------------------------------------- kararlar

def load_verdicts(folder: Path) -> dict[str, list[dict]]:
    out: dict[str, list[dict]] = defaultdict(list)
    if not folder.exists():
        return out
    for path in sorted(folder.glob("*.jsonl")):
        for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            line = line.strip()
            if not line or line.startswith("//"):
                continue
            v = json.loads(line)
            if v.get("verdict") not in VERDICTS:
                raise SystemExit(f"{path}:{n}: geçersiz karar {v.get('verdict')!r}; şunlardan biri olmalı: {', '.join(VERDICTS)}")
            v["file"] = path.name
            out[v["fault_id"]].append(v)
    return out


def attach_verdicts(faults: list[dict], verdicts: dict[str, list[dict]]) -> None:
    for f in faults:
        vs = verdicts.get(f["id"], [])
        # aynı ajan/model birden çok karar verdiyse sonuncusu geçerli
        latest: dict[tuple, dict] = {}
        for v in vs:
            latest[(v.get("agent"), v.get("model"))] = v
        vs = list(latest.values())
        f["verdicts"] = [{k: v.get(k) for k in ("verdict", "agent", "model", "date", "note")} for v in vs]
        kinds = {v["verdict"] for v in vs if v["verdict"] != "belirsiz"}
        f["verdict"] = None if not vs else (kinds.pop() if len(kinds) == 1 else ("belirsiz" if not kinds else "anlasmazlik"))


def precision(faults: list[dict]) -> dict:
    out = {}
    by: dict[str, list[dict]] = defaultdict(list)
    for f in faults:
        by[f["code"]].append(f)
    for code in sorted(by):
        fs = by[code]
        judged = [f for f in fs if f["verdict"]]
        c = Counter(f["verdict"] for f in judged)
        decided = sum(c[k] for k in VERDICTS if k != "belirsiz")
        out[code] = {
            "faults": len(fs),
            "judged": len(judged),
            "verdicts": dict(sorted(c.items())),
            "precision": round(c["gercek_hata"] / decided, 3) if decided else None,
        }
    return out


# ---------------------------------------------------------------- sayılar ve özet

def counts(scope, faults, skipped, ignored, extras, index_size) -> dict:
    by_type = Counter(d.type for d in scope)
    status = Counter(s.status for d in scope for s in d.parsed.sections)
    per_code = Counter(f["code"] for f in faults)
    return {
        "totals": {
            "documents": len(scope),
            "documents_by_type": dict(sorted(by_type.items())),
            "documents_without_sections": sum(1 for d in scope if not d.parsed.sections),
            "sections": sum(len(d.parsed.sections) for d in scope),
            "sections_by_status": dict(sorted(status.items())),
            "internal_refs": sum(len(d.internal) for d in scope),
            "external_refs": sum(len(d.external) for d in scope),
            "parent_refs": sum(len(d.parent) for d in scope),
            "faults": len(faults),
            "index_size": index_size,
        },
        "faults_by_code": dict(sorted(per_code.items())),
        "skipped": dict(sorted(skipped.items())),
        "ignored_refs": len(ignored),
        "extras": {k: len(v) for k, v in extras.items()},
    }


def markdown(faults, counts, source, extras) -> str:
    t = counts["totals"]
    prec = precision(faults)
    lines = [
        "# KKTC mevzuatı: yapısal kontrol bulguları",
        "",
        "> Bu sayfa `tools/generate.py` tarafından üretilir. Resmî değildir; bağlayıcı metin kaynak kurumun yayımladığıdır.",
        "> Her bulgu Lean çekirdeğinde kanıtlanmış bir teoremdir, ama kanıtlanan şey **çıkarılmış veriye göre** atfın çözülmediğidir.",
        "> Bulgunun metindeki gerçek bir hata mı, yoksa çıkarıcı/madde bölme hatası mı olduğu örneklem kararlarıyla ölçülür (aşağıdaki kesinlik tablosu).",
        "",
        f"- Girdi: `{source['input_file']}` sha256 `{source['input_sha256'][:16]}…`, API derlemesi {source.get('api_built_at') or '?'}",
        f"- Generator: `{(source.get('generator_commit') or '?')[:10]}`, {source['shards']} shard",
        f"- Belge: {t['documents']} ({', '.join(f'{k} {v}' for k, v in t['documents_by_type'].items())}), madde: {t['sections']}, "
        f"iç atıf: {t['internal_refs']}, dış atıf: {t['external_refs']}, dayanak atfı: {t['parent_refs']}",
        f"- Maddelere bölünemeyen belge: {t['documents_without_sections']}; atlanan: "
        + ", ".join(f"{k} {v}" for k, v in counts["skipped"].items()),
        "",
        "## Bulgular",
        "",
        "| Kod | Açıklama | Bulgu | Karar verilen | Kesinlik |",
        "|---|---|---:|---:|---:|",
    ]
    for code, n in counts["faults_by_code"].items():
        p = prec.get(code, {})
        pr = "ölçülmedi" if p.get("precision") is None else f"%{p['precision'] * 100:.0f}"
        lines.append(f"| `{code}` | {CODES.get(code, '')} | {n} | {p.get('judged', 0)} | {pr} |")
    if not counts["faults_by_code"]:
        lines.append("| | bulgu yok | 0 | 0 | |")
    lines += ["", "## En çok bulgu olan belgeler", ""]
    per_doc = Counter((f["doc"], f["title"]) for f in faults)
    for (doc, title), n in per_doc.most_common(15):
        lines.append(f"- `{doc}` {title}: {n}")
    lines += [
        "",
        "## Lean dışı bulgular",
        "",
        f"- Aynı metnin iki kimlikle tutulması (`duplicate_instrument`): {len(extras['duplicate_instrument'])}",
        f"- Metninden sonra değişiklik tüzüğü çıkmış tüzük (`amended_after`): {len(extras['amended_after'])}",
        f"- Metni OCR ile okunmuş belge (`ocr_text`, bulguları düşük güvenli): {len(extras['ocr_text'])}",
        "",
        "Tüm kayıtlar: `results/faults.json`. Düzeltme ve itiraz: README'deki “Düzeltmeler” bölümü.",
        "",
    ]
    return "\n".join(lines)
