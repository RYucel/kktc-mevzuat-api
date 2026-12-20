"""Margin column of the Merkezi Mevzuat Dairesi PDFs (extractor 4, kktc/margin.py).

The pages are built by hand in the layout of the consolidated PDFs on
mevzuat.gov.ct.tr: amendment numbers and side headings at x≈71, article
numbers at x≈161, paragraph marks at x≈193 and the text at x≈220, the page
number at the top and "Merkezi Mevzuat Dairesi / https://mevzuat.gov.ct.tr/"
at the foot. pdftotext is not needed (CI has no poppler).
"""
from __future__ import annotations

from kktc.margin import Page, Word, body_start, split_pages

H = 842.0


def row(y: float, *cells: tuple[float, str]) -> list[Word]:
    """Words of one line: each cell is (x, text), split at spaces, 5 points a letter."""
    out: list[Word] = []
    for x, text in cells:
        for part in text.split():
            out.append(Word(x, y, x + 5 * len(part), y + 10, part))
            x += 5 * len(part) + 3
    return out


def page(*rows: list[Word]) -> Page:
    return Page(595.0, H, [w for r in rows for w in r])


def kg_page() -> Page:
    """Kamu Görevlileri Yasası m.105-106 in the PDF layout."""
    return page(
        row(30, (290, "12")),
        row(100, (161, "105."), (193, "(1)"), (220, "Kamu görevlisi yıllık izin hakkını")),
        row(114, (71, "32.65/2026"), (220, "kullanırken ücretini alır.")),
        row(140, (71, "İzin hakkı ve"), (161, "106."), (193, "(1)"), (220, "Yıllık izin süresi bir yılda en")),
        row(154, (71, "yıllık izinlerin"), (220, "az on beş iş günüdür.")),
        row(168, (71, "düzenlenmesi"), (193, "(2)"), (220, "41/2015 sayılı Yasa uyarınca izin")),
        row(182, (71, "17(1).34/1989"), (220, "verilir.")),
        row(196, (71, "[2/2012]"), (193, "(3)"), (220, "Bu madde uyarınca verilen izin")),
        row(210, (71, "6.A.E.929/2019"), (220, "ertelenebilir.")),
        row(800, (71, "Merkezi Mevzuat Dairesi")),
        row(812, (71, "https://mevzuat.gov.ct.tr/")),
    )


def test_body_start_is_the_article_number_column() -> None:
    # over a few pages the article numbers at x=161 are frequent enough
    start = body_start([kg_page()] * 3)
    assert start is not None and 150 < start < 161


def test_amendment_numbers_and_furniture_leave_the_text() -> None:
    split = split_pages([kg_page()] * 3)
    text = split.pages[0]
    for noise in ("32.65/2026", "17(1).34/1989", "[2/2012]", "6.A.E.929/2019", "Merkezi Mevzuat", "https://"):
        assert noise not in text, noise
    assert not text.startswith("12")
    # the margin is kept on the side for inspection
    assert "32.65/2026" in split.margin and "[2/2012]" in split.margin


def test_real_references_stay() -> None:
    text = split_pages([kg_page()] * 3).pages[0]
    assert "(2) 41/2015 sayılı Yasa uyarınca izin" in text


def test_side_heading_goes_in_front_of_its_article() -> None:
    lines = split_pages([kg_page()] * 3).pages[0].split("\n")
    i = lines.index("İzin hakkı ve yıllık izinlerin düzenlenmesi 106. (1) Yıllık izin süresi bir yılda en")
    assert lines[i - 1] == ""  # the article starts a paragraph
    assert lines[i + 1] == "az on beş iş günüdür."
    assert lines[0] == "105. (1) Kamu görevlisi yıllık izin hakkını"


def test_table_of_contents_row_is_kept_whole() -> None:
    p = page(
        row(100, (71, "Madde 51."), (220, "Görev yerinin değiştirilmesi")),
        *[row(120 + 14 * i, (71, f"{i + 2}.{i + 10}/2001"), (220, f"metin satırı {i}")) for i in range(6)],
    )
    text = split_pages([p]).pages[0]
    assert text.split("\n")[0] == "Madde 51. Görev yerinin değiştirilmesi"


def test_article_number_left_of_the_column_goes_to_the_body() -> None:
    p = page(
        *[row(100 + 14 * i, (71, f"{i + 2}.{i + 10}/2001"), (161, f"{i + 1}."), (220, f"metin {i}")) for i in range(6)],
        row(200, (71, "Geçici"), (100, "7."), (220, "Geçici madde metni")),
    )
    text = split_pages([p]).pages[0]
    assert "Geçici 7. Geçici madde metni" in text.split("\n")


def test_table_first_column_goes_back_to_its_rows() -> None:
    """A long left block beside lines that do not start an article is a table column."""
    amend = [row(60 + 14 * i, (71, f"{i + 2}.{i + 10}/2001"), (161, f"{i + 1}."), (220, "metin")) for i in range(5)]
    table = [row(300 + 14 * i, (71, f"E{100 + i} renklendirici madde"), (220, f"{i * 5} mg/kg")) for i in range(8)]
    text = split_pages([page(*amend, *table)]).pages[0]
    lines = text.split("\n")
    for i in range(8):
        assert f"E{100 + i} renklendirici madde {i * 5} mg/kg" in lines


def test_no_margin_column_gives_none() -> None:
    p = page(*[row(100 + 14 * i, (72, f"Satır {i} sol kenardan başlayan düz metin")) for i in range(30)])
    split = split_pages([p])
    assert split.body_start is None
    assert split.pages[0].split("\n")[0] == "Satır 0 sol kenardan başlayan düz metin"


def test_footer_with_page_number_on_a_letter_page() -> None:
    """yasa-23-2016: the footer sits at y=692 of 792, above BOTTOM_BAND, as "14 Merkezi Mevzuat Dairesi"."""
    rows = [row(60 + 14 * i, (71, f"{i + 2}.{i + 10}/2001"), (161, f"{i + 1}."), (220, f"metin {i}")) for i in range(6)]
    p = Page(612.0, 792.0, [w for r in rows for w in r]
             + row(691.6, (312.8, "14 Merkezi Mevzuat Dairesi"))
             + row(701.3, (450.3, "https://mevzuat.gov.ct.tr/"))
             + row(711.6, (487.3, "Tel: 227 17 01")))
    text = split_pages([p] * 3).pages[0]
    assert "Merkezi Mevzuat" not in text and "https://" not in text and "Tel:" not in text
    assert "6. metin 5" in text
