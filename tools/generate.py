"""lean-input.db -> Lean shard'ları + sonuç dosyaları.

    python tools/generate.py --input lean-input.db.gz [--manifest lean-input.json] [--out .]
                             [--only id1,id2] [--types yasa,tuzuk,anayasa]

Üretir (elle düzenlenmez):
  KKTCLaw/Index.lean        tüm belge kimlikleri (dış ve dayanak atıfları için)
  Gen/<tür>-NNN.lean        her belge için veri + teoremler
  results/*.json, faults.md bulgular, sayılar, kaynak bilgisi
  build/shards.json         CI matrisi için shard listesi

Elle yapılan düzeltmeler fixes/ altında (GitHub web arayüzünden düzenlenebilir):
  fixes/aliases.json   {"24/1982": "yasa-24-1982"}  atıf numarası -> belge kimliği
  fixes/status.json    {"yasa-1-1998#body:12": "mulga"}  madde durumu
  fixes/ignore.json    [{"doc": ..., "site": ..., "target": ..., "reason": ...}]
                       çıkarıcı hatası olduğu doğrulanmış atıflar; Lean'e girmez,
                       results/ignored.json'da gerekçesiyle listelenir

Aynı girdi + aynı fixes + aynı kod -> bayt bayt aynı çıktı. Yalnızca standart kütüphane.
"""

from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
from collections import Counter, defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import extract  # noqa: E402
import report  # noqa: E402

TYPES = ("anayasa", "yasa", "tuzuk")
SHARD_BUDGET = int(os.environ.get("KKTC_SHARD_BUDGET", "6000"))
SHARD_MAX_DOCS = int(os.environ.get("KKTC_SHARD_MAX_DOCS", "80"))
LIST_PART = 300  # Lean liste literali bu boyutu aşınca parçalara bölünür
INDEX_PART = 500


# ---------------------------------------------------------------- girdi

def open_input(path: Path) -> sqlite3.Connection:
    if path.suffix == ".gz":
        tmp = Path(tempfile.mkdtemp()) / "lean-input.db"
        with gzip.open(path, "rb") as fin, open(tmp, "wb") as fout:
            shutil.copyfileobj(fin, fout)
        path = tmp
    conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    return conn


def load_json(path: Path, default):
    if path.exists():
        text = path.read_text(encoding="utf-8").strip()
        return json.loads(text) if text else default
    return default


def git_commit(root: Path) -> str:
    try:
        return subprocess.run(["git", "rev-parse", "HEAD"], cwd=root, capture_output=True, text=True, check=True).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return ""


# ---------------------------------------------------------------- Lean metni

def lean_str(s: str) -> str:
    s = s.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n").replace("\t", "\\t")
    s = "".join(ch for ch in s if ch >= " ")
    return f'"{s}"'


def ident(doc_id: str) -> str:
    base = "d_" + re.sub(r"[^A-Za-z0-9_]", "_", doc_id)
    return base


def lean_list(items: list[str]) -> str:
    return "[" + ", ".join(items) + "]"


def ref_triple(r: tuple[str, str, int]) -> str:
    return f"({lean_str(r[0])}, {lean_str(r[1])}, {r[2]})"


def pair(p: tuple[str, str]) -> str:
    return f"({lean_str(p[0])}, {lean_str(p[1])})"


def split_def(name: str, typ: str, items: list[str], lines: list[str]) -> str:
    """Uzun listeyi parçalı tanımlara böl, birleştiren ifadeyi döndür."""
    if len(items) <= LIST_PART:
        return lean_list(items)
    parts = []
    for i in range(0, len(items), LIST_PART):
        pname = f"{name}_{i // LIST_PART}"
        lines.append(f"def {pname} : {typ} :=\n  {lean_list(items[i:i + LIST_PART])}\n")
        parts.append(pname)
    return " ++ ".join(parts)


# ---------------------------------------------------------------- model

class Doc:
    def __init__(self, row: sqlite3.Row):
        self.id: str = row["id"]
        self.type: str = row["type"]
        self.title: str = row["title"]
        self.number: str | None = row["number"]
        self.source: str = row["source"]
        self.source_url: str = row["source_url"]
        self.pdf_url: str | None = row["pdf_url"]
        self.text_status: str = row["text_status"]
        self.text_method: str | None = row["text_method"]
        self.consolidated_through: str | None = row["consolidated_through"]
        self.parent_law: str | None = row["parent_law"]
        self.duplicate_of: str | None = row["duplicate_of"]
        self.amended_after = json.loads(row["amended_after"]) if row["amended_after"] else []
        self.checksum: str | None = row["checksum"]
        self.parsed: extract.Parsed | None = None
        self.internal: list[tuple[str, str, int]] = []
        self.external: list[tuple[str, str, int]] = []
        self.parent: list[tuple[str, str, int]] = []
        self.ref_meta: list[dict] = []  # her Lean atfı için kaynak bilgisi (aynı sırayla, tür bazında)


