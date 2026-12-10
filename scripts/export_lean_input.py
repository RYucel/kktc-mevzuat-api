"""Lean input: the legislation part of kktc.db, for github.com/RYucel/lean-kktc-law.

    python scripts/export_lean_input.py data/kktc.db dist/lean-input

Writes two files:
  lean-input.db.gz   SQLite: documents (yasa, tuzuk, anayasa) and their chunks
  lean-input.json    manifest: built_at, source commit, counts, sha256 of the .gz

Court decisions, FTS tables and vectors are left out. The rows are written in
id / ord order and the gzip header carries no time stamp, so the same kktc.db
gives the same bytes. The Lean repository checks the sha256 before building.
Standard library only.
"""

from __future__ import annotations

import gzip
import hashlib
import json
import os
import sqlite3
import sys
from pathlib import Path

TYPES = ("yasa", "tuzuk", "anayasa")
SCHEMA_VERSION = 1

SCHEMA = """
CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE documents (
    id TEXT PRIMARY KEY,
    type TEXT NOT NULL,
    title TEXT NOT NULL,
    number TEXT,
    year INTEGER,
    date TEXT,
    source TEXT NOT NULL,
    source_url TEXT NOT NULL,
    pdf_url TEXT,
    text_status TEXT NOT NULL,
    text_method TEXT,
    consolidated_through TEXT,
    parent_law TEXT,
    duplicate_of TEXT,
    amended_after TEXT,
    checksum TEXT
);
CREATE TABLE chunks (
    doc_id TEXT NOT NULL,
    ord INTEGER NOT NULL,
    kind TEXT NOT NULL,
    ref TEXT,
    text TEXT NOT NULL,
    PRIMARY KEY (doc_id, ord)
);
"""


def _extra(raw: str | None) -> dict:
    try:
        return json.loads(raw) if raw else {}
    except ValueError:
        return {}


def export(db_path: Path, out_dir: Path) -> dict:
    out_dir.mkdir(parents=True, exist_ok=True)
    plain = out_dir / "lean-input.db"
    if plain.exists():
        plain.unlink()
    src = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    src.row_factory = sqlite3.Row
    dst = sqlite3.connect(plain)
    dst.executescript(SCHEMA)

    marks = ",".join("?" * len(TYPES))
    docs = []
    for row in src.execute(f"SELECT * FROM documents WHERE type IN ({marks}) ORDER BY id", TYPES):
        extra = _extra(row["extra_json"])
        amended = extra.get("amended_after")
        docs.append(
            (
                row["id"], row["type"], row["title"], row["number"], row["year"], row["date"],
                row["source"], row["source_url"], row["pdf_url"], row["text_status"],
                (extra.get("extraction") or {}).get("method"),
                (extra.get("consolidation") or {}).get("through"),
                extra.get("parent_law"),
                extra.get("duplicate_of"),
                json.dumps(amended, ensure_ascii=False) if amended else None,
                row["checksum"],
            )
        )
    dst.executemany(f"INSERT INTO documents VALUES ({','.join('?' * 16)})", docs)

    n_chunks = 0
    cur = src.execute(
        f"SELECT c.doc_id, c.ord, c.kind, c.ref, c.text FROM chunks c JOIN documents d ON d.id = c.doc_id "
        f"WHERE d.type IN ({marks}) ORDER BY c.doc_id, c.ord",
        TYPES,
    )
    while True:
        rows = cur.fetchmany(5000)
        if not rows:
            break
        dst.executemany("INSERT INTO chunks VALUES (?,?,?,?,?)", [tuple(r) for r in rows])
        n_chunks += len(rows)

    built_at = None
    try:
        built_at = src.execute("SELECT value FROM meta WHERE key = 'built_at'").fetchone()
        built_at = json.loads(built_at[0]) if built_at else None  # meta values are JSON
    except (sqlite3.Error, ValueError):
        pass
    commit = os.environ.get("GITHUB_SHA", "")
    meta = {"schema_version": str(SCHEMA_VERSION), "built_at": built_at or "", "api_commit": commit}
    dst.executemany("INSERT INTO meta VALUES (?, ?)", sorted(meta.items()))
    dst.commit()
    dst.execute("VACUUM")
    dst.close()
    src.close()

    gz = out_dir / "lean-input.db.gz"
    with open(plain, "rb") as fin, open(gz, "wb") as raw:
        # mtime=0 and no file name: identical input gives identical bytes
        with gzip.GzipFile(filename="", mode="wb", fileobj=raw, mtime=0, compresslevel=9) as fout:
            while block := fin.read(1 << 20):
                fout.write(block)
    plain.unlink()
    sha = hashlib.sha256(gz.read_bytes()).hexdigest()

    by_type: dict[str, int] = {}
    for d in docs:
        by_type[d[1]] = by_type.get(d[1], 0) + 1
    manifest = {
        "schema_version": SCHEMA_VERSION,
        "built_at": built_at,
        "api_commit": commit,
        "documents": len(docs),
        "documents_by_type": dict(sorted(by_type.items())),
        "chunks": n_chunks,
        "file": gz.name,
        "bytes": gz.stat().st_size,
        "sha256": sha,
    }
    (out_dir / "lean-input.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return manifest


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit(__doc__)
    print(json.dumps(export(Path(sys.argv[1]), Path(sys.argv[2])), ensure_ascii=False, indent=2))
