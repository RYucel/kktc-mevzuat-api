"""OCR texts for the scanned PDFs that have no text layer (``text_status = metadata``).

The PDFs are read on Kaggle (MoganOCR-TR-1.5 first, then OCRia-1) and written to
the private Hugging Face dataset ``stevevaius/kktc-mevzuat-ocr`` as one
``full/<doc_id>.jsonl`` per document, one JSON line per page::

    {"doc_id": "tuzuk-58-2015", "page": 1, "text": "<markdown>", "finish_reason": "stop",
     "model": "llamaindex/OCRia-1", ...}

``fetch`` mirrors those files into ``data/ocr``; ``load`` turns them into plain text
per document. The build uses an OCR text only for a document that has no text of
its own, and records the origin in ``extra.extraction`` (``method = "ocr"``).
"""

from __future__ import annotations

import html
import json
import logging
import re
from pathlib import Path
from typing import Any, Optional

from .config import DATA_DIR

log = logging.getLogger(__name__)

OCR_DIR = DATA_DIR / "ocr"
OCR_REPO = "stevevaius/kktc-mevzuat-ocr"

# Running heads, page numbers and pictures are not part of the statute.
_DROP_BLOCKS = re.compile(
    r"<(page_header|page_footer|header|footer|figure)\b[^>]*>.*?</\1>|<figure\s*/>|<page_number\b[^>]*>.*?</page_number>",
    re.S | re.I,
)
_CELL_END = re.compile(r"</t[dh]>", re.I)
_ROW_END = re.compile(r"</tr>", re.I)
_TAG = re.compile(r"<[^>]+>")
_HEADING = re.compile(r"^[ \t]{0,3}#{1,6}[ \t]*", re.M)
_FENCE = re.compile(r"^[ \t]*```[a-z]*[ \t]*$", re.M | re.I)
_BLANKS = re.compile(r"\n{3,}")
_SPACES = re.compile(r"[ \t]+")
# *emphasis* around a heading or a quoted term; a lone footnote star ("5*") stays.
_EMPHASIS = re.compile(r"(?<![\w*])\*(?=[^\s*])([^*\n]{1,120}?)(?<=[^\s*])\*(?![\w*])")


def markdown_to_text(markdown: str) -> str:
    """Model markdown -> plain text: keep the words, table cells and line breaks."""
    text = _FENCE.sub("", markdown or "")
    text = _DROP_BLOCKS.sub("\n", text)
    text = _CELL_END.sub(" | ", text)
    text = _ROW_END.sub("\n", text)
    text = _TAG.sub(" ", text)
    text = _HEADING.sub("", text)
    text = text.replace("**", "").replace("__", "")
    # "*Kısa isim* 1. Bu Tüzük": the article went unseen (3 Dec 2026, tuzuk-640-2013)
    text = _EMPHASIS.sub(r"\1", text)
    text = html.unescape(text)
    lines = [_SPACES.sub(" ", line).strip(" |") for line in text.splitlines()]
    return _BLANKS.sub("\n\n", "\n".join(lines)).strip()


def _cut_loop(text: str, max_repeats: int = 2) -> str:
    """A page that hit the token limit repeats itself; keep the text before the loop."""
    seen: dict[str, int] = {}
    kept = []
    for line in text.splitlines():
        key = line.strip()
        if key:
            seen[key] = seen.get(key, 0) + 1
            if seen[key] > max_repeats:
                break
        kept.append(line)
    return "\n".join(kept).strip()