def law_number_map(docs: list[Doc], aliases: dict[str, str]) -> dict[str, str]:
    """'24/1982' -> belge kimliği. Mükerrer kopya ve değişiklik yasası değil, gov önce."""
    cands: dict[str, list[Doc]] = defaultdict(list)
    for d in docs:
        if d.type != "yasa" or not d.number:
            continue
        m = re.match(r"^\s*(\d{1,3})\s*/\s*(\d{4})\s*$", d.number)
        if m:
            cands[f"{int(m.group(1))}/{m.group(2)}"].append(d)
    out = {}
    for num, ds in cands.items():
        ds.sort(key=lambda d: (d.duplicate_of is not None, "degisiklik" in extract.fold(d.title).replace("ğ", "g").replace("ş", "s").replace("ç", "c").replace("ı", "i"), d.source != "gov", d.id))
        out[num] = ds[0].id
    out.update(aliases)
    return out


def is_amendment(title: str) -> bool:
    t = extract.fold(title)
    return "değişiklik" in t or "degisiklik" in t


def is_parent_expected(d: Doc) -> bool:
    return d.type == "tuzuk" and not is_amendment(d.title)


# ---------------------------------------------------------------- hesap (Lean'in yaptığının aynısı)

def unresolved(xs: list[str], refs: list[tuple[str, str, int]]) -> list[tuple[str, str]]:
    return [(s, t) for (s, t, p) in refs if not (p < len(xs) and xs[p] == t)]


def order_faults(sections: list[tuple[str, int]]) -> list[tuple[str, int, int]]:
    """Lean'deki orderFaults'un aynısı; (key, ord, önceki en büyük ord) döndürür."""
    out = []
    prev = None
    for key, o in sections:
        if prev is None or prev < o:
            prev = o
        else:
            out.append((key, o, prev))
    return out


def repealed_refs(sections: list[tuple[str, str]], refs: list[tuple[str, str, int]]) -> list[tuple[str, str]]:
    out = []
    for s, t, p in refs:
        if p < len(sections) and sections[p][0] == t and sections[p][1] != "yururlukte":
            out.append((s, t))
    return out


# ---------------------------------------------------------------- ana akış

