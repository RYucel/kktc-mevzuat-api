"""Body text of consolidated PDFs without their margin column.

The consolidated texts of mevzuat.gov.ct.tr (Merkezi Mevzuat Dairesi) print two
things in a left margin column beside the text: the numbers of the amending acts
("32.65/2026", "17(1).34/1989", "[2/2012]", "6.A.E.929/2019") and the article's
side heading ("İzin hakkı ve yıllık izinlerin düzenlenmesi"). `pdftotext -layout`
and pypdf put both on the same line as the text, so they land in the middle of
sentences ("haftada toplam 24 (yirmidört) İzni İle saatten fazla"), and every
page adds its header and footer ("Merkezi Mevzuat Dairesi", the site address and
telephone number). lean-kktc-law counted ~58,000 such intrusions in ~60,000
article chunks (18 Dec 2026).

Here the words come from `pdftotext -bbox`, with their positions:

* The body start is found per document: the most common x of a word that
  follows a word in the left part of the page across a gap (the article-number
  column). A document without such a column is left alone (None).
* On each line, words that end left of the body start are margin, unless the
  line has a word crossing the body start (a full-width line: a title, a table),
  or starts with "Madde" (a table-of-contents row), or the left word is an
  article number or paragraph mark.
* Amendment numbers are dropped from the text (returned with the margin lines).
  Side headings are kept: a short block beside the line where an article starts
  is written in front of that line, as `pdftotext -layout` had it
  ("Hizmet sınıfları 50. (1) ..."), but whole. Any other left block (a table's
  first column) goes back in front of its own row.
* Header and footer lines in the top and bottom bands are dropped.

`N/YYYY sayılı` references inside the text are body words and are never
touched (lean-kktc-law resolves cross-references from them).
"""
from __future__ import annotations

import collections
import html
import re
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import NamedTuple

GAP = 12.0  # points between a margin word and the body start
LEFT = 150.0  # margin words start left of this
TOP_BAND, BOTTOM_BAND = 60.0, 70.0

# An article number or paragraph mark: body, even when printed left of the body start.
ARTNUM = re.compile(r"^(\d{1,3}[A-ZÇĞİÖŞÜ]?\.|\(\d{1,2}\)|Geçici|GEÇİCİ|Ek|EK)$")
# Header, footer and page numbers of the Merkezi Mevzuat Dairesi PDFs.
PAGE_FURNITURE = re.compile(r"^(Merkezi Mevzuat Dairesi|https?://mevzuat\.gov\.ct\.tr/?|Tel:? ?227 ?17 ?01.*|\d{1,4})$")
# The footer lines themselves, page number included ("14 Merkezi Mevzuat
# Dairesi"). On letter-size pages they sit about 100 points above the bottom
# edge, outside BOTTOM_BAND (yasa-23-2016: y=692 of 792); these are dropped
# anywhere in the lowest quarter of the page.
FOOTER = re.compile(
    r"^((\d{1,4}\s+)?Merkezi Mevzuat Dairesi(\s+\d{1,4})?|https?://mevzuat\.gov\.ct\.tr/?|Tel:? ?227 ?17 ?01.*)$"
)
# An amending act's number in the margin: "32.65/2026", "17(1).34/1989",
# "[2/2012]", "6.A.E.929/2019", "R.G.12/2001". Only margin words are tested.
AMEND = re.compile(r"^\[?[0-9A-ZÇĞİÖŞÜ().,\-]*\d{1,4}/\d{4}[.,;)\]]*$")


class Word(NamedTuple):
    x0: float
    y0: float
    x1: float
    y1: float
    text: str


class Page(NamedTuple):
    width: float
    height: float
    words: list[Word]


class Split(NamedTuple):
    body_start: float | None
    pages: list[str]
    margin: list[str]


_PAGE = re.compile(r'<page width="([\d.]+)" height="([\d.]+)"')
_WORD = re.compile(r'xMin="([\d.]+)" yMin="([\d.]+)" xMax="([\d.]+)" yMax="([\d.]+)">(.*)</word>')


def pdf_words(pdf: bytes) -> list[Page]:
    """Words with their boxes (`pdftotext -bbox`); [] without poppler."""
    if not shutil.which("pdftotext"):
        return []
    with tempfile.TemporaryDirectory() as tmp:
        src = Path(tmp) / "input.pdf"
        src.write_bytes(pdf)
        try:
            out = subprocess.run(["pdftotext", "-enc", "UTF-8", "-bbox", str(src), "-"],
                                 check=True, capture_output=True, timeout=300).stdout.decode("utf-8", errors="replace")
        except Exception:  # pragma: no cover - depends on poppler
            return []
    pages: list[Page] = []
    for line in out.splitlines():
        m = _PAGE.search(line)
        if m:
            pages.append(Page(float(m[1]), float(m[2]), []))
            continue
        m = _WORD.search(line)
        if m and pages:
            pages[-1].words.append(Word(float(m[1]), float(m[2]), float(m[3]), float(m[4]), html.unescape(m[5])))
    return pages