# --- Resmî Gazete margin notes (see normalize_margins) ---
_UP = "A-ZÇĞİÖŞÜ"
# A number that starts an article ("1. Bu Tüzük", "2- Esas Tüzük", "3.(1)") is never part of a reference.
_ART_AHEAD = rf"(?![.\-][ \t]*[{_UP}\"“(]|\.\()"
# Gazette references printed in the margin beside an article.
_REF = (
    rf"(?:R\.?[ \t]?G\.?(?:[ \t]?\d{{1,4}}(?![\d.]){_ART_AHEAD})?"
    rf"|E\.?[ \t]?[Kk]\.?[ \t]?(?:III|111|lll|Ill)"
    rf"|A\.?[ \t]?E\.?[ \t]?\d{{1,5}}(?!\d){_ART_AHEAD}"
    rf"|M\.M\.[ \t]?Cilt[ \t]?\d+[ \t]?Sayfa[ \t]?\d+(?!\d)"
    rf"|S\.L\.[ \t]?Vol\.?[ \t]?[IVX]+[ \t]?S\.?[ \t]?\d+"
    rf"|\d{{1,2}}[./]\d{{1,2}}[./]\d{{2,4}}\.?)"
)
_SEP = r"[ \t,;|]*"
_REF_RUN = re.compile(rf"(?<![\w/.]){_REF}(?:{_SEP}{_REF})+(?![\w/])")
_REF_BEFORE_ARTICLE = re.compile(rf"(?<![\w/.])(?:{_REF}{_SEP})+(?=\d{{1,3}}[A-Z]?(?!\d)[ \t]*[.\-][ \t]*[A-ZÇĞİÖŞÜ\"“(])")
_REF_TOKEN = re.compile(rf"(?<![\w/.]){_REF}(?![\w/])")
_ART_NUM_END = re.compile(r"^(?!\d)[^\n]{0,70}[a-zçğıöşü]{3}[ \t]*(?:\|[ \t]*)?\d{1,3}[A-Z]?\.$")


_SPACED_DOT = re.compile(r"(?<![\w./])(\d{1,3}[A-Z]?)[ \t]+\.(?=[ \t]+[A-ZÇĞİÖŞÜ(“\"])")
_NO_DOT_ARTICLE = re.compile(
    r"^((?:[^\n|]{0,60}\|[ \t]*)?)(\d{1,3}[A-Z]?)[ \t]+(?=(?:Esas|Bu)[ \t]+(?:Tüzük|Tebliğ|Yasa|Yönetmelik|Kararname)\b)"
)
# A number alone on its line between a stacked heading and the article text:
# "Başkanlığın\nBoşalması\n8\nBaşkanın görev süresi ..." (tuzuk-174-2006).
_LONE_NUM = re.compile(r"\d{1,3}[A-Z]?")
_STACKED_HEADING = re.compile(r"[A-ZÇĞİÖŞÜa-zçğıöşü][^\n.:;,]{0,40}")


_PAREN_STYLE = re.compile(r"(?m)^[ \t]*Kısa[ \t]+[İI]s[iı]m\w*[ \t]*[|:]?[ \t]*1[ \t]*[):][ \t]*Bu[ \t]", re.I)
_PAREN_ARTICLE = re.compile(
    r"(?m)^(?:(?P<head>[A-ZÇĞİÖŞÜ][^\n|:\d]{0,80}?)[ \t]*[|:]?[ \t]*)?(?P<num>\d{1,3})[ \t]*[):][ \t]*(?=[A-ZÇĞİÖŞÜa-zçğıöşü(“\"])"
)


def _paren_article(m: re.Match) -> str:
    head = (m.group("head") or "").strip()
    return f"{head} | {m.group('num')}. " if head else f"{m.group('num')}. "


def _margin_only(line: str) -> bool:
    if not _REF_TOKEN.search(line):
        return False
    rest = _REF_TOKEN.sub("", line)
    return len(re.sub(r"[\s|.,;:\-–]+|\b(?:Ve|ve)\b", "", rest)) <= 2


_REF_WORD = re.compile(r"[A-Z.]*\.[A-Z.]*[:.,]?\d*|E[Kk]:?|III?|Ve|VE")
_NUM_CELL = re.compile(r"(\d{1,3}[A-Z]?)[ \t]*[.\-–]")
_NUM_START = re.compile(r"\d{1,3}[A-Z]?[ \t]*[.\-–](?:[ \t]|$)")
# "Kısa İsim | 1 | Bu Tüzük": the number without its full stop (tuzuk-174-2006);
# only before article text, not in a table of figures ("| 1 | 50 TL |").
_BARE_NUM_CELL = re.compile(r"(\d{1,3}[A-Z]?)")
_ARTICLE_TEXT = re.compile(r"[A-ZÇĞİÖŞÜ(“\"][^\n]{24}")