def run(args: argparse.Namespace) -> dict:
    root = Path(args.out).resolve()
    repo = Path(__file__).resolve().parents[1]
    fixes_dir = Path(args.fixes) if args.fixes else repo / "fixes"
    aliases: dict[str, str] = load_json(fixes_dir / "aliases.json", {})
    status_fix: dict[str, str] = load_json(fixes_dir / "status.json", {})
    ignore_list: list[dict] = load_json(fixes_dir / "ignore.json", [])
    ignore_keys = {(x["doc"], x["site"], x["target"]): x.get("reason", "") for x in ignore_list}

    input_path = Path(args.input)
    input_sha = hashlib.sha256(input_path.read_bytes()).hexdigest()
    manifest = load_json(Path(args.manifest), {}) if args.manifest else {}
    if manifest.get("sha256") and manifest["sha256"] != input_sha:
        raise SystemExit(f"sha256 uyuşmuyor: manifest {manifest['sha256']} != dosya {input_sha}")

    conn = open_input(input_path)
    meta = {r["key"]: r["value"] for r in conn.execute("SELECT key, value FROM meta")}
    all_docs = [Doc(r) for r in conn.execute("SELECT * FROM documents ORDER BY id")]
    index = sorted(d.id for d in all_docs)
    index_pos = {x: i for i, x in enumerate(index)}
    numbers = law_number_map(all_docs, aliases)

    types = tuple(t for t in (args.types.split(",") if args.types else TYPES))
    only = set(args.only.split(",")) if args.only else None

    skipped = Counter()
    scope: list[Doc] = []
    for d in all_docs:
        if d.type not in types or (only and d.id not in only):
            continue
        if d.text_status == "metadata":
            skipped["metin_yok"] += 1
            continue
        if d.duplicate_of:
            skipped["mukerrer_belge"] += 1
            continue
        scope.append(d)

    chunk_rows: dict[str, list[tuple[str, str | None, str]]] = defaultdict(list)
    ids = {d.id for d in scope}
    for r in conn.execute("SELECT doc_id, ord, kind, ref, text FROM chunks ORDER BY doc_id, ord"):
        if r["doc_id"] in ids:
            chunk_rows[r["doc_id"]].append((r["kind"], r["ref"], r["text"]))

    ignored: list[dict] = []
    for d in scope:
        p = extract.build_sections(chunk_rows.get(d.id, []))
        for sec in p.sections:
            fix = status_fix.get(f"{d.id}#{sec.key}")
            if fix:
                sec.status, sec.status_source = fix, "fixes"
        d.parsed = p
        keys = [s.key for s in p.sections]
        first = {}
        for i, k in enumerate(keys):
            first.setdefault(k, i)
        for r in p.refs:
            if (d.id, r.site, r.target) in ignore_keys:
                ignored.append({"doc": d.id, "site": r.site, "target": r.target, "reason": ignore_keys[(d.id, r.site, r.target)]})
                continue
            if r.kind == "internal":
                d.internal.append((r.site, r.target, first.get(r.target, len(keys))))
                d.ref_meta.append({"lean": "internal", "ref": r})
            else:
                target_id = numbers.get(r.target)
                if target_id == d.id:
                    continue  # kendi numarasıyla kendine atıf
                tgt = target_id or r.target
                d.external.append((r.site, tgt, index_pos.get(tgt, len(index))))
                d.ref_meta.append({"lean": "external", "ref": r, "resolved": target_id})
        if is_parent_expected(d):
            tgt = d.parent_law or ""
            d.parent.append(("baslik", tgt, index_pos.get(tgt, len(index))))

    # -------- Lean çıktısı
    gen = root / "Gen"
    if gen.exists():
        shutil.rmtree(gen)
    gen.mkdir(parents=True)
    (root / "KKTCLaw").mkdir(exist_ok=True)
    write_index(root / "KKTCLaw" / "Index.lean", index)

    shards = make_shards(scope)
    faults: list[dict] = []
    shard_list = []
    for name, docs in shards:
        lines = [
            f"-- {name}: tools/generate.py tarafından üretildi. Elle düzenlemeyin.",
            "import KKTCLaw.Basic",
            "import KKTCLaw.Index",
            "",
            "set_option maxRecDepth 16384",
            "set_option maxHeartbeats 0",
            "",
            "namespace KKTCLaw.Gen",
            "open KKTCLaw",
            "",
        ]
        for d in docs:
            faults.extend(emit_doc(d, index, lines, name))
        lines.append("end KKTCLaw.Gen\n")
        (gen / f"{name}.lean").write_text("\n".join(lines), encoding="utf-8")
        shard_list.append({"name": name, "file": f"Gen/{name}.lean", "docs": len(docs)})

    # -------- sonuçlar
    results = root / "results"
    results.mkdir(exist_ok=True)
    verdicts = report.load_verdicts(repo / "verifications")
    report.attach_verdicts(faults, verdicts)
    extras = {
        "duplicate_instrument": [{"doc": d.id, "kept": d.duplicate_of, "title": d.title} for d in all_docs if d.duplicate_of and d.type in types],
        "amended_after": [{"doc": d.id, "title": d.title, "amendments": d.amended_after} for d in scope if d.amended_after],
        "ocr_text": [{"doc": d.id, "title": d.title} for d in scope if d.text_method == "ocr"],
    }
    counts = report.counts(scope, faults, skipped, ignored, extras, len(index))
    source = {
        "input_sha256": input_sha,
        "input_file": input_path.name,
        "api_built_at": meta.get("built_at") or manifest.get("built_at"),
        "api_commit": meta.get("api_commit") or manifest.get("api_commit"),
        "generator_commit": os.environ.get("GITHUB_SHA") or git_commit(repo),
        "types": list(types),
        "only": sorted(only) if only else None,
        "shards": len(shard_list),
    }
    dump(results / "faults.json", faults)
    dump(results / "counts.json", counts)
    dump(results / "source.json", source)
    dump(results / "extras.json", extras)
    dump(results / "ignored.json", sorted(ignored, key=lambda x: (x["doc"], x["site"], x["target"])))
    dump(results / "precision.json", report.precision(faults))
    (results / "faults.md").write_text(report.markdown(faults, counts, source, extras), encoding="utf-8")
    (root / "build").mkdir(exist_ok=True)
    dump(root / "build" / "shards.json", shard_list)
    return counts


def dump(path: Path, data) -> None:
    path.write_text(json.dumps(data, ensure_ascii=False, indent=1, sort_keys=False) + "\n", encoding="utf-8")


