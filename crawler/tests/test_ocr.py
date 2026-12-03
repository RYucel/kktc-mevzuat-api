from __future__ import annotations

import json
from pathlib import Path

from kktc import ocr
from kktc.cli import _ocr_content
from kktc.textproc import chunk_document


OCRIA_PAGE = (
    "<page_header><page_number>158</page_number></page_header>\n\n"
    "Sayı: 58\n\n# YABANCILARIN ÇALIŞMA İZİNLERİ YASASI\n\n(Madde 23 Altında Yapılan Tüzük)\n\n"
    "**Kısa isim** 1. Bu Tüzük, Yabancıların Çalışma İzinleri Tüzüğü olarak isimlendirilir.\n\n"
    "**Tefsir** 2. Bu Tüzükte metin başka türlü gerektirmedikçe; \"Bakanlık\", Çalışma Bakanlığını anlatır.\n\n"
    "**Yürürlüğe giriş** 3. Bu Tüzük, Resmî Gazete'de yayımlandığı tarihten başlayarak yürürlüğe girer.\n"
)
TABLE_PAGE = (
    "# BİRİNCİ CETVEL\n<table><tr><th></th><th>İzin Türü</th><th>Harçlar (TL)</th></tr>"
    "<tr><td>1.</td><td>Süreli Çalışma İzni</td><td>500 &amp; KDV</td></tr></table>\n"
    "<page_footer>Resmî Gazete</page_footer>"
)


def _write(folder: Path, doc_id: str, pages: list[dict]) -> None:
    (folder / "full").mkdir(parents=True, exist_ok=True)
    rows = [{"doc_id": doc_id, "model": "llamaindex/OCRia-1", "finish_reason": "stop", **p} for p in pages]
    (folder / "full" / f"{doc_id.replace('/', '_')}.jsonl").write_text(
        "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows), encoding="utf-8"
    )


def test_markdown_to_text_drops_running_heads_and_keeps_tables() -> None:
    text = ocr.markdown_to_text(OCRIA_PAGE)
    assert "158" not in text
    assert text.startswith("Sayı: 58\n\nYABANCILARIN ÇALIŞMA İZİNLERİ YASASI")
    assert "Kısa isim 1. Bu Tüzük" in text

    table = ocr.markdown_to_text(TABLE_PAGE)
    assert "İzin Türü | Harçlar (TL)" in table
    assert "1. | Süreli Çalışma İzni | 500 & KDV" in table
    assert "Resmî Gazete" not in table and "<" not in table


def test_looping_page_is_cut_before_the_repetition() -> None:
    looped = "Madde 3. Gerçek metin.\n" + "tekrar eden satır\n" * 40
    text = ocr.page_text({"text": looped, "finish_reason": "length"})
    assert text.count("tekrar eden satır") == 2
    assert text.startswith("Madde 3. Gerçek metin.")


def test_load_joins_pages_in_order_and_counts_problems(tmp_path: Path) -> None:
    _write(
        tmp_path,
        "tuzuk-58-2015",
        [
            {"page": 2, "text": TABLE_PAGE},
            {"page": 1, "text": OCRIA_PAGE},
            {"page": 3, "text": "<figure/>"},
        ],
    )
    out = ocr.load(tmp_path)
    entry = out["tuzuk-58-2015"]
    assert entry["text"].index("YABANCILARIN") < entry["text"].index("BİRİNCİ CETVEL")
    assert entry["pages"] == 3 and entry["empty_pages"] == 1 and entry["looped_pages"] == 0
    assert entry["models"] == ["llamaindex/OCRia-1"]

    # The article splitter finds the article in OCR text, as in the real build.
    arts = [c for c in chunk_document(entry["text"], "tuzuk") if c.kind == "article"]
    assert arts, "OCR text should yield at least one article"