def _heading(cell: str) -> str:
    """The heading words of a margin cell: "Kısa isim 2,2,2001 Ve" -> "Kısa isim", "Kısa İsim R.G." -> "Kısa İsim"."""
    words = [
        w for w in cell.split()
        if (re.search(r"[A-Za-zÇĞİÖŞÜçğıöşü]", w) or re.fullmatch(r"\d{1,3}[A-Z]?\.", w)) and not _REF_WORD.fullmatch(w)
    ]
    while words and words[-1] in ("Ve", "ve", "VE"):
        words.pop()
    return " ".join(words)


def _article_row(cells: list[str]) -> str:
    """Join a margin-table row so the splitter sees "Kısa İsim 1. Bu Tüzük".

    The OCR model puts the number in a cell of its own ("Kısa İsmi | 1- | Bu Tüzük")
    or after a heading cell holding margin leftovers ("Kısa İsim .84- .105- . | 1. Bu
    Tüzük"); in both the article went unseen (30 Nov 2026).
    """
    for idx, cell in enumerate(cells[:3]):
        num = _NUM_CELL.fullmatch(cell)
        if not num and idx + 1 < len(cells) and _ARTICLE_TEXT.match(cells[idx + 1]):
            num = _BARE_NUM_CELL.fullmatch(cell)
        if num and idx + 1 < len(cells):
            head = " ".join(_heading(c) for c in cells[:idx] if _heading(c))
            return f"{head} | {num.group(1)}. {' | '.join(cells[idx + 1:])}" if head else f"{num.group(1)}. {' | '.join(cells[idx + 1:])}"
        if idx > 0 and _NUM_START.match(cell):
            head = " ".join(_heading(c) for c in cells[:idx] if _heading(c))
            return f"{head} | {' | '.join(cells[idx:])}" if head else " | ".join(cells[idx:])
    return " | ".join(cells)


def normalize_margins(text: str) -> str:
    """Undo the OCR layout of the Resmî Gazete margin so the article splitter sees "Kısa İsim 1. Bu Tüzük".

    The gazette prints a heading and a stack of references (R.G. 95, EK III, A.E. 807,
    31.07.1996) beside each article; the OCR model returns them as a two-column table
    ("Kısa İsim | 1." / "R.G. 95 ... | Bu Tüzük") or runs them into the line. Reference-only
    lines and cells are dropped, "1- Bu" becomes "1. Bu", "2.Esas" becomes "2. Esas", and
    a heading line that ends in its number is joined to the article text below it.
    """
    out: list[str] = []
    for line in text.split("\n"):
        # a reference stack ends with "Ve" ("27/6/2011 EK III A.E 337 Ve 4.8.2003 ..."): a line of its own
        if _margin_only(line) or line.strip().strip("*") in ("Ve", "ve", "VE"):
            continue
        # OCR reads article 1 as "ı." or "l." ("Kısa İsim ı. Bu Tüzük")
        line = re.sub(r"(?<![\w.])[ıl]\.(?=[ \t]+Bu[ \t])", "1.", line)
        line = _REF_RUN.sub(" ", line)
        line = _REF_BEFORE_ARTICLE.sub("", line)
        # two-column margin table: "Kısa İsim | 1. Bu Tüzük", "1. | Bu Tüzük", " | Bu Tüzük"
        if "|" in line:
            cells = [c.strip() for c in line.split("|")]
            cells = ["" if _margin_only(c) else c for c in cells]
            while cells and not cells[0]:
                cells.pop(0)
            while cells and not cells[-1]:
                cells.pop()
            line = _article_row(cells)
        line = re.sub(r"(?<![\w./])(?<!Madde )(?<!MADDE )(?<!“)(?<!\")(\d{1,3}[A-Z]?)[ \t]*[-–][ \t]+(?=[A-ZÇĞİÖŞÜ\"“(])", r"\1. ", line)
        line = re.sub(r"(?<![\w./])(\d{1,3}[A-Z]?)\.(?=[A-ZÇĞİÖŞÜ][a-zçğıöşü])", r"\1. ", line)
        # "2 . (1)", "Yürürlüğe 3 . Bu Tüzük" (tuzuk-482-2005)
        line = _SPACED_DOT.sub(r"\1.", line)
        # "5 Esas Tüzük, 12'nci maddesi ...", "10 Bu Tüzük, ..." (tuzuk-22-2008)
        line = _NO_DOT_ARTICLE.sub(r"\1\2. ", line)
        line = re.sub(r"[ \t]{2,}", " ", line).strip()
        out.append(line)
    # "Kısa İsim 1." on its own line, the article text on the next one
    merged: list[str] = []
    for line in out:
        if line and merged:
            j = len(merged) - 1
            while j >= 0 and not merged[j]:
                j -= 1
            if j >= 0 and _ART_NUM_END.search(merged[j]) and line[0] in "ABCÇDEFGĞHIİJKLMNOÖPRSŞTUÜVYZ\"“(":
                # "Değiştirilmesi | 2." + "Esas Tüzük ..." -> "... | 2. Esas Tüzük" (a "| 2. | Esas"
                # left the article unseen, tuzuk-6-2020)
                merged[j] = f"{merged[j]} {line}"
                del merged[j + 1 :]
                continue
        merged.append(line)
    for i in range(1, len(merged) - 1):
        if (
            _LONE_NUM.fullmatch(merged[i])
            and _STACKED_HEADING.fullmatch(merged[i - 1])
            and merged[i + 1][:1] in "ABCÇDEFGĞHIİJKLMNOÖPRSŞTUÜVYZ(\"“"
        ):
            merged[i] += "."
    text = "\n".join(merged)
    # Some municipal regulations number their articles "1)" or "1:" ("Kısa
    # İsim | 1) Bu Tüzük", "Kısa İsim : 1: Bu tüzük"; tuzuk-42-2011,
    # tuzuk-177-2011). Only when article 1 is written so: elsewhere "1)" is
    # a list item inside an article.
    if _PAREN_STYLE.search(text):
        text = _PAREN_ARTICLE.sub(_paren_article, text)
    return re.sub(r"\n{3,}", "\n\n", text).strip()


