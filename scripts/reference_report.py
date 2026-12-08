"""Cross-reference report for the built database.

    python scripts/reference_report.py data/kktc.db [--json out.json]

Statutes cite their own articles ("bu Yasanın 15'inci maddesi") and other
laws ("51/1995 sayılı Belediyeler Yasasının 95'inci maddesi"). A citation
that does not resolve is either a fault in the text or, more often, an
article our split lost. Counts:
  - internal_missing: a statute cites its own article N, N lies within its
    article range, but no article N was split out (likely a lost article)
  - internal_beyond: N is past the statute's last article (mostly amending
    regulations citing the principal one; listed, not a fault by itself)
  - external_no_doc: "N/YYYY sayılı ... Yasası" cited, no such law here
  - external_missing: the cited law is here but has no article N
Prints totals and the most frequent cases; never fails the job.
Idea from lexifina/lean-us-law (reference faults), checked here without Lean.
"""

from __future__ import annotations

import json
import re
import sqlite3
import sys
from collections import Counter, defaultdict

# 15'inci, 15’nci, 15 inci, 15., 15 (no suffix)
ORD = r"(?:[ \t]*['’`´]?[ \t]*(?:[iıuü]?nc[iıuü]|c[iıuü])\b|\.)?"
INTERNAL = re.compile(
    r"\b[Bb]u[ \t]+(?:Yasa|Tüzü|Yönetmeli|Tebli|Kararname|Anayasa)\w*[ \t]+(\d{1,3})" + ORD + r"[ \t]*([A-Z])?[ \t]*[Mm]adde"
)
EXTERNAL = re.compile(
    r"\b(\d{1,3})/(\d{4})[ \t]+[Ss]ayılı[ \t]+(?:[^\n.;]{0,90}?)(?:Yasa|Kanun)[^\d\n]{0,12}?(\d{1,3})(?:\(\d+\))?" + ORD + r"[ \t]*([A-Z])?[ \t]*[Mm]adde"
)
REF = re.compile(r"Madde (\d+)([A-Z]?)")


def main(db_path: str, json_path: str | None = None) -> None:
    conn = sqlite3.connect(db_path)
    docs = {row[0]: row[1] for row in conn.execute("SELECT id, title FROM documents WHERE type IN ('yasa', 'tuzuk', 'anayasa')")}
    articles: dict[str, set[tuple[int, str]]] = defaultdict(set)
    texts: list[tuple[str, str, str]] = []
    for doc, ref, text in conn.execute(
        "SELECT c.doc_id, c.ref, c.text FROM chunks c JOIN documents d ON d.id = c.doc_id "
        "WHERE d.type IN ('yasa', 'tuzuk', 'anayasa') AND c.kind = 'article' ORDER BY c.doc_id, c.ord"
    ):
        m = REF.match(ref or "")
        if m:
            articles[doc].add((int(m.group(1)), m.group(2)))
        texts.append((doc, ref or "", text))

    found: dict[str, list[dict]] = defaultdict(list)
    counts: Counter = Counter()
    for doc, ref, text in texts:
        have = articles.get(doc)
        if not have:
            continue
        nums = {n for n, _ in have}
        for m in INTERNAL.finditer(text):
            n, suf = int(m.group(1)), m.group(2) or ""
            counts["internal"] += 1
            if (n, suf) in have or (not suf and n in nums):
                continue
            kind = "internal_missing" if n <= max(nums) else "internal_beyond"
            found[kind].append({"doc": doc, "cites": f"Madde {n}{suf}", "from": ref, "context": _ctx(text, m)})
        for m in EXTERNAL.finditer(text):
            target = f"yasa-{int(m.group(1))}-{m.group(2)}"
            n, suf = int(m.group(3)), m.group(4) or ""
            counts["external"] += 1
            if target == doc:
                continue
            if target not in docs:
                found["external_no_doc"].append({"doc": doc, "cites": target, "from": ref, "context": _ctx(text, m)})
                continue
            t_have = articles.get(target, set())
            if not t_have or (n, suf) in t_have or (not suf and n in {x for x, _ in t_have}):
                continue
            found["external_missing"].append({"doc": doc, "cites": f"{target} Madde {n}{suf}", "from": ref, "context": _ctx(text, m)})

    print(f"Atıflar: iç {counts['internal']}, dış {counts['external']}")
    for kind, label in (
        ("internal_missing", "iç atıf, madde aralıkta ama bölünmemiş (muhtemel kayıp madde)"),
        ("internal_beyond", "iç atıf, son maddeden sonra (çoğu değişiklik tüzüğü)"),
        ("external_no_doc", "dış atıf, yasa külliyatta yok"),
        ("external_missing", "dış atıf, yasa var ama madde yok"),
    ):
        items = found[kind]
        targets = Counter((x["doc"], x["cites"]) if kind.startswith("internal") else x["cites"] for x in items)
        print(f"\n{kind}: {len(items)} atıf, {len(targets)} ayrı hedef, {len({x['doc'] for x in items})} belge — {label}")
        for key, n in targets.most_common(8):
            name = f"{key[0]} → {key[1]}" if isinstance(key, tuple) else key
            print(f"  {n:3}× {name}")

    if json_path:
        with open(json_path, "w", encoding="utf-8") as fh:
            json.dump({"counts": dict(counts), **found}, fh, ensure_ascii=False, indent=1)


def _ctx(text: str, m: re.Match) -> str:
    return re.sub(r"\s+", " ", text[max(0, m.start() - 60) : m.end() + 30]).strip()


if __name__ == "__main__":
    args = sys.argv[1:]
    out = None
    if "--json" in args:
        i = args.index("--json")
        out = args[i + 1]
        del args[i : i + 2]
    main(args[0] if args else "data/kktc.db", out)
