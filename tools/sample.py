"""Doğruluk ölçümü için örneklem kuyruğu (PRD FR-6).

    python tools/sample.py [--per-code 50] [--seed 20261210] [--out verifications/queue]

Her bulgu kodundan en fazla N bulguyu sabit bir tohumla seçer ve karar
verilmemiş olanları bir kuyruk dosyasına yazar. Bir ajan (ya da kişi)
her satır için kaynak metne bakar ve kararını
verifications/<ajan>-<tarih>.jsonl dosyasına şu biçimde ekler:

  {"fault_id": "...", "verdict": "gercek_hata|cikarici_hatasi|bolme_hatasi|ocr_hatasi|belirsiz",
   "agent": "ad", "model": "model-adı-sürüm", "date": "YYYY-MM-DD", "note": "alıntılı gerekçe"}

Farklı model ailesinden ikinci bir ajan aynı kuyruğu bağımsız işler.
Kararlar push edilince CI kesinlik tablosunu yeniden hesaplar.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import random
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--per-code", type=int, default=50)
    ap.add_argument("--seed", type=int, default=20261210)
    ap.add_argument("--out", default=str(ROOT / "verifications" / "queue"))
    ap.add_argument("--include-judged", action="store_true")
    args = ap.parse_args()

    faults = json.loads((ROOT / "results" / "faults.json").read_text(encoding="utf-8"))
    source = json.loads((ROOT / "results" / "source.json").read_text(encoding="utf-8"))
    by = defaultdict(list)
    for f in faults:
        if args.include_judged or not f.get("verdict"):
            by[f["code"]].append(f)
    rng = random.Random(args.seed)
    picked = []
    for code in sorted(by):
        fs = sorted(by[code], key=lambda f: f["id"])
        picked += rng.sample(fs, min(args.per_code, len(fs)))
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    path = out / f"queue-{dt.date.today().isoformat()}-{args.seed}.jsonl"
    with path.open("w", encoding="utf-8") as fh:
        for f in picked:
            row = {k: f.get(k) for k in ("id", "code", "doc", "title", "site", "target", "article", "snippet", "source_url", "text_method")}
            row["fault_id"] = row.pop("id")
            row["input_sha256"] = source["input_sha256"]
            fh.write(json.dumps(row, ensure_ascii=False) + "\n")
    print(f"{len(picked)} bulgu -> {path}")


if __name__ == "__main__":
    main()