def page_text(rec: dict[str, Any]) -> str:
    text = markdown_to_text(rec.get("text") or "")
    if rec.get("finish_reason") == "length":
        text = _cut_loop(text)
    return text


def load(ocr_dir: Path = OCR_DIR) -> dict[str, dict[str, Any]]:
    """Plain text per document id, with what the build records about it."""
    out: dict[str, dict[str, Any]] = {}
    folder = Path(ocr_dir) / "full"
    if not folder.is_dir():
        return out
    for path in sorted(folder.glob("*.jsonl")):
        try:
            pages = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
        except (OSError, json.JSONDecodeError) as exc:
            log.warning("ocr: %s unreadable (%s)", path.name, exc)
            continue
        if not pages:
            continue
        pages.sort(key=lambda r: int(r.get("page") or 0))
        texts = [page_text(r) for r in pages]
        text = normalize_margins("\n\n".join(t for t in texts if t))
        if not text:
            continue
        models = sorted({str(r.get("model")) for r in pages if r.get("model")})
        doc_id = str(pages[0].get("doc_id") or path.stem)
        out[doc_id] = {
            "text": text,
            "pages": len(pages),
            "empty_pages": sum(1 for t in texts if not t),
            "looped_pages": sum(1 for r in pages if r.get("finish_reason") == "length"),
            "models": models,
        }
    return out


def lookup(ocr: dict[str, dict[str, Any]], doc: dict[str, Any]) -> Optional[dict[str, Any]]:
    """The OCR entry for a catalogue document (ids with '/' were saved with '_')."""
    doc_id = str(doc.get("_id") or doc.get("id") or "")
    return ocr.get(doc_id) or ocr.get(doc_id.replace("/", "_"))


def fetch(repo: str = OCR_REPO, ocr_dir: Path = OCR_DIR, token: Optional[str] = None) -> int:
    """Mirror ``full/*.jsonl`` from the OCR dataset into ``ocr_dir``; returns the file count."""
    from huggingface_hub import snapshot_download

    ocr_dir = Path(ocr_dir)
    ocr_dir.mkdir(parents=True, exist_ok=True)
    snapshot_download(repo, repo_type="dataset", token=token, allow_patterns=["full/*.jsonl"], local_dir=str(ocr_dir))
    return len(list((ocr_dir / "full").glob("*.jsonl")))