def test_ocr_text_is_used_and_recorded_for_a_document_without_text(tmp_path: Path) -> None:
    _write(tmp_path, "tuzuk-58-2015", [{"page": 1, "text": OCRIA_PAGE}])
    texts = ocr.load(tmp_path)
    doc = {"_id": "tuzuk-58-2015", "type": "tuzuk"}
    content = _ocr_content(doc, texts)
    assert "Yabancıların Çalışma İzinleri Tüzüğü" in content
    assert doc["extra"]["extraction"]["method"] == "ocr"
    assert _ocr_content({"_id": "yasa-1-2000"}, texts) == ""


def test_load_without_folder_is_empty(tmp_path: Path) -> None:
    assert ocr.load(tmp_path / "missing") == {}


def _articles(text: str, doc_type: str = "tuzuk") -> list[str]:
    return [c.ref for c in chunk_document(text, doc_type) if c.kind == "article"]


def test_margin_references_in_a_two_column_layout() -> None:
    # Resmî Gazete margin: heading and number in one cell, references beside the text
    text = (
        "Bakanlar Kurulu aşağıdaki Tüzüğü yapar.\n\n"
        "Kısa İsim | 1.\n\n"
        "R.G. 95 31.07.1996 EK III A.E 807 | Bu Tüzük, Deneme (Değişiklik) Tüzüğü olarak isimlendirilir.\n\n"
        "R.G.129 3.12.1998 EK III A.E 705 | R.G. 125 28.07.2005 EK III A.E 408\n\n"
        "Tefsir | 2.\n\n"
        "Bu Tüzükte metin başka türlü gerektirmedikçe; “Bakanlık” Maliye Bakanlığını anlatır.\n\n"
        "Yürürlüğe Giriş | 3. Bu Tüzük, Resmî Gazete’de yayımlandığı tarihte yürürlüğe girer.\n"
    )
    out = ocr.normalize_margins(text)
    assert "R.G" not in out and "A.E" not in out and "EK III" not in out
    assert "Kısa İsim | 1. Bu Tüzük, Deneme" in out
    assert [r.split()[1] for r in _articles(out)] == ["1", "2", "3"]


def test_margin_references_run_into_the_line() -> None:
    text = (
        "Kısa İsim 22.2.2010 RG.32 EK III A.E 121 1.Bu Tüzük, Balıkçı Gemileri (Değişiklik) Tüzüğü olarak isimlendirilir.\n"
        "Tefsir 2- Bu Tüzükte metin başka türlü gerektirmedikçe; “Bakanlık” Tarım Bakanlığını anlatır.\n"
        "Yürürlüğe Giriş 3- Bu Tüzük yayımı tarihinden başlayarak yürürlüğe girer.\n"
    )
    out = ocr.normalize_margins(text)
    assert out.startswith("Kısa İsim 1. Bu Tüzük, Balıkçı")
    assert [r.split()[1] for r in _articles(out)] == ["1", "2", "3"]


def test_margin_normalizer_leaves_prose_dates_and_tables_alone() -> None:
    text = "Bu Tüzük 17.10.1957 tarihinden başlayarak uygulanır.\nCAC 40 | Fransa\nIBEX 35 | İspanya"
    assert ocr.normalize_margins(text) == text


def test_stray_ve_from_a_reference_stack_is_dropped() -> None:
    text = (
        "Kısa İsim | 1. Bu Tüzük, 2014 Gönyeli Belediyesi Kesimhane (Değişiklik) Tüzüğü olarak isimlendirilir.\n\n"
        "R.G\n\n5.3.1997.\n\nEK III\n\nA.E 160\n\nVe\n\n4.8.2003\n\nEK III\n\nA.E 531\n\n"
        "Esas Tüzüğün 2. Esas Tüzük, 20’inci maddesi değiştirilir.\n"
    )
    out = ocr.normalize_margins(text)
    assert "Ve" not in out.split()
    assert "isimlendirilir.\n\nEsas Tüzüğün" in out