def write_index(path: Path, index: list[str]) -> None:
    lines = ["/-! tools/generate.py tarafından üretildi. Elle düzenlemeyin.", "    Külliyattaki tüm belge kimlikleri, sıralı. -/", "namespace KKTCLaw", ""]
    parts = []
    for i in range(0, max(len(index), 1), INDEX_PART):
        pname = f"docIndexPart{i // INDEX_PART}"
        lines.append(f"def {pname} : List String :=\n  {lean_list([lean_str(x) for x in index[i:i + INDEX_PART]])}\n")
        parts.append(pname)
    lines.append(f"def docIndex : List String :=\n  {' ++ '.join(parts)}\n")
    lines.append("end KKTCLaw\n")
    path.write_text("\n".join(lines), encoding="utf-8")


def weight(d: Doc) -> int:
    return 20 + len(d.parsed.sections) + 3 * (len(d.internal) + len(d.external) + len(d.parent))


def make_shards(scope: list[Doc]) -> list[tuple[str, list[Doc]]]:
    out = []
    for t in TYPES:
        docs = sorted((d for d in scope if d.type == t), key=lambda d: d.id)
        cur: list[Doc] = []
        w = 0
        n = 0
        for d in docs:
            dw = weight(d)
            if cur and (w + dw > SHARD_BUDGET or len(cur) >= SHARD_MAX_DOCS):
                n += 1
                out.append((f"{t}-{n:03d}", cur))
                cur, w = [], 0
            cur.append(d)
            w += dw
        if cur:
            n += 1
            out.append((f"{t}-{n:03d}", cur))
    return out


def emit_doc(d: Doc, index: list[str], lines: list[str], shard: str) -> list[dict]:
    p = d.parsed
    name = ident(d.id)
    secs = [f"{{ key := {lean_str(s.key)}, ord := {s.ord}, status := .{s.status} }}" for s in p.sections]
    sec_expr = split_def(f"{name}_sections", "List Section", secs, lines)
    int_expr = split_def(f"{name}_internal", "List (String × String × Nat)", [ref_triple(r) for r in d.internal], lines)
    ext_expr = split_def(f"{name}_external", "List (String × String × Nat)", [ref_triple(r) for r in d.external], lines)
    par_expr = lean_list([ref_triple(r) for r in d.parent])
    lines.append(f"/-- {d.title.replace('-/', '- /')} -/")
    lines.append(
        f"def {name} : Instr :=\n  {{ id := {lean_str(d.id)},\n    sections := {sec_expr},\n"
        f"    internalRefs := {int_expr},\n    externalRefs := {ext_expr},\n    parentRefs := {par_expr} }}\n"
    )
    keys = [s.key for s in p.sections]
    sec_pairs = [(s.key, s.status) for s in p.sections]
    f_int = unresolved(keys, d.internal)
    f_ext = unresolved(index, d.external)
    f_par = unresolved(index, d.parent)
    f_ord = order_faults([(s.key, s.ord) for s in p.sections])
    f_rep = repealed_refs(sec_pairs, d.internal)
    thm = {
        "internal": f"{name}_internal_faults",
        "external": f"{name}_external_faults",
        "parent": f"{name}_parent_faults",
        "order": f"{name}_numbering",
        "repealed": f"{name}_repealed_refs",
    }
    lines.append(f"theorem {thm['internal']} : internalFaults {name} = {lean_list([pair(x) for x in f_int])} := by decide")
    lines.append(f"theorem {thm['external']} : externalFaults docIndex {name} = {lean_list([pair(x) for x in f_ext])} := by decide")
    if d.parent:
        lines.append(f"theorem {thm['parent']} : parentFaults docIndex {name} = {lean_list([pair(x) for x in f_par])} := by decide")
    lines.append(f"theorem {thm['order']} : orderFaults {name} = {lean_list([lean_str(x[0]) for x in f_ord])} := by decide")
    lines.append(f"theorem {thm['repealed']} : repealedRefs {name} = {lean_list([pair(x) for x in f_rep])} := by decide")
    lines.append("")
    return report.fault_records(d, f_int, f_ext, f_par, f_ord, f_rep, thm, shard)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--input", required=True)
    ap.add_argument("--manifest")
    ap.add_argument("--out", default=".")
    ap.add_argument("--fixes")
    ap.add_argument("--only")
    ap.add_argument("--types")
    args = ap.parse_args()
    counts = run(args)
    print(json.dumps(counts["totals"], ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
