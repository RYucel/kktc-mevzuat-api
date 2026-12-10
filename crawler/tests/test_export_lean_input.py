from __future__ import annotations

import gzip
import hashlib
import importlib.util
import json
import sqlite3
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "export_lean_input.py"
spec = importlib.util.spec_from_file_location("export_lean_input", SCRIPT)
mod = importlib.util.module_from_spec(spec)
assert spec.loader
spec.loader.exec_module(mod)


def _db(path: Path) -> None:
    conn = sqlite3.connect(path)
    conn.executescript(
        """
        CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
        CREATE TABLE documents (id TEXT PRIMARY KEY, type TEXT, title TEXT, number TEXT, year INTEGER, date TEXT,
            source TEXT, source_url TEXT, pdf_url TEXT, text_status TEXT, checksum TEXT, extra_json TEXT);
        CREATE TABLE chunks (id INTEGER PRIMARY KEY, doc_id TEXT, ord INTEGER, kind TEXT, ref TEXT, text TEXT, chars INTEGER);
        """
    )
    conn.execute("INSERT INTO meta VALUES ('built_at', ?)", (json.dumps("2026-12-10T00:00:00Z"),))
    extra = json.dumps({"extraction": {"method": "ocr"}, "consolidation": {"through": "25/2026"}, "parent_law": "yasa-1-1998"})
    conn.executemany(
        "INSERT INTO documents VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
        [
            ("tuzuk-1-2020", "tuzuk", "Örnek Tüzük", "1/2020", 2020, None, "mahkemeler", "u", None, "full", "c1", extra),
            ("karar-x", "karar", "Karar", None, 2020, None, "mahkemeler", "u", None, "full", "c2", "{}"),
        ],
    )
    conn.executemany(
        "INSERT INTO chunks (doc_id, ord, kind, ref, text, chars) VALUES (?,?,?,?,?,?)",
        [("tuzuk-1-2020", 1, "article", "Madde 1", "Madde 1 metin", 13), ("karar-x", 0, "paragraph", "", "k", 1)],
    )
    conn.commit()
    conn.close()


def test_export_keeps_legislation_only_and_is_reproducible(tmp_path: Path) -> None:
    src = tmp_path / "kktc.db"
    _db(src)
    first = mod.export(src, tmp_path / "a")
    second = mod.export(src, tmp_path / "b")
    assert first["sha256"] == second["sha256"]
    assert first["documents"] == 1 and first["chunks"] == 1
    gz = tmp_path / "a" / "lean-input.db.gz"
    assert hashlib.sha256(gz.read_bytes()).hexdigest() == first["sha256"]
    plain = tmp_path / "plain.db"
    plain.write_bytes(gzip.decompress(gz.read_bytes()))
    conn = sqlite3.connect(plain)
    row = conn.execute("SELECT text_method, consolidated_through, parent_law FROM documents").fetchone()
    assert row == ("ocr", "25/2026", "yasa-1-1998")
    assert conn.execute("SELECT value FROM meta WHERE key='built_at'").fetchone()[0] == "2026-12-10T00:00:00Z"
