"""Bilinen (tohumlanmış) hatalar içeren küçük bir lean-input.db.

    python tests/fixture.py build/fixture.db

Her hata türünden en az bir örnek vardır. EXPECTED, generator'ın bulması
gereken bulguların tam listesidir; CI hem Python tarafını hem de Lean
derlemesini bu fixture üzerinde çalıştırır.
"""

from __future__ import annotations

import sqlite3
import sys
from pathlib import Path

SCHEMA = """
CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE documents (id TEXT PRIMARY KEY, type TEXT NOT NULL, title TEXT NOT NULL, number TEXT, year INTEGER,
  date TEXT, source TEXT NOT NULL, source_url TEXT NOT NULL, pdf_url TEXT, text_status TEXT NOT NULL,
  text_method TEXT, consolidated_through TEXT, parent_law TEXT, duplicate_of TEXT, amended_after TEXT, checksum TEXT);
CREATE TABLE chunks (doc_id TEXT NOT NULL, ord INTEGER NOT NULL, kind TEXT NOT NULL, ref TEXT, text TEXT NOT NULL,
  PRIMARY KEY (doc_id, ord));
"""

LONG = " Bu fıkra, hükmün uygulanmasına ilişkin ayrıntıları düzenler ve ilgili makamların yetkilerini belirler." * 4

DOCS = [
    # id, type, title, number, text_status, parent_law, duplicate_of, text_method
    ("yasa-10-2000", "yasa", "Örnek Ana Yasa", "10/2000", "full", None, None, None),
    ("yasa-11-2001", "yasa", "İkinci Yasa", "11/2001", "full", None, None, "ocr"),
    ("yasa-12-2002", "yasa", "İkinci Yasa (kopya)", "12/2002", "full", None, "yasa-11-2001", None),
    ("yasa-13-2003", "yasa", "Metinsiz Yasa", "13/2003", "metadata", None, None, None),
    ("tuzuk-1-2010", "tuzuk", "Örnek Tüzük", "1/2010", "full", "yasa-10-2000", None, None),
    ("tuzuk-2-2011", "tuzuk", "Dayanaksız Tüzük", "2/2011", "full", None, None, None),
    ("tuzuk-3-2012", "tuzuk", "Örnek (Değişiklik) Tüzüğü", "3/2012", "full", None, None, None),
    ("anayasa-ornek", "anayasa", "Örnek Anayasa", None, "full", None, None, None),
]