def test_number_in_a_cell_of_its_own() -> None:
    text = (
        "Kısa İsmi | 1- | Bu Tüzük “Kat Mülkiyeti” Tüzüğü olarak isimlendirilir.\n\n"
        "Kapsamı | 2- | Bu Tüzük aşağıdaki konuları kapsar.\n\n"
        "Tefsir | 3- | Bu Tüzükte metin başka türlü gerekmedikçe; “Bakanlık” Bayındırlık Bakanlığını anlatır.\n"
    )
    out = ocr.normalize_margins(text)
    assert out.startswith("Kısa İsmi | 1. Bu Tüzük")
    assert [r.split()[1] for r in _articles(out)] == ["1", "2", "3"]


def test_margin_leftovers_in_the_heading_cell() -> None:
    text = (
        "Kısa isim 2,2,2001 Ve | 1. Bu Tüzük, 2013 Değirmenlik Belediyesi İhale (Değişiklik) Tüzüğü olarak isimlendirilir.\n\n"
        "Kısa İsim R.G. | 1. Bu Tüzük, Deneme Tüzüğü olarak isimlendirilir.\n\n"
        "Esas Tüzüğün 4. | “Genel Kurul’un Oluşumu | 10. Genel Kurul en yüksek karar organıdır.\n\n"
        "Kısa İsim ı. Bu Tüzük, Tapu Tüzüğü olarak isimlendirilir.\n"
    )
    out = ocr.normalize_margins(text).split("\n\n")
    assert out[0].startswith("Kısa isim | 1. Bu Tüzük, 2013")
    assert out[1].startswith(("Kısa İsim | 1. Bu Tüzük, Deneme", "Kısa İsim 1. Bu Tüzük, Deneme"))
    assert out[2].startswith("Esas Tüzüğün 4. “Genel Kurul’un Oluşumu | 10. Genel")
    assert out[3].startswith("Kısa İsim 1. Bu Tüzük, Tapu")


# OCR tüzük that had no articles at all (69 in D1, 3 Dec 2026); one layout each.


def test_emphasised_heading() -> None:
    # tuzuk-640-2013
    text = ocr.markdown_to_text(
        "*Kısa isim* 1. Bu Tüzük, Yerel İşgücü İstihdamının Desteklenmesi Tüzüğü olarak isimlendirilir.\n\n"
        "*Tefsir* 2. Bu Tüzükte metin başka türlü gerektirmedikçe;\n*\"Bakan\"*, Çalışma İşlerinden sorumlu Bakanı anlatır.\n\n"
        "*Yürürlüğe Giriş* 3. Bu Tüzük, Resmi Gazete'de yayımlandığı tarihten başlayarak yürürlüğe girer.\n"
    )
    assert "*" not in text
    assert [r.split()[1] for r in _articles(ocr.normalize_margins(text))] == ["1", "2", "3"]


def test_lone_footnote_star_stays() -> None:
    assert ocr.markdown_to_text("Madde 5* ve 6* değiştirilmiştir.") == "Madde 5* ve 6* değiştirilmiştir."


def test_number_cell_without_full_stop_and_stacked_headings() -> None:
    # tuzuk-174-2006
    text = (
        "Kısa İsim | 1 | Bu Tüzük, Yelken, Motor ve Kürek Federasyonu Geçici Kuruluş Tüzüğü olarak isimlendirilir.\n\n"
        "Tefsir | 2 | Bu Tüzükte metin başka türlü gerektirmedikçe; \"Federasyon\", KKTC Yelken Federasyonu'nu anlatır.\n\n"
        "Başkanlığın\nBoşalması\n3\nBaşkanın görev süresi tamamlanmadan görevden ayrılması halinde Genel Sekreter Başkanlık eder.\n\n"
        "Yürürlüğe Giriş | 4 | Bu Tüzük, Resmi Gazete'de yayınlandığı tarihten başlayarak yürürlüğe girer.\n"
    )
    assert [r.split()[1] for r in _articles(ocr.normalize_margins(text))] == ["1", "2", "3", "4"]


