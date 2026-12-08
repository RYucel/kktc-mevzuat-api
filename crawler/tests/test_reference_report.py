import importlib.util
import json
import sqlite3
from pathlib import Path

_spec = importlib.util.spec_from_file_location("reference_report", Path(__file__).parents[2] / "scripts" / "reference_report.py")
report = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(report)


def test_reference_report(tmp_path: Path) -> None:
    db = tmp_path / "k.db"
    conn = sqlite3.connect(db)
    conn.executescript(
        "CREATE TABLE documents(id TEXT, type TEXT, title TEXT);"
        "CREATE TABLE chunks(doc_id TEXT, ord INT, kind TEXT, ref TEXT, text TEXT);"
    )
    conn.executemany("INSERT INTO documents VALUES (?,?,?)", [("yasa-1-2000", "yasa", "A"), ("yasa-22-1992", "yasa", "İş")])
    rows = [
        ("yasa-1-2000", 1, "article", "Madde 1", "1. Bu Yasanın 3'üncü maddesi ve bu Yasanın 2’nci maddesi uygulanır."),
        ("yasa-1-2000", 2, "article", "Madde 2", "2. Bu Yasanın 9'uncu maddesi ile 22/1992 sayılı İş Yasası'nın 55. maddesi ve 22/1992 sayılı İş Yasası•n ı n 7. maddesi."),
        ("yasa-1-2000", 3, "article", "Madde 4", "4. 39/2001 sayılı Deneme Yasasının 4'üncü maddesi."),
        ("yasa-22-1992", 1, "article", "Madde 55", "55. Kıdem tazminatı."),
    ]
    conn.executemany("INSERT INTO chunks VALUES (?,?,?,?,?)", rows)
    conn.commit()
    out = tmp_path / "r.json"
    report.main(str(db), str(out))
    data = json.loads(out.read_text(encoding="utf-8"))
    assert [x["cites"] for x in data["internal_missing"]] == ["Madde 3"]  # 2 exists, 3 lies within 1..4
    assert [x["cites"] for x in data["internal_beyond"]] == ["Madde 9"]
    assert [x["cites"] for x in data["external_no_doc"]] == ["yasa-39-2001"]
    assert [x["cites"] for x in data["external_missing"]] == ["yasa-22-1992 Madde 7"]