CHUNKS = {
    "yasa-10-2000": [
        ("title", "Başlık", "ÖRNEK ANA YASA"),
        ("preamble", "Başlangıç", "Bu Yasanın 2'nci maddesi uyarınca ..." + LONG),
        ("article", "Madde 1", "Kısa İsim 1. Bu Yasa, Örnek Ana Yasa olarak isimlendirilir." + LONG),
        ("article", "Madde 2 (1/2)", "Tefsir 2. Bu Yasada metin başka türlü gerektirmedikçe ..." + LONG),
        ("article", "Madde 2 (2/2)", "devamı: bu Yasanın 3'üncü maddesine bakınız." + LONG),
        # tohum: madde 4 yok (internal_missing), madde 99 son maddeden sonra (internal_beyond)
        ("article", "Madde 3", "Uygulama 3. (1) Bu Yasanın 4'üncü maddesi saklıdır. (2) Bu Yasanın 99'uncu maddesi." + LONG),
        # tohum: mülga madde ve ona atıf
        ("article", "Madde 5", "Madde 5. (Mülga)"),
        ("article", "Madde 6", "Yetki 6. Bu Yasanın 5'inci maddesi kapsamındaki işler." + LONG),
        # tohum: dış atıf, korpusta var (11/2001) ve yok (77/1999)
        ("article", "Madde 7", "Atıflar 7. 11/2001 sayılı İkinci Yasanın 3'üncü maddesi ile 77/1999 sayılı Olmayan Yasanın 2'nci maddesi." + LONG),
        # tohum: mükerrer madde numarası
        ("article", "Madde 7", "Atıflar 7. İkinci kez numaralanmış madde." + LONG),
        ("article", "Madde 7A", "Ek 7A. Bu Yasanın 7A maddesi kendine atıf yapar." + LONG),
        # tohum: geriye giden numara
        ("article", "Madde 6B", "Ek 6B. Yanlış yere düşmüş madde." + LONG),
        ("annex", "Ek", "BİRİNCİ CETVEL (Bu Yasanın 1'inci maddesi)"),
    ],
    "yasa-11-2001": [
        ("article", "Madde 1", "Kısa İsim 1. Bu Yasa İkinci Yasa olarak isimlendirilir." + LONG),
        ("article", "Madde 2", "Kendi numarasıyla atıf: 11/2001 sayılı İkinci Yasanın 1'inci maddesi." + LONG),
        ("article", "Madde 3", "Hüküm 3." + LONG),
    ],
    "yasa-12-2002": [("article", "Madde 1", "Kopya." + LONG)],
    "tuzuk-1-2010": [
        ("article", "Madde 1", "Kısa İsim 1. Bu Tüzük Örnek Tüzük olarak isimlendirilir." + LONG),
        ("article", "Madde 2", "Bu Tüzüğün 1'inci maddesi ve 10/2000 sayılı Örnek Ana Yasanın 6'ncı maddesi." + LONG),
    ],
    "tuzuk-2-2011": [("article", "Madde 1", "Kısa İsim 1. Dayanaksız." + LONG), ("article", "Madde 2", "Hüküm 2." + LONG)],
    "tuzuk-3-2012": [("article", "Madde 1", "Kısa İsim 1. Değişiklik." + LONG), ("article", "Madde 2", "Esas Tüzüğün 3'üncü maddesi değiştirilir." + LONG)],
    "anayasa-ornek": [
        ("article", "Madde 1", "Devlet 1. Bu Anayasanın 2'nci maddesi." + LONG),
        ("article", "Madde 2", "Egemenlik 2. Anayasa Mahkemesi kararıyla iptal edilmiştir."),
        ("article", "Madde 3", "Hüküm 3." + LONG),
    ],
}

# (code, doc, site, target)
EXPECTED = sorted(
    [
        ("internal_missing", "yasa-10-2000", "body:3", "body:4"),
        ("internal_beyond", "yasa-10-2000", "body:3", "body:99"),
        ("ref_to_repealed", "yasa-10-2000", "body:6", "body:5"),
        ("external_no_doc", "yasa-10-2000", "body:7", "77/1999"),
        ("duplicate_section", "yasa-10-2000", "body:7", "body:7"),
        ("section_order", "yasa-10-2000", "body:6B", "body:6B"),
        ("parent_missing", "tuzuk-2-2011", "baslik", ""),
        ("ref_to_repealed", "anayasa-ornek", "body:1", "body:2"),
    ]
)


def build(path: Path) -> None:
    if path.exists():
        path.unlink()
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path)
    conn.executescript(SCHEMA)
    conn.executemany("INSERT INTO meta VALUES (?, ?)", [("built_at", "fixture"), ("api_commit", ""), ("schema_version", "1")])
    for doc_id, typ, title, number, status, parent, dup, method in DOCS:
        conn.execute(
            "INSERT INTO documents VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (doc_id, typ, title, number, None, None, "fixture", f"https://example.invalid/{doc_id}", None, status, method, None, parent, dup, None, None),
        )
    for doc_id, rows in CHUNKS.items():
        conn.executemany("INSERT INTO chunks VALUES (?,?,?,?,?)", [(doc_id, i, k, r, t) for i, (k, r, t) in enumerate(rows)])
    conn.commit()
    conn.close()


if __name__ == "__main__":
    build(Path(sys.argv[1] if len(sys.argv) > 1 else "build/fixture.db"))