def test_number_cell_in_a_table_of_figures_is_not_an_article() -> None:
    assert ocr.normalize_margins("Ekmek | 1 | 50 TL") == "Ekmek | 1 | 50 TL"


def test_spaced_full_stop_and_number_without_one() -> None:
    # tuzuk-482-2005, tuzuk-22-2008
    text = (
        "Kısa İsim | 1. Bu Tüzük, Sosyal Yardımlar (Değişiklik) Tüzüğü olarak isimlendirilir ve Esas Tüzük ile birlikte okunur.\n\n"
        "Esas Tüzüğün 5. maddesinin Değiştirilmesi.\n2 . (1) Esas Tüzük, 5 inci maddesinin (g) bendi kaldırılmak suretiyle değiştirilir.\n\n"
        "Esas Tüzüğün 12'nci Maddesinin Değiştirilmesi\n\n3 Esas Tüzük, 12'nci maddesi kaldırılmak ve yerine yeni madde konmak suretiyle değiştirilir.\n\n"
        "Yürürlüğe 4 . Bu Tüzük, Resmi Gazete'de yayımlandığı tarihten başlayarak yürürlüğe girer.\n"
    )
    assert [r.split()[1] for r in _articles(ocr.normalize_margins(text))] == ["1", "2", "3", "4"]


def test_amending_heading_with_digits_and_number_on_its_own_line() -> None:
    # tuzuk-847-2009 (article 1 lost by the OCR), tuzuk-6-2020
    text = (
        "Aşağıdaki Tüzüğü yapar.\n\nMadde 4 ve 10 Altında Tüzük\n\n"
        "Esas Tüzüğün 89. maddesinin Değiştirilmesi | 2. Esas Tüzük, 89'uncu maddesinin (1)'inci fıkrası kaldırılmak suretiyle değiştirilir.\n\n"
        "Esas Tüzüğün 16'ncı Maddesinin Değiştirilmesi | 3.\n\n(1) Esas Tüzük, 16'ncı maddesinin (2)'nci fıkrası kaldırılmak suretiyle değiştirilir.\n\n"
        "Yürürlüğe Giriş | 4. Bu Tüzük, 1 Ocak, 2010 tarihinden başlayarak yürürlüğe girer.\n"
    )
    out = ocr.normalize_margins(text)
    assert "| 3. (1) Esas" in out
    assert [r.split()[1] for r in _articles(out)] == ["2", "3", "4"]


def test_paren_numbered_articles() -> None:
    # tuzuk-42-2011 ("| 1)"), tuzuk-36-2009 ("Kısa İsim 1)"), tuzuk-177-2011 ("Kısa İsim : 1:")
    for kisa in ("Kısa İsim | 1) Bu Tüzük", "Kısa İsim 1) Bu Tüzük", "Kısa İsim : 1: Bu tüzük"):
        text = (
            f"{kisa} “Deneme Belediyesi Döner Sermaye İşletmeleri Tüzüğü” olarak adlandırılır.\n"
            "Tefsir | 2) Bu Tüzükte, metin başka türlü gerektirmedikçe, “Meclis”, Belediye Meclisini anlatır.\n"
            "Amaç | 3) Bu Tüzük, Döner Sermaye İşletmelerinin esaslarını düzenler:\n"
            "1) birinci liste öğesi burada yazılıdır.\n"
            "Yürürlüğe Giriş: 4:Bu Tüzük, Resmi Gazetede yayımlandığı tarihten başlayarak yürürlüğe girer.\n"
        )
        assert [r.split()[1] for r in _articles(ocr.normalize_margins(text))] == ["1", "2", "3", "4"], kisa


def test_paren_numbers_elsewhere_stay_list_items() -> None:
    text = "Kısa İsim 1. Bu Tüzük, Deneme Tüzüğü olarak isimlendirilir.\n1) Genel Kurul.\n2) Yönetim Kurulu"
    assert "1) Genel Kurul." in ocr.normalize_margins(text)