def lines(words: list[Word]) -> list[list[Word]]:
    """Words grouped into lines (tops within 3 points), left to right."""
    rows: dict[float, list[Word]] = {}
    for w in sorted(words, key=lambda w: (w.y0, w.x0)):
        key = next((k for k in rows if abs(k - w.y0) < 3), w.y0)
        rows.setdefault(key, []).append(w)
    return [sorted(r) for _k, r in sorted(rows.items())]


def body_start(pages: list[Page]) -> float | None:
    """x where the body column starts, or None when there is no margin column."""
    starts: collections.Counter[int] = collections.Counter()
    nlines = 0
    for page in pages:
        for r in lines(page.words):
            nlines += 1
            for a, b in zip(r, r[1:]):
                if a.x0 < LEFT and b.x0 - a.x1 >= GAP and b.x0 >= LEFT:
                    starts[int(b.x0)] += 1
                    break
    total = sum(starts.values())
    if not starts or total < max(5, nlines * 0.03):
        return None
    # the leftmost frequent start: the article-number column, not the text column
    common = [x for x, n in starts.items() if n >= max(3, 0.05 * total)]
    return min(common) - 3 if common else None


def _page_text(page: Page, start: float | None, margin: list[str]) -> str:
    rows: list[tuple[float, list[Word], list[Word]]] = []
    for r in lines(page.words):
        text = " ".join(w.text for w in r).strip()
        if (r[0].y0 < TOP_BAND or r[0].y0 > page.height - BOTTOM_BAND) and PAGE_FURNITURE.match(text):
            continue
        if (r[0].y0 < TOP_BAND or r[0].y0 > page.height * 0.75) and FOOTER.match(text):
            continue
        keep, left = r, []
        if start is not None and not any(w.x0 < start - 2 < w.x1 for w in r):
            left = [w for w in r if w.x1 <= start]
            keep = [w for w in r if w.x0 >= start - 2]
            if left and re.match(r"^(Madde|MADDE)\b", left[0].text):
                left, keep = [], r  # a table-of-contents row
            else:
                for i, w in enumerate(left):
                    if ARTNUM.match(w.text):
                        keep, left = left[i:] + keep, left[:i]
                        break
        rows.append(((keep or r)[0].y0, left, keep))

    ys = [y for y, _l, k in rows if k]
    steps = sorted(b - a for a, b in zip(ys, ys[1:]) if b - a > 2)
    step = steps[len(steps) // 2] if steps else 12.0

    out: list[str] = []
    prev_y: float | None = None
    # [(index of the row's body line in out, or None and where it would go), heading words]
    block: list[tuple[int | None, int, list[str]]] = []
    block_y: float | None = None

    def flush() -> None:
        if not block:
            return
        first = next((k for k, _p, _w in block if k is not None), None)
        starts_article = first is not None and bool(ARTNUM.match(out[first].split(" ", 1)[0]))
        n_words = sum(len(w) for _k, _p, w in block)
        if starts_article and len(block) <= 6 and n_words <= 20:
            out[first] = " ".join(w for _k, _p, ws in block for w in ws) + " " + out[first]
            if first > 0 and out[first - 1] != "":
                out.insert(first, "")  # the article starts a paragraph
        else:
            # not a side heading (a table's first column): back in front of its row
            for k, pos, ws in reversed(block):
                if k is not None:
                    out[k] = " ".join(ws) + " " + out[k]
                else:
                    out.insert(pos, " ".join(ws))
        block.clear()

    for y, left, keep in rows:
        heading = [w.text for w in left if not AMEND.match(w.text)]
        if left:
            margin.append(" ".join(w.text for w in left))
        if block and block_y is not None and y - block_y > 1.5 * step:
            flush()
        if keep:
            if prev_y is not None and y - prev_y > 1.5 * step:
                out.append("")
            out.append(" ".join(w.text for w in keep))
            prev_y = y
        if heading:
            block.append((len(out) - 1 if keep else None, len(out), heading))
            block_y = y
    flush()
    return "\n".join(out)


def split_pages(pages: list[Page]) -> Split:
    start = body_start(pages)
    margin: list[str] = []
    texts = [_page_text(p, start, margin) for p in pages]
    return Split(start, texts, margin)


def split_pdf(pdf: bytes) -> Split:
    return split_pages(pdf_words(pdf))
