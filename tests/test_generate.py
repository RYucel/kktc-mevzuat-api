"""Generator testleri: tohumlanmış hataların tamamı bulunmalı, fazlası değil.

    python -m unittest discover -s tests -v
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
sys.path.insert(0, str(ROOT / "tests"))

import extract  # noqa: E402
import fixture  # noqa: E402
import generate  # noqa: E402


def run_fixture(out: Path) -> list[dict]:
    db = out / "fixture.db"
    fixture.build(db)
    generate.run(argparse.Namespace(input=str(db), manifest=None, out=str(out), fixes=str(out / "nofixes"), only=None, types=None))
    return json.loads((out / "results" / "faults.json").read_text(encoding="utf-8"))


class TestFixture(unittest.TestCase):
    def test_finds_exactly_the_seeded_faults(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            faults = run_fixture(Path(tmp))
            got = sorted((f["code"], f["doc"], f["site"], f["target"]) for f in faults)
            self.assertEqual(got, fixture.EXPECTED)

    def test_output_is_reproducible(self) -> None:
        digests = []
        for _ in range(2):
            with tempfile.TemporaryDirectory() as tmp:
                run_fixture(Path(tmp))
                h = hashlib.sha256()
                for p in sorted(Path(tmp).rglob("*")):
                    if p.is_file() and p.suffix in (".lean", ".json", ".md") and p.name != "source.json":
                        h.update(p.relative_to(tmp).as_posix().encode())
                        h.update(p.read_bytes())
                digests.append(h.hexdigest())
        self.assertEqual(digests[0], digests[1])

    def test_skips_metadata_and_duplicates(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            run_fixture(Path(tmp))
            counts = json.loads((Path(tmp) / "results" / "counts.json").read_text(encoding="utf-8"))
            self.assertEqual(counts["skipped"], {"metin_yok": 1, "mukerrer_belge": 1})
            self.assertEqual(counts["extras"]["duplicate_instrument"], 1)
            self.assertEqual(counts["extras"]["ocr_text"], 1)

    def test_fixes_are_applied(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)
            fixes = out / "fixes"
            fixes.mkdir()
            (fixes / "aliases.json").write_text(json.dumps({"77/1999": "yasa-10-2000"}), encoding="utf-8")
            (fixes / "status.json").write_text(json.dumps({"yasa-10-2000#body:5": "yururlukte"}), encoding="utf-8")
            (fixes / "ignore.json").write_text(json.dumps([{"doc": "yasa-10-2000", "site": "body:3", "target": "body:99", "reason": "test"}]), encoding="utf-8")
            db = out / "fixture.db"
            fixture.build(db)
            generate.run(argparse.Namespace(input=str(db), manifest=None, out=str(out), fixes=str(fixes), only=None, types=None))
            faults = json.loads((out / "results" / "faults.json").read_text(encoding="utf-8"))
            codes = {(f["code"], f["target"]) for f in faults}
            self.assertNotIn(("external_no_doc", "77/1999"), codes)
            self.assertNotIn(("ref_to_repealed", "body:5"), codes)
            self.assertNotIn(("internal_beyond", "body:99"), codes)
            ignored = json.loads((out / "results" / "ignored.json").read_text(encoding="utf-8"))
            self.assertEqual(len(ignored), 1)


class TestExtract(unittest.TestCase):
    def test_article_key(self) -> None:
        self.assertEqual(extract.article_key("Madde 30a (2/3)"), ("body:30A", 30, 2, 3))
        self.assertIsNone(extract.article_key("Başlangıç"))

    def test_status(self) -> None:
        self.assertEqual(extract.classify_status("Madde 5. (Mülga)"), "mulga")
        self.assertEqual(extract.classify_status("12. 5/2010 sayılı Yasa ile kaldırılmıştır."), "mulga")
        self.assertEqual(extract.classify_status("Madde 9. Anayasa Mahkemesinin 3/2001 sayılı kararıyla iptal edilmiştir."), "iptal")
        long = "Madde 4. " + "Bu maddenin (2)'nci fıkrası kaldırılmıştır ve yerine yeni hüküm konmuştur. " * 5
        self.assertEqual(extract.classify_status(long), "yururlukte")

    def test_refs(self) -> None:
        refs = extract.find_refs("body:1", "Bu Yasanın 15'inci maddesi ile 51/1995 sayılı Belediyeler Yasasının 95'inci maddesi.")
        self.assertEqual([(r.kind, r.target, r.number) for r in refs], [("internal", "body:15", 15), ("external", "51/1995", 95)])


if __name__ == "__main__":
    unittest.main()
