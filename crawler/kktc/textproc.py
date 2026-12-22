"""Turkish text normalisation, PDF cleanup and article-aware chunking.

The search index uses a folded (ASCII-ish) copy of the text. Folding is
character-for-character so offsets in the folded text map 1:1 onto the
original text; the API uses that property to build clean Turkish snippets
without asking SQLite for them.
"""

from __future__ import annotations

import re
import statistics
import unicodedata
from dataclasses import dataclass, field
from typing import Callable, Iterable, Optional

# Single-character mappings only: length must be preserved.
_FOLD = str.maketrans(
    {
        "ı": "i",
        "İ": "i",
        "I": "i",
        "ş": "s",
        "Ş": "s",
        "ğ": "g",
        "Ğ": "g",
        "ü": "u",
        "Ü": "u",
        "ö": "o",
        "Ö": "o",
        "ç": "c",
        "Ç": "c",
        "â": "a",
        "Â": "a",
        "î": "i",
        "Î": "i",
        "û": "u",
        "Û": "u",
        "’": "'",
        "‘": "'",
        "“": '"',
        "”": '"',
        "–": "-",
        "—": "-",
        "\u00a0": " ",
        "\u2007": " ",
        "\u202f": " ",
    }
)

_WS_RE = re.compile(r"[ \t\f\v]+")
_MULTI_NEWLINE_RE = re.compile(r"\n{3,}")
_PAGE_NUMBER_RE = re.compile(r"^\s*(?:[-–—]\s*)?\d{1,4}(?:\s*[-–—])?\s*$")
_ARTICLE_RE = re.compile(
    r"(?m)^[ \t]*(?:MADDE|Madde)\s*[:.\-–—]?\s*(?P<num>\d{1,4})(?P<suf>[A-Z])?\s*[.\-–—:]?\s*(?P<rest>[^\n]*)$"
)
_TITLE_AFTER_ARTICLE_RE = re.compile(
    r"^[ \t]*(?:MADDE|Madde)\s+\d{1,4}[A-Z]?\s*[.\-:]?\s+\S"
)
_TOC_MARKER_RE = re.compile(
    r"(?mi)^[ \t]*(?:İÇDÜZENİ|İÇİNDEKİLER|İÇERİK|CONTENTS|MADDE[ \t]*D[İI]Z[İI]N[İI][ \t]*:?)[ \t]*$"
)
_TOC_ENTRY_RE = re.compile(r"(?m)^[ \t]*(?:MADDE|Madde)[ \t]+\d{1,4}[A-Z]?\b[^\n]*$")
# Word files of the old chapters omit the space after the article number
# ("Kısa isim. 1.Bu Yasa", "2.(1)Bu Yasa"); the patterns below accept that,
# but not abbreviations such as "4.A.E. 541/24" (margin note: article 4 of
# A.E. 541/2024).
_TITLE_NUM_RE = re.compile(
    r"(?m)^[ \t]*(?P<title>[“\"]?[A-ZÇĞİÖŞÜ][^\n]{1,80}?)[ \t]+(?P<num>\d{1,4})(?P<suf>[A-Z])?\.(?:[ \t]+|(?=[A-ZÇĞİÖŞÜ(])(?![A-ZÇĞİÖŞÜ]\.))(?P<rest>[^\n]*)$"
)
# OCR margin-table row (ocr.normalize_margins): "Heading | N. text". The
# heading may hold digits ("Esas Tüzüğün 89. maddesinin Değiştirilmesi | 2.
# Esas Tüzük ..."), where _TITLE_NUM_RE stopped at "89." (tuzuk-847-2009).
_PIPE_TITLE_NUM_RE = re.compile(
    r"(?m)^[ \t]*(?P<title>[“\"]?[A-ZÇĞİÖŞÜ][^\n|]{1,100}?)[ \t]*\|[ \t]*(?P<num>\d{1,4})(?P<suf>[A-Z])?\.(?:[ \t]+|(?=\())(?P<rest>[A-ZÇĞİÖŞÜ(“\"][^\n]*)$"
)
_PIPE_TITLE_REFS_RE = re.compile(
    r"(?<![\w.])(?:\d{1,2}[./]\d{1,2}[./]\d{2,4}|R\.?[ \t]?G\.?(?:[ \t]?\d{1,4})?|A\.?[ \t]?E\.?(?:[ \t]?\d{1,5})?|E[Kk]\.?[ \t]?(?:III|3))(?![\w])"
)
# Heading + number where the body starts on the next (possibly blank) line:
#   "Kısa İsim 1.\n\nBu Yasa ..."
_TITLE_BARE_NUM_RE = re.compile(
    r"(?m)^[ \t]*(?P<title>[A-ZÇĞİÖŞÜ][^\n]{1,80}?)[ \t]+(?P<num>\d{1,4})(?P<suf>[A-Z])?\.[ \t]*(?:\n[ \t]*)+(?=[A-ZÇĞİÖŞÜ(])"
)
# Heading printed with a full stop before the number ("Kısa isim. 1. ...").
_TITLE_PERIOD_NUM_RE = re.compile(
    r"(?m)^[ \t]*(?P<title>[“\"]?[A-ZÇĞİÖŞÜ][^\n.]{1,110}?)\.[ \t]+(?P<num>\d{1,4})(?P<suf>[A-Z])?\.(?:[ \t]+|(?![A-ZÇĞİÖŞÜ]\.))(?P<rest>[A-ZÇĞİÖŞÜ(][^\n]*)$"
)
# PDF extraction may join the heading to the previous sentence:
#   "... aşağıdaki Tüzüğü yapar: Kısa İsim 1. Bu Tüzük ..."
_JOINED_TITLE_NUM_RE = re.compile(
    r"(?m)(?:^|[.:;]\s+)(?P<title>[A-ZÇĞİÖŞÜ][^\n:;]{1,80}?)[ \t]+(?P<num>\d{1,4})(?P<suf>[A-Z])?\.(?:[ \t]+|(?![A-ZÇĞİÖŞÜ]\.))(?P<rest>[A-ZÇĞİÖŞÜ(][^\n]*)$"
)
# Amendment footnotes printed between an article heading and its number, e.g.
# "Hayvanın Tutsak Edilmesi 9(2).17/2025 383. ...".
_TITLE_FOOTNOTE_SUFFIX_RE = re.compile(
    r"[ \t]+(?:\d{1,3}\s*\(\d+\)\.\s*\d{1,4}\s*/\s*\d{4}|\d{1,3}\.\s*\d{1,4}\s*/\s*\d{4})[ \t]*$"
)
_NUM_RE = re.compile(
    r"(?m)^[ \t]*(?P<num>\d{1,4})(?P<suf>[A-Z])?\.(?:[ \t]+|(?![A-ZÇĞİÖŞÜ]\.))(?P<rest>[A-ZÇĞİÖŞÜ(][^\n]*)$"
)
# A footnote may sit on its own line between the heading and the number:
#   "Hayvanı Terk Etmek\n9(2).17/2025 385. (1) ..."
_FOOTNOTE_NUM_RE = re.compile(
    r"(?m)^[ \t]*\d{1,3}(?:\((?:\d+|[a-zçğıöşü])\))?\.\s*\d{1,4}\s*/\s*\d{4}[ \t]+"
    r"(?P<num>\d{1,4})(?P<suf>[A-Z])?\.(?:[ \t]+|[ \t]*\n(?:[ \t]*\n)*[ \t]*(?=\(1\)))(?P<rest>(?:[A-ZÇĞİÖŞÜ(]|\d{1,4}[’'](?:[a-zçğıöşü]))[^\n]*)$"
)
# Some PDFs put the number alone on its line, with the heading above and the
# body text below: "Yasaları Bilmemek\n7.\nYasaları bilmeme, ...".
_BARE_NUM_RE = re.compile(
    r"(?m)^[ \t]*(?P<num>\d{1,4})(?P<suf>[A-Z])?\.[ \t]*(?:\n[ \t]*)+(?=[A-ZÇĞİÖŞÜ(])"
)
# KGTY-era .doc laws (1964-1974) are tables of heading, number and text; as
# text the number stands without a full stop at the start of its line (alone
# or before the body), under its heading: "Kuralın Kapsamı;\n3\nBu Kuralın
# kapsamına;", "Tefsir\n2 Bu Yasada ..." once the margin note is moved away
# (14/1970, 16/1970 lost most articles). Only with a heading above it (an
# amendment note may sit in between: "Tefsir\n3.5/1974\n2\n"), since a bare
# number is otherwise a page number or a table cell.
_BARE_NODOT_NUM_RE = re.compile(
    r"(?m)^[ \t]*(?P<num>\d{1,3})(?P<suf>[A-Z])?(?:[ \t]*\n[ \t]*|[ \t]+)(?=[A-ZÇĞİÖŞÜ(\"“])"
)
# The same once the cells are joined on one line (as the stored texts have it):
# "Kuralın Kapsamı; 3 Bu Kuralın kapsamına;".
_TITLE_NODOT_NUM_RE = re.compile(
    r"(?m)^[ \t]*(?P<title>[A-ZÇĞİÖŞÜa-zçğıöşü“\"][^\n\d]{0,70}?)[;:]?[ \t]+(?P<num>\d{1,3})(?P<suf>[A-Z])?[ \t]+(?=[A-ZÇĞİÖŞÜ(“\"])"
)
# ... or with the amendment note in front of the number on the body's line:
# "Tefsir\n3.5/1974 2 Bu Yasada ..." (16/1970).
_AMEND_NODOT_NUM_RE = re.compile(
    r"(?m)^[ \t]*\d{1,3}\.\/?\d{1,4}/\d{4}[ \t]+(?P<num>\d{1,3})(?P<suf>[A-Z])?[ \t]+(?=[A-ZÇĞİÖŞÜ(“\"])"
)
_KGTY_RE = re.compile(r"Geçici Türk Yönetimi|K\.?[ \t]?[GĠ]\.?[ \t]?T\.?[ \t]?Y\.")
_MARGIN_NOTE_LINE_RE = re.compile(r"^[ \t]*\[?[0-9A-Z.,() ]*\d{1,4}/\d{4}[\];,. ]*$")
# Margin notes (the laws an article cites or was amended by) printed on the
# article's own line, before its number; with or without a heading:
#   "İndirim, İstisna ... Teşvikler 24/1982 11/1985 ... 21/1995 9.\n\n(1) ..."
#   ".... 2. Bu Yasada metin başka türlü gerektirmedikçe; ..."
# These articles were merged into the previous one (16/2019 m.9 under m.8,
# 17/2016 m.2 under m.1), so their text was quoted with the wrong number.
_MARGIN_NUM_RE = re.compile(
    r"(?m)^[ \t]*(?P<title>[A-ZÇĞİÖŞÜ][^\n]{1,80}?[ \t]+)?"
    r"(?P<margin>(?:(?:\d{1,3}\s*/\s*\d{4}|Fasıl[ \t]+\d{1,3}|\.{2,})[;,]?[ \t]+)+)"
    r"(?P<num>\d{1,4})(?P<suf>[A-Z])?\."
    r"(?:[ \t]+(?P<rest>[A-ZÇĞİÖŞÜ(“\"][^\n]*)|[ \t]*(?:\n[ \t]*)+(?=[A-ZÇĞİÖŞÜ(“\"]))"
)
# Number without a full stop under a heading line, the body after it or on the
# next line; the amending acts may follow in brackets:
#   "Tüzükler\n5 [4,37/1976]\nBakanlar Kurulu ..." (11/1970),
#   "Cezalar\n4\nİşbu Yasa ...", "Ücretleri artırma yetkisi 10,29/1995\n194 Bakanlar ..." (37/1983)
_UNDOTTED_NUM_RE = re.compile(
    r"(?m)^[ \t]*(?P<num>\d{1,4})(?P<suf>[A-Z])?"
    r"(?:[ \t]*\[[^\]\n]{1,60}\])?"
    r"(?:[ \t]+(?P<rest>[A-ZÇĞİÖŞÜ(][^\n]*)|[ \t]*\n[ \t]*(?=[A-ZÇĞİÖŞÜ(]|\d{1,4}['’][a-zçğıöşü]))"
)
# A long heading at the start of a paragraph, on the article's line:
#   "Ödeme Sertifikası ve Bu Yasadaki Yükümlülükler Yerine Getirilmeden Vasiyetname
#    İnfaz veya Tereke İdare Memurluğu Yetkisinin Verilmemesi 12. (1) ..." (39/2007)
_LONG_TITLE_NUM_RE = re.compile(
    r"(?m)(?<=\n\n)[ \t]*(?P<title>[A-ZÇĞİÖŞÜ][^\n.,;:()\[\]]{50,200}?)[ \t]+(?P<num>\d{1,4})(?P<suf>[A-Z])?\.[ \t]+(?P<rest>[A-ZÇĞİÖŞÜ(][^\n]*)$"
)
_AMENDMENT_REF_RE = re.compile(r"^\s*\d{1,3}\s*/\s*\d{4}\b")
_LAW_PREAMBLE_RE = re.compile(r"Kuzey Kıbrıs Türk Cumhuriyeti Cumhuriyet Meclisi", re.I)
_TITLE_SUFFIX_RE = re.compile(
    r"(?:^|[.:;]\s+)(?P<title>[A-ZÇĞİÖŞÜ][^.:;\n]{2,80})$"
)
_TITLE_FOOTNOTE_RE = re.compile(
    r"^(?P<title>[A-ZÇĞİÖŞÜ][^.\n]{2,80}?)[ \t]+\d{1,3}[.,]\s*\d{1,4}\s*/\s*\d{4}[ \t]*$"
)
_NOT_A_TITLE = {
    "Bu",
    "Ancak",
    "Ayrıca",
    "Her",
    "Böyle",
    "Buna",
    "Bunun",
    "Diğer",
    "Aynı",
    "İşbu",
    "Yukarıdaki",
    "Aşağıdaki",
    "Yukarıda",
    "Aşağıda",
}
_SECTION_RE = re.compile(
    r"(?m)^[ \t]*(?:(?:BİRİNCİ|İKİNCİ|ÜÇÜNCÜ|DÖRDÜNCÜ|BEŞİNCİ|ALTINCI|YEDİNCİ|SEKİZİNCİ|DOKUZUNCU|ONUNCU|ONBİRİNCİ|ONİKİNCİ|SON)\s+)?"
    r"(?:KISIM|BÖLÜM|FASIL|AYIRIM)\b[^\n]{0,120}$"
)
_LIST_RE = re.compile(r"^[ \t]*(?:[a-zçğıöşü]\)|\d+[\.\)]|[•\-–—])\s+")
_LIGATURES = {
    "\ufb00": "ff",
    "\ufb01": "fi",
    "\ufb02": "fl",
    "\ufb03": "ffi",
    "\ufb04": "ffl",
    "\ufb05": "st",
    "\ufb06": "st",
}


def fold_tr(text: str) -> str:
    """Fold Turkish text for case/diacritic-insensitive FTS matching.

    The returned string has exactly the same length as the input *after*
    :func:`clean_text`, which is what the snippet mapper relies on.
    """
    return text.translate(_FOLD).lower()


# Fractions such as "2/3" are split by the FTS5 tokenizer, so a query for
# "2/3" would otherwise become "2 AND 3" and match article numbers like 23.
# Index and query both use a single token (f2of3). The denominator whitelist
# keeps law numbers ("24/1982") and dates ("13/10/2026") untouched.
_FRACTION_RE = re.compile(r"(?<![\d/])(\d{1,2})\s*/\s*(\d{1,2})(?![\d/])")
_FRACTION_DENOMINATORS = {2, 3, 4, 5, 6, 8, 10, 12, 16, 20}


def fraction_token(match: re.Match[str]) -> str:
    numerator, denominator = int(match.group(1)), int(match.group(2))
    if 0 < numerator < denominator and denominator in _FRACTION_DENOMINATORS:
        return f"f{numerator}of{denominator}"
    return match.group(0)


def index_text(text: str) -> str:
    """Folded text for the FTS index, with searchable fraction tokens.

    The replacement is not length-preserving, so this is only for
    ``chunks_fts.text_norm``; the original ``chunks.text`` is kept for display
    and snippet offsets.
    """
    return _FRACTION_RE.sub(fraction_token, fold_tr(text))


def clean_text(text: str) -> str:
    """Normalise a plain-text document without destroying its layout."""
    if not text:
        return ""
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    for lig, repl in _LIGATURES.items():
        text = text.replace(lig, repl)
    text = unicodedata.normalize("NFKC", text)
    text = text.replace("\ufeff", "").replace("\u200b", "").replace("\u200c", "").replace("\u200d", "")
    lines = []
    for line in text.split("\n"):
        line = _WS_RE.sub(" ", line).strip()
        lines.append(line)
    text = "\n".join(lines)
    text = _MULTI_NEWLINE_RE.sub("\n\n", text)
    # Article 1 of a scanned text read as "ı." or "l." ("Kısa İsim ı. Bu Tüzük"),
    # or behind an amending act's margin reference ("A.E. 18 1. Bu İçtüzük"):
    # 119 statutes started at article 2 (30 Nov 2026).
    text = _ARTICLE_ONE_RE.sub("1.", text)
    text = _MARGIN_BEFORE_ONE_RE.sub(r"\g<pre> 1.", text)
    # Article numbers written oddly (lean-kktc-law check, 11 Dec 2026):
    #   "Tefsir 2.- (1)" (yasa-46-1963), "Çiğ Süt ve 23 .\n\n(1)" and
    #   "Yürürlüğe 3 . Bu" (tuzuk-200-2022), "7- 1. Bankalar" (tebliğ, tuzuk-39-2002)
    text = _DOT_DASH_RE.sub(r"\1.", text)
    text = _SPACED_DOT_RE.sub(r"\1.", text)
    text = _DASH_ARTICLE_RE.sub(r"\1. (\2) ", text)
    return text.strip()


# not "250.- TL" (an amount) nor "21 . Kadmiyum" (an annex list): only before a
# paragraph number "(1)" or a word that starts a sentence
_DOT_DASH_RE = re.compile(r"(?<![\w./\"“])(\d{1,3}[A-Z]?)\.-(?=[ \t]+(?:\(\d|[A-ZÇĞİÖŞÜ][a-zçğıöşü]))")
_SPACED_DOT_RE = re.compile(r"(?<![\w./])(\d{1,3}[A-Z]?)[ \t]+\.(?=[ \t]*(?:\n[ \t]*){0,2}\(\d|[ \t]+(?:Bu|Esas)[ \t])")
_DASH_ARTICLE_RE = re.compile(r"(?m)^(\d{1,3})[ \t]*-[ \t]*(\d{1,2})\.\s+(?=[A-ZÇĞİÖŞÜa-zçğıöşü(])")
_ARTICLE_ONE_RE = re.compile(r"(?<![\w.])[ıl]\.(?=[ \t]+Bu[ \t]+(?:Tüzük|Yasa|Tebliğ|Yönetmelik|İçtüzük|Emirname|Kararname))")
_MARGIN_BEFORE_ONE_RE = re.compile(
    r"(?P<pre>(?:Kısa İsim|Kısa isim|Kısa Ad)\b[^\n]{0,200}?)(?:[ \t]+(?:A\.[ \t]?E\.?|R\.[ \t]?G\.?|Ek|EK)[ \t]?[IVX\d]+)+[ \t]+1\.(?=[ \t]+Bu[ \t])"
)


def _looks_like_heading(line: str) -> bool:
    stripped = line.strip()
    if not stripped:
        return False
    if _ARTICLE_RE.match(stripped) or _SECTION_RE.match(stripped):
        return True
    if _LIST_RE.match(stripped):
        return True
    # Short all-caps lines are almost always headings in KKTC legislation.
    letters = [ch for ch in stripped if ch.isalpha()]
    if 2 <= len(letters) <= 90 and stripped.upper() == stripped and len(stripped) < 110:
        return True
    return False


def _join_lines(lines: Iterable[str]) -> str:
    """Join hard-wrapped PDF lines into paragraphs."""
    paragraphs: list[list[str]] = []
    current: list[str] = []

    def flush() -> None:
        if current:
            paragraphs.append(current[:])
            current.clear()

    for raw in lines:
        line = raw.strip()
        if not line:
            flush()
            continue
        if _PAGE_NUMBER_RE.match(line):
            continue
        if _looks_like_heading(line):
            flush()
            paragraphs.append([line])
            continue
        if current:
            prev = current[-1]
            # De-hyphenate line breaks: "nafaka-\nlar" -> "nafakalar"
            if prev.endswith("-") and len(prev) > 1 and line[:1].islower():
                current[-1] = prev[:-1] + line
                continue
            # A sentence ending on the previous line usually ends a paragraph.
            if prev.endswith((".", ":", ";")) and len(prev) > 55 and line[:1].isupper():
                flush()
        current.append(line)
    flush()

    out = []
    for parts in paragraphs:
        if not parts:
            continue
        if len(parts) == 1:
            out.append(parts[0])
        else:
            first = parts[0]
            rest = " ".join(parts[1:])
            if first.endswith("-") and rest[:1].islower():
                out.append(first[:-1] + rest)
            else:
                out.append(f"{first} {rest}")
    return "\n\n".join(out)


def clean_pdf_pages(pages: list[str]) -> str:
    """Turn raw per-page PDF text into clean, reflowed paragraphs."""
    page_lines: list[list[str]] = []
    for page in pages:
        for lig, repl in _LIGATURES.items():
            page = page.replace(lig, repl)
        page = unicodedata.normalize("NFKC", page)
        page_lines.append([line.rstrip() for line in page.replace("\r", "").split("\n")])

    repeated: set[str] = set()
    if len(page_lines) >= 4:
        counts: dict[str, int] = {}
        for lines in page_lines:
            margin = [ln for ln in (lines[:2] + lines[-2:]) if ln.strip()]
            seen = {re.sub(r"\d+", "#", ln.strip().lower()) for ln in margin}
            for key in seen:
                if len(key) > 4:
                    counts[key] = counts.get(key, 0) + 1
        threshold = max(3, int(len(page_lines) * 0.35))
        repeated = {key for key, count in counts.items() if count >= threshold}

    cleaned: list[str] = []
    for lines in page_lines:
        for line in lines:
            key = re.sub(r"\d+", "#", line.strip().lower())
            if key in repeated and len(line.strip()) < 120:
                continue
            cleaned.append(line)
        cleaned.append("")

    return clean_text(_join_lines(cleaned))


@dataclass
class Chunk:
    kind: str
    ref: str
    text: str


def _split_long(text: str, limit: int = 2400) -> list[str]:
    if len(text) <= limit:
        return [text]
    paragraphs = [p.strip() for p in text.split("\n\n") if p.strip()]
    parts: list[str] = []
    buf: list[str] = []
    size = 0
    for para in paragraphs:
        if size + len(para) + 2 > limit and buf:
            parts.append("\n\n".join(buf))
            buf, size = [], 0
        if len(para) > limit:
            # Hard split on sentence boundaries, then on spaces.
            sentences = re.split(r"(?<=[.!?])\s+", para)
            for sentence in sentences:
                while len(sentence) > limit:
                    cut = sentence.rfind(" ", 0, limit)
                    cut = cut if cut > limit // 2 else limit
                    if buf:
                        parts.append("\n\n".join(buf))
                        buf, size = [], 0
                    parts.append(sentence[:cut].strip())
                    sentence = sentence[cut:].strip()
                if sentence:
                    if size + len(sentence) + 1 > limit and buf:
                        parts.append("\n\n".join(buf))
                        buf, size = [], 0
                    buf.append(sentence)
                    size += len(sentence) + 1
            continue
        buf.append(para)
        size += len(para) + 2
    if buf:
        parts.append("\n\n".join(buf))
    parts = [p for p in parts if p.strip()]
    # A heading alone ("Tefsir") before a long paragraph would become a part of
    # its own and lose its article number; keep it with the text that follows.
    merged: list[str] = []
    for part in parts:
        if merged and len(merged[-1]) < 120:
            merged[-1] = f"{merged[-1]}\n\n{part}"
        else:
            merged.append(part)
    return merged


def _suffix_rank(suffix: str) -> int:
    return (ord(suffix) - 64) if suffix else 0


_OPENING_QUOTES = "“\"'‘«"


# Headings of amending regulations name the article they change:
#   "Esas Tüzüğün 89. maddesinin Değiştirilmesi | 2. Esas Tüzük, ..."
# Their digits are part of the heading (tuzuk-847-2009, tuzuk-6-2020).
_AMENDING_HEADING_RE = re.compile(
    r"^(?:Esas|Ana)[ \t]+(?:Tüzü|Yasa|Yönetmeli|Tebli|Kararname)\S*[ \t][^\n]{0,70}?"
    r"(?:Değiştirilmesi|Eklenmesi|Kaldırılması|İptali|Yeniden[ \t]+Düzenlenmesi)[ \t]*[.|]?$",
    re.I,
)


def _looks_like_title(line: str, max_words: int = 9) -> bool:
    """True for short heading lines such as "Kısa İsim" or "TEFSİR".

    Headings of the old chapters may open with a quoted term
    ("“Zorlama”nın tanımlanması").
    """
    line = line.strip()
    if not line or len(line) > 90:
        return False
    if _AMENDING_HEADING_RE.match(line) and len(line.split()) <= 12:
        return True
    if line[-1] in ".:;,)" or line[0] in "([":
        return False
    first = line.lstrip(_OPENING_QUOTES)
    if not first or not first[0].isupper():
        return False
    if first != line:
        # A quoted heading names and defines a term ("“Zorlama”nın
        # tanımlanması"); a bare quoted term ("“Meclis”") is a definition-list
        # entry, not a heading.
        close = max(line.rfind("”"), line.rfind('"'), line.rfind("’"))
        if close <= 0 or not re.search(r"[A-Za-zÇĞİÖŞÜçğıöşü]{3,}", line[close + 1 :]):
            return False
    words = line.split()
    if len(words) > max_words:
        return False
    if any(ch.isdigit() for ch in line):
        return False
    return True


# Consolidated Word files from mevzuat.mahkemeler.net print margin notes
# (which law amended the article) into the text flow:
#   "41/2002 2. (1) Kuzey Kıbrıs ..."      law number before the article number
#   "5. 11/1985\n6(1), 41/2002\n3.(1) 13/2005 8. (1) ..."   "article N of law X"
#   "41/1976\n24/1977\n62/1977"          lists of earlier laws
# They look like article numbers to the splitter. normalize_margin_notes()
# moves them into brackets at the end of the line, keeping the information:
#   "8. (1) ... [5. 11/1985; 6(1), 41/2002; 3.(1) 13/2005]"
# One margin reference: "41/2002", "2. 20/1992", "6(1), 41/2002", "3.(1) 13/2005",
# "2.3/1999", "9(2).17/2025". The optional "article" prefix must end in "." or
# "," so a run of references can be read only one way; references are consumed
# one at a time (no backtracking blow-up on long lists such as
# "7/1979 3 /1982 12/1982 ...").
_MARGIN_REF_RE = re.compile(
    r"[ \t]*(?:\d{1,3}(?:\s*\(\d{1,2}\))?\s*[.,]\s*(?:\(\d{1,2}\)\s*)?)?\d{1,3}\s*/\s*(?:19|20)\d{2}(?!\d)[ \t]*[,;]?"
)
_CITING_PROSE_RE = re.compile(r"(?:sayılı|sayili|Sayılı|SAYILI|ve|ile|tarihli|nolu|numaralı)\b")


def _leading_margin_refs(line: str) -> int:
    """Length of the run of margin references at the start of ``line``."""
    pos = 0
    while True:
        match = _MARGIN_REF_RE.match(line, pos)
        if not match or match.end() == pos:
            return pos
        pos = match.end()


# Old chapters print other chapters and two-digit-year laws as margin notes
# before the article number: "Bölüm 154. 15.(1) ...", "2, 7/56 11. (1) ...".
_OLD_MARGIN_PREFIX_RE = re.compile(
    r"^[ \t]*(?P<note>Bölüm[ \t]+\d{1,3}\.|(?:\d{1,3}[ \t]*[.,][ \t]*)?\d{1,3}[ \t]*/[ \t]*\d{2}(?!\d))[ \t]+(?=\d{1,4}[A-Z]?\.)"
)
_OLD_MARGIN_LINE_RE = re.compile(r"^[ \t]*Bölüm[ \t]+\d{1,3}\.[ \t]*$")
_EFFECTIVE_LINE_RE = re.compile(r"^[ \t]*Yürürlük\s+tarihi\s*:[^\n]{1,40}$")
_EFFECTIVE_NOTE_RE = re.compile(r"^(?P<note>Yürürlük\s+tarihi\s*:[^\n]{1,40}?)[ \t]+(?=\d{1,4}[A-Z]?\.[ \t])")
_LEADING_ARTICLE_NUM_RE = re.compile(r"^(?P<num>\d{1,4}[A-Z]?\.)[ \t]+(?P<rest>\S.*)$")
# A heading wrapped onto two lines: "İstisnalar ve\nmuaflıklar 6. Aşağıda ...",
# or with a full stop after the heading: "Onaylanmış\nliman. 3. Bakanlar ...".
_WRAPPED_TITLE_TAIL_RE = re.compile(r"^[a-zçğıöşü][^\n]{0,70}?\.?[ \t]+\d{1,4}[A-Z]?\.(?:[ \t]+|(?=[A-ZÇĞİÖŞÜ(]))\S")
_TRANSITIONAL_RE = re.compile(r"[ \t]*(?:Geçici|GEÇİCİ|Gecici|GECICI|Ek|EK)\s+(?:Madde|MADDE)\b")


def normalize_margin_notes(text: str) -> str:
    """Move inlined amendment margin notes out of the article-number position."""
    out: list[str] = []
    pending: list[str] = []

    def flush() -> None:
        if pending:
            out.append("[" + "; ".join(pending) + "]")
            pending.clear()

    for line in text.split("\n"):
        if _OLD_MARGIN_LINE_RE.match(line):
            pending.append(line.strip())
            continue
        old = _OLD_MARGIN_PREFIX_RE.match(line)
        if old:
            pending.append(old.group("note"))
            line = line[old.end():]
        run = _leading_margin_refs(line)
        if run and not line[run:].strip():
            pending.append(re.sub(r"\s+", " ", line.strip().rstrip(",;")))
            continue
        if pending and _EFFECTIVE_LINE_RE.match(line):
            pending.append(line.strip())
            continue
        if not line.strip():
            # Keep collecting: notes often sit between a heading and its
            # article with a blank line in between; flushing them here put a
            # "[...]" line between the two and the heading was lost.
            out.append(line)
            continue
        notes = list(pending)
        pending.clear()
        indent = ""
        body = line
        if run and line[run - 1 : run] in (" ", "\t", ",", ";") and not _CITING_PROSE_RE.match(line[run:].lstrip()):
            indent = line[: len(line) - len(line.lstrip())]
            notes.append(re.sub(r"\s+", " ", line[:run].strip().rstrip(",;")))
            body = line[run:].lstrip()
        effective = _EFFECTIVE_NOTE_RE.match(body)
        if effective:
            notes.append(effective.group("note").strip())
            body = body[effective.end():]
        if notes:
            article = _LEADING_ARTICLE_NUM_RE.match(body)
            joined = "; ".join(notes)
            # Notes go to the end of the line: the splitter expects the text
            # after "N." to start like a sentence or "(1)".
            line = (
                f"{indent}{article.group('num')} {article.group('rest')} [{joined}]"
                if article
                else f"{indent}{body} [{joined}]"
            )
        if (
            out
            and _WRAPPED_TITLE_TAIL_RE.match(line)
            and out[-1].strip().lstrip(_OPENING_QUOTES)
            and len(out[-1].strip()) <= 50
            and out[-1].strip().lstrip(_OPENING_QUOTES)[0].isupper()
            and out[-1].rstrip()[-1] not in ".:;,)"
        ):
            out[-1] = out[-1].rstrip() + " " + line.lstrip()
            continue
        out.append(line)
    flush()
    return "\n".join(out)


# Article numbers printed without a full stop, the heading on the same line
# (İş Yasası from m.44 on, as stored on 2026-11-14):
#   "Yıllık Ücretli İzin Hakkının 44 (1) Yıllık ..."  "Çalışılmış Gibi 45 Aşağıda ..."
#   "46 (1) Yıllık ücretli izin ..."
# Without a heading the body must open with "(1)": a bare number at the start
# of a line is otherwise too common in prose. Lowest priority, and only kept
# when it continues the article sequence.
_NODOT_NUM_RE = re.compile(
    r"(?m)^[ \t]*(?P<title>[A-ZÇĞİÖŞÜ][^\n\d]{1,80}?[ \t]+)?(?P<num>\d{1,3})(?P<suf>[A-Z])?[ \t]+(?P<rest>\(1\)[ \t]*\S[^\n]*|[A-ZÇĞİÖŞÜ][a-zçğıöşü][^\n]*)$"
)


# "11 Şubat 1974 tarihinde", "Meclisi'nin 2 Kasım, 1999 tarihli birleşiminde", "23 Nisan İlkokulu":
# a day of the month, not an article number.
_DAY_OF_MONTH_RE = re.compile(
    r"[A-Z]?[ \t]*,?[ \t]*(?:Ocak|Şubat|Mart|Nisan|Mayıs|Haziran|Temmuz|Ağustos|Eylül|Ekim|Kasım|Aralık)\b"
)


# "4. Maddesinin", "5'inci maddesinin", "4. B Maddesinin" (tuzuk-528-2005),
# "47.(3) fıkrasının" (tuzuk-859-1999), "12'nci maddesinin (2)'nci fıkrası".
_NAMES_PROVISION_RE = re.compile(
    r"(?<!\d)\d{1,3}[A-Z]?[ \t]*\.?[ \t]*(?:\(\d{1,3}\)[ \t]*)?['’]?[ \t]*(?:[a-zçğıöşü]{1,5}[ \t]+)?"
    r"(?:[\"“]?[A-Z][\"”]?[ \t]+)?(?:madde|fıkra|fikra|bend|bent|paragraf)",
    re.I,
)


def _names_amended_article(text: str, pos: int) -> bool:
    """The line at pos is a heading of its own that names the amended article
    ("Esas Tüzüğün 5. maddesinin Değiştirilmesi."): its "5." is not article 5."""
    end = text.find("\n", pos)
    line = text[pos : end if end >= 0 else len(text)].strip()
    # "Esas Tüzüğün 2. 10'uncu Maddesinin Değiştirilmesi", "Esas Tüzüğün 2. (1)
    # 2'inci Maddesinin ...": the OCR ran the article number (2) into the
    # heading; that one is the article.
    # "Esas Tüzüğün 6. Cetvel V'inin Değiştirilmesi": a schedule is amended,
    # the number is the article's (tuzuk-419-2008). Only a number that names
    # an article ("4. Maddesinin", "5'inci maddesinin") is the amended one.
    return (
        bool(_AMENDING_HEADING_RE.match(line))
        and bool(_NAMES_PROVISION_RE.search(line))
        and not re.search(r"(?<!\d)\d{1,3}\.[ \t]+(?:\(\d{1,3}\)[ \t]+)?\d{1,3}[ \t]*['’]", line)
        # a margin-table article marker on the same line ("Esas Tüzüğün | 2. | 10.(1) ...")
        and not re.search(r"\|[ \t]*\d{1,3}[A-Z]?\.", line)
    )


_NUMBER_LINE_RE = re.compile(r"\s*\n[ \t]*(?P<num>\d{1,4})(?P<suf>[A-Z])?\.")


def _number_below_heading(text: str, pos: int, add: Callable[..., None]) -> None:
    """The article number on the line below such a heading, however garbled
    the rest ("Esas Tüzüğün 2. 'inci Maddesinin Değiştirilmesi\n\n2. 'inci\n\nEsas Tüzük ...")."""
    end = text.find("\n", pos)
    if end < 0:
        return
    m = _NUMBER_LINE_RE.match(text, end)
    if m:
        add(pos, int(m.group("num")), m.group("suf") or "", text[pos:end].strip(), 1)


def _article_candidates(text: str) -> list[dict]:
    """Collect possible article starts from the three layouts seen in KKTC law PDFs.

    Layouts:
      * ``MADDE 12. ...`` / ``Madde 12. ...``
      * ``Kısa İsim 1. Bu Yasa ...`` (title before the number)
      * ``6. (1) ...`` (bare number, title on the preceding line)
    """
    found: dict[int, dict] = {}

    def add(pos: int, num: int, suf: str, title: str, priority: int) -> None:
        # "Geçici Madde 2." / "Ek Madde 1." have their own numbering; taking
        # them as main articles derails the sequence (and the TOC detection).
        if _TRANSITIONAL_RE.match(text, pos) or _TRANSITIONAL_RE.match(title):
            return
        # A reference, not a heading: "Ancak Tüzüğün 12. maddesindeki istisnalar"
        # (tuzuk-kamu-gorevlileri-performans-degerlendirme-tuzugu took 12 here
        # and lost 8-11).
        if title and _REFERENCE_AFTER_RE.match(text, _number_end(text, pos, num, suf, title)):
            return
        current = found.get(pos)
        if current is None or priority < current["priority"]:
            found[pos] = {"pos": pos, "num": num, "suf": suf, "title": title, "priority": priority}

    for m in _ARTICLE_RE.finditer(text):
        if _DAY_OF_MONTH_RE.match(text, m.end("num")):
            continue
        rest = (m.group("rest") or "").strip()
        if _AMENDMENT_REF_RE.match(rest):
            continue
        # TOC entries are followed by another short entry; body lines carry text.
        add(m.start(), int(m.group("num")), m.group("suf") or "", "", 0)

    for m in _PIPE_TITLE_NUM_RE.finditer(text):
        # margin references left in the heading cell ("Kısa İsim 04.11.2011 R.G. 191 EK III A.E. 598")
        title = re.sub(r"[ \t]{2,}", " ", _PIPE_TITLE_REFS_RE.sub(" ", m.group("title"))).strip()
        if _AMENDMENT_REF_RE.match(m.group("rest")) or not _looks_like_title(title, max_words=12):
            continue
        add(m.start(), int(m.group("num")), m.group("suf") or "", title, 1)

    for m in _TITLE_NUM_RE.finditer(text):
        if _DAY_OF_MONTH_RE.match(text, m.end("num")):
            continue
        if _names_amended_article(text, m.start("title")):
            _number_below_heading(text, m.start("title"), add)
            continue
        rest = (m.group("rest") or "").strip()
        title = _TITLE_FOOTNOTE_SUFFIX_RE.sub("", m.group("title").strip()).strip()
        if _AMENDMENT_REF_RE.match(rest):
            continue
        if not _looks_like_title(title):
            continue
        add(m.start(), int(m.group("num")), m.group("suf") or "", title, 1)

    for m in _LONG_TITLE_NUM_RE.finditer(text):
        title = m.group("title").strip()
        words = title.split()
        # a heading: most words capitalised, unlike a sentence of the body
        caps = sum(1 for w in words if w[0].isupper())
        # a lower-case heading is accepted when the body opens with "(1)":
        # "... ithali halinde vergi muafiyetleri 30. (1) Gümrüklerle ..." (37/1983)
        opens_subsection = m.group("rest").startswith("(1)")
        if len(words) > 22 or (caps * 3 < len(words) * 2 and not opens_subsection) or words[0] in _NOT_A_TITLE:
            continue
        if _AMENDMENT_REF_RE.match(m.group("rest")):
            continue
        add(m.start("title"), int(m.group("num")), m.group("suf") or "", title, 1)

    for m in _TITLE_BARE_NUM_RE.finditer(text):
        if _DAY_OF_MONTH_RE.match(text, m.end("num")):
            continue
        if _names_amended_article(text, m.start("title")):
            _number_below_heading(text, m.start("title"), add)
            continue
        title = _TITLE_FOOTNOTE_SUFFIX_RE.sub("", m.group("title").strip()).strip()
        if not _looks_like_title(title):
            continue
        add(m.start(), int(m.group("num")), m.group("suf") or "", title, 1)

    for m in _TITLE_PERIOD_NUM_RE.finditer(text):
        if _DAY_OF_MONTH_RE.match(text, m.end("num")):
            continue
        if _names_amended_article(text, m.start("title")):
            _number_below_heading(text, m.start("title"), add)
            continue
        rest = (m.group("rest") or "").strip()
        title = m.group("title").strip()
        # "Title. N." headings of the old chapters run longer ("İvazları ve
        # amaçları kısmen yasa dışı olan anlaşmaların geçersiz olması. 24.").
        if _AMENDMENT_REF_RE.match(rest) or not _looks_like_title(title, max_words=14):
            continue
        add(m.start(), int(m.group("num")), m.group("suf") or "", title, 1)

    for m in _JOINED_TITLE_NUM_RE.finditer(text):
        if _DAY_OF_MONTH_RE.match(text, m.end("num")):
            continue
        if _names_amended_article(text, m.start("title")):
            _number_below_heading(text, m.start("title"), add)
            continue
        rest = (m.group("rest") or "").strip()
        title = m.group("title").strip()
        if _AMENDMENT_REF_RE.match(rest) or not _looks_like_title(title):
            continue
        add(m.start("title"), int(m.group("num")), m.group("suf") or "", title, 1)

    for m in _NUM_RE.finditer(text):
        if _DAY_OF_MONTH_RE.match(text, m.end("num")):
            continue
        rest = (m.group("rest") or "").strip()
        if _AMENDMENT_REF_RE.match(rest):
            continue
        line_start = m.start()
        title = ""
        # A heading printed on its own line right before the number belongs to
        # this article, not to the end of the previous one.
        before = text[:line_start].rstrip("\n")
        prev_start = before.rfind("\n") + 1
        prev_line = before[prev_start:]
        if _looks_like_title(prev_line) and len(prev_line.split()) <= 7:
            title = prev_line
            line_start = prev_start + before[prev_start:].find(prev_line)
        elif _TITLE_FOOTNOTE_RE.match(prev_line):
            title = _TITLE_FOOTNOTE_RE.match(prev_line).group("title").strip()
            line_start = prev_start + before[prev_start:].find(title)
        else:
            # PDF extraction sometimes joins the heading to the previous
            # paragraph: "... geçerli olmaz. Evlenme Sözünü Tutmamak".
            suffix = _TITLE_SUFFIX_RE.search(prev_line)
            if suffix:
                candidate = suffix.group("title").strip()
                if (
                    _looks_like_title(candidate)
                    and len(candidate.split()) <= 7
                    and candidate.split()[0] not in _NOT_A_TITLE
                ):
                    title = candidate
                    line_start = prev_start + prev_line.find(candidate)
        add(line_start, int(m.group("num")), m.group("suf") or "", title, 2)

    for m in _UNDOTTED_NUM_RE.finditer(text):
        # only under a heading line: a bare number is otherwise a page number,
        # an amount or a list item
        before = text[: m.start()].rstrip(" \t")
        if not before.endswith("\n"):
            continue
        before = before.rstrip("\n")
        prev_start = before.rfind("\n") + 1
        prev_line = before[prev_start:].strip()
        # "Tefsir\nBölüm 307\n2 [2,37/1976]": the chapter of the old law the
        # article came from sits between the heading and the number
        if re.fullmatch(r"(?:Bölüm|Fasıl)\s+\d{1,3}", prev_line) and prev_start > 0:
            before = before[: prev_start - 1]
            prev_start = before.rfind("\n") + 1
            prev_line = before[prev_start:].strip()
        # a heading wrapped over two lines: "Ruhsat\nharçları"
        if prev_line[:1].islower() and len(prev_line.split()) <= 3 and prev_start > 0:
            above_start = before.rfind("\n", 0, prev_start - 1) + 1
            above = before[above_start : prev_start - 1].strip()
            if _looks_like_title(f"{above} {prev_line}", max_words=6):
                prev_start, prev_line = above_start, f"{above} {prev_line}"
        if int(m.group("num")) >= 1000:  # a year under the title ("YASA\n1949")
            continue
        foot = _TITLE_FOOTNOTE_RE.match(prev_line)
        if foot:
            title = foot.group("title").strip()
        elif _looks_like_title(prev_line, max_words=6):
            title = prev_line
        else:
            continue
        rest = (m.group("rest") or "").strip()
        # body on the number's line only under a heading that carries its
        # amending acts ("... yetkisi 10,29/1995"); otherwise it is a contents
        # line ("1 Short title | 3") or a date ("2 Nisan, 2022")
        if rest and (not foot or _AMENDMENT_REF_RE.match(rest) or len(rest.split()) < 3):
            continue
        add(prev_start, int(m.group("num")), m.group("suf") or "", title, 2)

    for m in _FOOTNOTE_NUM_RE.finditer(text):
        if _DAY_OF_MONTH_RE.match(text, m.end("num")):
            continue
        rest = (m.group("rest") or "").strip()
        if _AMENDMENT_REF_RE.match(rest):
            continue
        line_start = m.start()
        title = ""
        before = text[:line_start].rstrip("\n")
        prev_start = before.rfind("\n") + 1
        prev_line = before[prev_start:]
        if _looks_like_title(prev_line) and len(prev_line.split()) <= 7:
            title = prev_line
            line_start = prev_start
        add(line_start, int(m.group("num")), m.group("suf") or "", title, 2)

    for m in _MARGIN_NUM_RE.finditer(text):
        if _DAY_OF_MONTH_RE.match(text, m.end("num")):
            continue
        title = (m.group("title") or "").strip()
        if title and not _looks_like_title(title):
            title = ""
        add(m.start() if title else m.start("margin"), int(m.group("num")), m.group("suf") or "", title, 2)

    for m in _NODOT_NUM_RE.finditer(text):
        if _DAY_OF_MONTH_RE.match(text, m.end("num")):
            continue
        title = (m.group("title") or "").strip()
        rest = m.group("rest") or ""
        if title:
            if not _looks_like_title(title):
                continue
        elif not rest.startswith("(1)"):
            continue
        add(m.start(), int(m.group("num")), m.group("suf") or "", title, 3)

    for m in _BARE_NUM_RE.finditer(text):
        if _DAY_OF_MONTH_RE.match(text, m.end("num")):
            continue
        line_start = m.start()
        title = ""
        before = text[:line_start].rstrip("\n")
        prev_start = before.rfind("\n") + 1
        prev_line = before[prev_start:]
        if _looks_like_title(prev_line) and len(prev_line.split()) <= 7:
            title = prev_line
            line_start = prev_start
        add(line_start, int(m.group("num")), m.group("suf") or "", title, 2)

    # Only in KGTY-era texts: elsewhere a heading-like line followed by a
    # number is a table row or a reference, and the rule cost 146 articles in
    # 89 documents for 78 gained (history.db, 20 Dec 2026).
    kgty = bool(_KGTY_RE.search(text[:3000]))
    for m in (_BARE_NODOT_NUM_RE.finditer(text) if kgty else ()):
        before = text[: m.start()].rstrip("\n")
        prev_start = before.rfind("\n") + 1
        prev_line = before[prev_start:]
        if _MARGIN_NOTE_LINE_RE.match(prev_line):
            before = before[:prev_start].rstrip("\n")
            prev_start = before.rfind("\n") + 1
            prev_line = before[prev_start:]
        heading = prev_line.strip().rstrip(";:")
        if not heading or not _looks_like_title(heading) or len(heading.split()) > 7:
            continue
        add(prev_start, int(m.group("num")), m.group("suf") or "", heading, 4)

    for m in (_TITLE_NODOT_NUM_RE.finditer(text) if kgty else ()):
        # A long heading wraps over short lines above the number's line:
        # "Yasa kapsamına\ngiren şahısların tabi\ntutulacağı\nhükümler 4 Bu Yasa ..."
        pos = m.start("title")
        parts = [(pos, m.group("title").strip())]
        while len(" ".join(p for _, p in parts).split()) < 12:
            before = text[:pos].rstrip(" \t")
            if not before.endswith("\n") or before.endswith("\n\n"):
                break
            prev_start = before[:-1].rfind("\n") + 1
            prev = before[prev_start:-1].strip()
            if not prev or len(prev.split()) > 4 or prev[-1] in ".;:,)" or re.search(r"\d", prev):
                break
            parts.insert(0, (prev_start, prev))
            pos = prev_start
        # The heading starts at its first capitalised fragment; a lowercase line
        # above it ends the previous article ("girerler").
        while len(parts) > 1 and not parts[0][1][:1].isupper():
            parts.pop(0)
        pos = parts[0][0]
        heading = " ".join(p for _, p in parts).rstrip(";:")
        if not heading[:1].isupper() or not _looks_like_title(heading) or len(heading.split()) > 12:
            continue
        add(pos, int(m.group("num")), m.group("suf") or "", heading, 4)

    for m in (_AMEND_NODOT_NUM_RE.finditer(text) if kgty else ()):
        lines_above: list[tuple[int, str]] = []
        cursor = m.start()
        blank = 0
        while len(lines_above) < 3 and cursor > 0:
            prev_end = cursor - 1
            prev_start = text.rfind("\n", 0, prev_end) + 1
            prev = text[prev_start:prev_end].strip()
            cursor = prev_start
            if not prev:
                blank += 1
                if blank > 1 or lines_above:
                    break
                continue
            if len(prev.split()) > 6 or prev[-1] in ".;:,)" or re.search(r"\d", prev):
                break
            lines_above.insert(0, (prev_start, prev))
        while len(lines_above) > 1 and not lines_above[0][1][:1].isupper():
            lines_above.pop(0)
        if not lines_above:
            continue
        heading = " ".join(p for _, p in lines_above)
        if not heading[:1].isupper() or not _looks_like_title(heading) or len(heading.split()) > 12:
            continue
        add(lines_above[0][0], int(m.group("num")), m.group("suf") or "", heading, 4)

    return sorted(found.values(), key=lambda c: c["pos"])


def _select_article_sequence(candidates: list[dict]) -> list[dict]:
    """Increasing article starts, from the first start at 1-3.

    A tüzük heading "Madde 3 Altında Yapılan Tüzük" is a candidate 3 before
    the real article 1; starting there dropped articles 1 and 2 and with them
    the whole split (OCR tüzük, 30 Nov 2026). So the start moves to a lower
    number that comes before the start's next article.
    """
    starts = [i for i, c in enumerate(candidates) if 1 <= c["num"] <= 3]
    if not starts:
        return []
    i = starts[0]
    while True:
        num = candidates[i]["num"]
        nxt = next((k for k in range(i + 1, len(candidates)) if num < candidates[k]["num"] <= num + 10), len(candidates))
        lower = next((k for k in range(i + 1, nxt) if 1 <= candidates[k]["num"] < num), None)
        if lower is None:
            break
        i = lower
    chosen = _increasing_from(candidates[i:])
    # An unmarked contents list ("Madde 3 . Tasarruf ruhsatı alınması\n\nMadde 6 .
    # Yürürlüğe Giriş") gave 11/1970 a three-article split; a later start that
    # yields a longer sequence is the body.
    # The whole contents list may be there ("Madde 1 . Kısa İsim\nMadde 2 . Tefsir ..."):
    # its entries follow each other within a line; the body after it repeats the
    # numbering with text in between.
    toc_like = bool(chosen) and all(c["priority"] == 0 for c in chosen) and all(
        b["pos"] - a["pos"] <= 80 for a, b in zip(chosen, chosen[1:])
    )
    if chosen and all(c["priority"] == 0 for c in chosen) and (len(chosen) <= 3 or toc_like):
        for k in starts:
            if candidates[k]["pos"] > chosen[-1]["pos"] and candidates[k]["num"] <= chosen[0]["num"]:
                longer = _increasing_from(candidates[k:])
                if len(longer) > len(chosen) + 1 or (toc_like and len(longer) >= max(2, len(chosen) - 1)):
                    chosen = longer
                    break
    return chosen


def _increasing_from(candidates: list[dict]) -> list[dict]:
    """Keep the monotonically increasing article starts and drop TOC noise."""
    accepted: list[dict] = []
    last_num = 0
    last_suffix = 0
    for idx, cand in enumerate(candidates):
        num, suffix = cand["num"], _suffix_rank(cand["suf"])
        # An amending regulation quotes the new text of the article it
        # replaces ("5. (1) ..."); without its opening quote that bare number
        # took the place of the next real article, which has a heading
        # (tuzuk-529-2016: 1, 2, 3, "5.", 4 -> article 4 lost).
        # A quoted article may carry its heading too ("Kapalı Zarf Usulü İle
        # Teklif Kabul Etmek | 6." between articles 2 and 3, tuzuk-603-2012).
        if (
            accepted
            and num > last_num + 1
            and any(c["num"] == last_num + 1 and c["title"] and c["priority"] <= 1 for c in candidates[idx + 1 : idx + 3])
        ):
            continue
        if not accepted:
            if 1 <= num <= 3:
                accepted.append(cand)
                last_num, last_suffix = num, suffix
            continue
        if num == last_num:
            if suffix > last_suffix:
                accepted.append(cand)
                last_suffix = suffix
            continue
        # Consolidated laws skip numbers for repealed articles, so allow small
        # gaps (observed up to six in the consolidated Criminal Code).
        if last_num < num <= last_num + 10:
            accepted.append(cand)
            last_num, last_suffix = num, suffix
    return accepted


# An article that starts in the middle of a line, right after the previous
# article's last sentence: "... yapılır. İlacın Reklamı 13. İlacın reklamı
# ancak tıbbi dergilerde yapılır." (tuzuk-ilac-uretimi..., 233 such articles
# in 160 documents on 3 Dec 2026). Taken only as the very next number.
_INLINE_ARTICLE_RE = re.compile(
    r"(?<=[.:;”\"’)])[ \t]+(?P<title>(?:[A-ZÇĞİÖŞÜ][\wçğıöşü'’\-]*[ \t]+){0,5}?[A-ZÇĞİÖŞÜ][\wçğıöşü'’\-]*)"
    r"[ \t]+(?P<num>\d{1,3})\.[ \t]+(?=[A-ZÇĞİÖŞÜ(“\"])"
)
_INLINE_NOT_TITLE = {"Bu", "Ve", "İle", "Her", "Ancak", "Şu", "O", "Bir", "Söz", "Yukarıdaki", "Aşağıdaki"}
_INLINE_REF_AFTER_RE = re.compile(r"(?:madde|fıkra|fikra|bend|bent|paragraf|cetvel)", re.I)


def _inline_articles(text: str, selected: list[dict], end: Optional[int]) -> list[dict]:
    """Add the articles hidden inside the previous one: where the selected
    numbers jump (12 -> 14) or after the last article, look inside for the
    next number starting mid-line after a sentence end."""
    out: list[dict] = []
    limit = end if end is not None else len(text)
    for idx, art in enumerate(selected):
        out.append(art)
        nxt = selected[idx + 1] if idx + 1 < len(selected) else None
        stop = nxt["pos"] if nxt else limit
        cur = art
        while nxt is None or (nxt["num"] > cur["num"] + 1 and not nxt["suf"]):
            want = cur["num"] + 1
            found = None
            for m in _INLINE_ARTICLE_RE.finditer(text, cur["pos"] + 1, stop):
                title = m.group("title")
                if int(m.group("num")) != want or title.split()[0] in _INLINE_NOT_TITLE:
                    continue
                if _MADDE_BEFORE_RE.search(title) or _TRANSITIONAL_RE.match(title):
                    continue  # "Geçici Madde 3." is a transitional article, not article 3
                if _INLINE_REF_AFTER_RE.match(text, m.end()) or not _looks_like_title(title):
                    continue
                # The previous article keeps a real body, and this is not a
                # run of margin headings ("Tefsir 2. Amaç ve 3. Kapsam 4. ...",
                # tuzuk-708-2021).
                if len(text[cur["pos"] : m.start()].split()) < 8:
                    continue
                if re.search(rf"(?<![\d.]){want + 1}\.[ \t]", text[m.end() : m.end() + 60]):
                    continue
                found = {"pos": m.start("title"), "num": want, "suf": "", "title": title, "priority": 3}
                break
            if not found and nxt is not None:
                found = _relaxed_gap_article(text, cur, want, stop)
            if not found:
                break
            out.append(found)
            cur = found
    return out


# Inside a numbering gap only: the wanted number opening a subsection list, or a
# sentence, behind a heading the stricter pattern rejects:
#   "Hamilelik, 108. (1) Hamile ..." (wrapped heading ending in a comma, 7/1979)
#   "Bölüm 118 2. Bu Yasada :" (old chapter reference, Fasıl 218)
#   "(HACCP) 14. (1)", "(*) 17. (1)", "Uygulanma\nsının 25. (1)"
_GAP_ARTICLE_RE = re.compile(r"(?<![\d/.,(])(?P<num>\d{1,3})\.[ \t]+(?P<open>\(1\)|[A-ZÇĞİÖŞÜ])")
_GAP_REF_BEFORE_RE = re.compile(
    r"(?:yasa(?:nın|sının)?|madde(?:si|sinin|ler)?|fıkra(?:sı)?|sayılı|bent|bend|tüzü[ğk]\w*|ve|veya|ile|ilâ|ila|bu|en|ilk|son|%)[ \t]*$",
    re.I,
)


def _relaxed_gap_article(text: str, cur: dict, want: int, stop: int) -> Optional[dict]:
    for m in _GAP_ARTICLE_RE.finditer(text, cur["pos"] + 1, stop):
        if int(m.group("num")) != want:
            continue
        line_start = text.rfind("\n", 0, m.start()) + 1
        before = text[line_start : m.start()]
        if _GAP_REF_BEFORE_RE.search(before) or _INLINE_REF_AFTER_RE.match(text, m.end("open")):
            continue
        # a sentence about the article ("bu Yasanın 4. maddesi") is not its heading;
        # the "(1)" form needs no more, a bare capital needs a heading-like stretch
        if m.group("open") != "(1)" and not re.search(r"(?:,|\)|Bölüm \d+)[ \t]*$", before):
            continue
        if len(text[cur["pos"] : m.start()].split()) < 8:
            continue
        if re.search(rf"(?<![\d.]){want + 1}\.[ \t]", text[m.end() : m.end() + 60]):
            continue
        title = before.strip()[-80:]
        return {"pos": m.start(), "num": want, "suf": "", "title": title, "priority": 3}
    return None


# Gap and suffix recovery, after lean-kktc-law tools/extract.py (recover_gaps,
# recover_suffixes). Where the selected numbers jump by at most MAX_GAP, the
# missing numbers are looked up in order inside the previous article as
# "59. (1)" / "59. Büyük harf" (a margin heading on the number's line kept
# them out); after the last part of article N, "N A.", "N B." ... in order
# ("41/2016 25 B. Onur Kurulu ..."). A number cited as "bu Yasanın 25'inci"
# is a reference, not a start. Nothing is skipped: the first miss stops.
MAX_GAP = 5
MAX_LETTER_SKIP = 2
SUFFIX_ORDER = "ABCÇDEFGĞHIİJKLMNOÖPRSŞTUÜVYZ"
_REFERENCE_AFTER_RE = re.compile(r"[ \t]*(?:[Mm]adde|MADDE|[Ff][ıi]kra|[Bb]endi)")


def _number_end(text: str, pos: int, num: int, suf: str, title: str) -> int:
    """Offset just after "N." / "N A." that follows the heading of a candidate
    at pos (the heading may itself hold the number: "Esas Tüzüğün
    2.maddesinin değiştirilmesi | 2. Esas Tüzük ...", tuzuk-368-2011)."""
    at = text.find(title, pos, pos + 300)
    start = at + len(title) if at >= 0 else pos
    m = re.compile(rf"(?<!\d){num}[ \t]?{suf}[ \t]*\.").search(text, start, start + 120)
    return m.end() if m else pos


_GENITIVE_BEFORE_RE = re.compile(r"(?:Yasa|Tüzü|Kanun|Yönetmeli|Tebli|Anayasa)\w*[ \t]*\n?[ \t]*$")


def _embedded(num: int, letter: str = "") -> re.Pattern:
    if letter:
        # "1 A.E. 652" (Gazette number) and "11A. Maddesi" (reference) are not starts
        tail = rf"[ \t]?{letter}[ \t]*\.(?!\d)(?![ \t]*[A-ZÇĞİÖŞÜ]\.)(?![ \t]*[Mm]adde)"
    else:
        tail = r"[ \t]*\.(?!\d)"
    # after the number: "(1)", a capital, a margin note "[14/2014]" before them
    # (yasa-50-2000 m.4), or a reference opening the body ("153. 149. maddenin",
    # yasa-16-1976)
    return re.compile(
        rf"(?<![\d/.,])\b{num}{tail}\s*(?=(?:\[[\d/ ,;]+\]\s*)?(?:\(1\)|\(A\)|[“\"]?[A-ZÇĞİÖŞÜ])|\d{{1,3}}[ \t]*\.?[ \t]*['’]?[a-zçğıöşü]*[ \t]+madde)"
    )


_MADDE_BEFORE_RE = re.compile(r"(?:[Mm]adde|MADDE|Geçici|GEÇİCİ)[ \t]*$")


def _find_embedded(pat: re.Pattern, text: str, start: int, end: int, num: int) -> Optional[re.Match]:
    for m in pat.finditer(text, start, end):
        before = text[max(0, m.start() - 30) : m.start()]
        if _GENITIVE_BEFORE_RE.search(before) or _MADDE_BEFORE_RE.search(before):
            continue  # "bu Yasanın 25'inci", "Geçici Madde 2."
        # a run of margin headings: "Tefsir 2. Amaç ve 3. Kapsam 4." (tuzuk-708-2021)
        if re.search(rf"(?<![\d.]){num + 1}\.[ \t]", text[m.end() : m.end() + 60]):
            continue
        return m
    return None


_MONTHS = "Ocak|Şubat|Mart|Nisan|Mayıs|Haziran|Temmuz|Ağustos|Eylül|Ekim|Kasım|Aralık"


def _find_gap_number(text: str, start: int, end: int, num: int) -> Optional[re.Match]:
    """A missing article whose number the patterns above do not read:
    "Kural ve Koşullarının Belirlenmesi 9 (1) (A) Bu Yasa ..." (no dot,
    60/1994) or "10. 20 Aralık 1939 tarihinden sonra ...", "16. 14'üncü ve
    15'inci maddelere ..." at the start of a line (the body opens with a
    number, Fasıl 223, 19/1963). Only for a number missing between two
    articles. "25 (1) fıkrası" is a citation: a capital or "(A)" must follow."""
    undotted = re.compile(
        rf"(?<![\d/.,(\-–])\b{num}[ \t]*\(1\)[ \t]*(?=\([Aa]\)|[“\"]?[A-ZÇĞİÖŞÜ][a-zçğıöşü])(?!Madde|Fıkra|Bend)"
    )
    for m in undotted.finditer(text, start, end):
        if not _MADDE_BEFORE_RE.search(text[max(0, m.start() - 30) : m.start()]):
            return m
    return re.compile(
        rf"(?m)^{num}\.[ \t]+(?=\d{{1,2}}[ \t]+(?:{_MONTHS})\b|\d{{1,3}}['’](?:inci|nci|ıncı|ncı|uncu|ncu|üncü|ncü)\b|\d{{1,3}}\.?[ \t]+maddenin)"
    ).search(text, start, end)


def _recover_gaps(text: str, selected: list[dict], end: Optional[int]) -> list[dict]:
    out: list[dict] = []
    for idx, art in enumerate(selected):
        out.append(art)
        nxt = selected[idx + 1] if idx + 1 < len(selected) else None
        if nxt is None and not art["suf"]:
            # the article after the last one, when its number was not a
            # candidate ("Koruma\nBölüm 153 5. Bu Yasanın ...", Fasıl 257)
            m = _find_embedded(_embedded(art["num"] + 1), text, art["pos"] + 40, end if end is not None else len(text), art["num"] + 1)
            if m and not _embedded(art["num"] + 2).search(text, m.end()):
                start = _line_heading_start(text, m.start(), art["pos"])
                if start - art["pos"] >= 40:
                    out.append({"pos": start, "num": art["num"] + 1, "suf": "", "title": "", "priority": 3})
            continue
        if nxt is None or art["suf"] or nxt["suf"]:
            continue
        gap = nxt["num"] - art["num"] - 1
        if not 1 <= gap <= MAX_GAP:
            continue
        cur = art
        for num in range(art["num"] + 1, nxt["num"]):
            m, limit = _find_embedded(_embedded(num), text, cur["pos"] + 40, nxt["pos"], num), 60
            if not m:
                # these headings may be long ("Taşınmaz Eski Eserler ve Koruma Alanları ile İlgili ...")
                m, limit = _find_gap_number(text, cur["pos"] + 40, nxt["pos"], num), 140
            if not m:
                continue  # repealed or not found: look for the next number
            start = _line_heading_start(text, m.start(), cur["pos"], limit)
            if start - cur["pos"] < 40:
                continue  # would leave the previous article without a body
            cur = {"pos": start, "num": num, "suf": "", "title": "", "priority": 3}
            out.append(cur)
    return out


def _recover_lead(text: str, selected: list[dict]) -> list[dict]:
    """Articles before the first selected one: "Eşya İmalinde Mermer Kullanımına
    Kısıtlamalar. 3. (1)Kimse ..." when the selection started at 4 (yasa-fasil-141).
    From the first selected number down to 1, the last start before the article
    after it; contents-list lines are passed over (the next number follows).
    Stops at the first number not found."""
    first = selected[0]
    if first["suf"] or not 2 <= first["num"] <= MAX_GAP + 1:
        return selected
    lead: list[dict] = []
    cur_pos = first["pos"]
    for num in range(first["num"] - 1, 0, -1):
        found = None
        for m in _embedded(num).finditer(text, 0, max(0, cur_pos - 40)):
            if _find_embedded(_embedded(num), text, m.start(), m.end() + 1, num):
                found = m
        if not found:
            break
        start = _line_heading_start(text, found.start(), 0)
        lead.insert(0, {"pos": start, "num": num, "suf": "", "title": "", "priority": 3})
        cur_pos = start
    return lead + selected


def _recover_suffixes(text: str, selected: list[dict], end: Optional[int]) -> list[dict]:
    """Lettered articles the selection skipped: after N (or NA ...), the next
    letters up to the next selected article. A letter may be missing (repealed
    25A before 25B, yasa-13-1976), so up to MAX_LETTER_SKIP letters are tried
    past a miss."""
    out: list[dict] = []
    limit = end if end is not None else len(text)
    for idx, art in enumerate(selected):
        out.append(art)
        nxt = selected[idx + 1] if idx + 1 < len(selected) else None
        stop = nxt["pos"] if nxt else limit
        first = SUFFIX_ORDER.find(art["suf"][:1].upper()) + 1 if art["suf"] else 0
        # between NA and ND only B and C; after the last of N, any later letter
        last = SUFFIX_ORDER.find(nxt["suf"][:1].upper()) if nxt is not None and nxt["num"] == art["num"] and nxt["suf"] else len(SUFFIX_ORDER)
        if nxt is not None and nxt["num"] == art["num"] and not nxt["suf"]:
            continue
        cur = art
        misses = 0
        for letter in SUFFIX_ORDER[first:last]:
            m = _find_embedded(_embedded(art["num"], letter), text, cur["pos"] + 40, stop, -99)
            start = _line_heading_start(text, m.start(), cur["pos"]) if m else -1
            if not m or start - cur["pos"] < 40:
                misses += 1
                if misses > MAX_LETTER_SKIP:
                    break
                continue
            misses = 0
            cur = {"pos": start, "num": art["num"], "suf": letter, "title": "", "priority": 3}
            out.append(cur)
    return out


def _line_heading_start(text: str, pos: int, floor: int, limit: int = 60) -> int:
    """Start of the margin heading in front of a recovered number on its line
    ("Çek 73 B. (1)", "Kuş Gribi ve 59. (1)"): the line start when what stands
    before the number is a short heading, else the number itself."""
    line = text.rfind("\n", floor, pos) + 1
    head = text[max(line, floor) : pos].strip()
    if head and len(head) <= limit and not re.search(r"[.;:]\s*$", head) and head[:1].isupper():
        return max(line, floor)
    return pos


def _find_restart(text: str) -> Optional[int]:
    """Return the offset where the article numbering restarts (end of the TOC)."""
    candidates = _article_candidates(text)
    peak = 0
    for idx, cand in enumerate(candidates):
        if cand["num"] == 1 and peak >= 3:
            # TOC entries ("Geçici Madde 1. ...") sit right next to each other;
            # a real first article is followed by a substantial body.
            nxt = candidates[idx + 1]["pos"] if idx + 1 < len(candidates) else len(text)
            if nxt - cand["pos"] >= 200:
                return cand["pos"]
        peak = max(peak, cand["num"])
    return None


# An index is a small part of a law. When what would be removed is more than this
# share of the text (and long: a two-article text can be shorter than its index),
# the body went with it.
MAX_TOC_SHARE = 0.3
MAX_TOC_CHARS = 1500


def _find_short_restart(text: str, stop: int) -> Optional[int]:
    """The first article 1 after an index of three or more entries, before
    ``stop``, also when it is only "Bu Yasa, İflas Yasası olarak
    isimlendirilir." (under the 200 characters _find_restart asks for): then
    article 2 follows it and is a body itself."""
    candidates = _article_candidates(text)
    peak = 0
    for idx, cand in enumerate(candidates[:-2]):
        if cand["pos"] >= stop:
            break
        second, third = candidates[idx + 1], candidates[idx + 2]
        if cand["num"] == 1 and peak >= 3 and second["num"] == 2 and third["pos"] - second["pos"] >= 200:
            return cand["pos"]
        peak = max(peak, cand["num"])
    return None


def _toc_entry_end(text: str, start: int) -> Optional[int]:
    """End of a dense ``Madde N Başlık`` index block, if there is one.

    Consolidated laws often start with a "MADDE DİZİNİ" whose entries use a
    different layout from the body ("Madde 1 Kısa İsim" vs "Kısa İsim 1.").
    The index is a dense run of lines, so the last entry of the largest run
    marks where the body begins.
    """
    entries = [
        m
        for m in _TOC_ENTRY_RE.finditer(text, start)
        if m.end() - m.start() <= 180
    ]
    if len(entries) < 5:
        return None

    clusters: list[list[re.Match[str]]] = []
    current = [entries[0]]
    for match in entries[1:]:
        prev = current[-1]
        prev_num = int(re.search(r"\d{1,4}", prev.group(0)).group(0))
        num = int(re.search(r"\d{1,4}", match.group(0)).group(0))
        restarts = num + 2 < prev_num and prev_num > 10
        # An index has no article text between its entries; the short first
        # articles of the KKTC Anayasası (1-9, each a sentence or two) were
        # taken for one and deleted (30 Nov 2026).
        gap = text[prev.end() : match.start()]
        body_between = any(
            len(line) > 150 or (len(line) > 60 and line.rstrip().endswith((".", ";", ":")))
            for line in gap.split("\n")
        )
        if not restarts and not body_between and match.start() - prev.end() <= 300:
            current.append(match)
        else:
            clusters.append(current)
            current = [match]
    clusters.append(current)

    best = max(clusters, key=len)
    if len(best) < 5 or best[0].start() > len(text) * 0.35:
        return None
    return best[-1].end()


def _strip_toc(text: str) -> str:
    """Remove the "İÇDÜZENİ" table of contents that precedes consolidated laws."""
    marker = _TOC_MARKER_RE.search(text)
    if not marker:
        return text
    region_start = marker.end()

    body_start = _toc_entry_end(text, region_start)
    if body_start is None:
        # Consolidated PDFs put the enactment formula ("Kuzey Kıbrıs Türk
        # Cumhuriyeti Cumhuriyet Meclisi ...") after the table of contents.
        preamble = _LAW_PREAMBLE_RE.search(text, region_start)
        if preamble is not None:
            for cand in _article_candidates(text[preamble.end():]):
                body_start = cand["pos"] + preamble.end()
                break
    if body_start is None:
        # An index of headings and page numbers only (KKTC Anayasası): the first
        # "Madde 1" after it, with a sentence of its own, starts the body. The
        # restart search below took "1. maddesi" inside article 9 and dropped
        # articles 1-9 (30 Nov 2026).
        first = _article_candidates(text[region_start:])[:2]
        if first and first[0]["num"] == 1 and first[0]["priority"] == 0:
            end = region_start + (first[1]["pos"] if len(first) > 1 else len(text) - region_start)
            if any(len(line) > 80 for line in text[region_start + first[0]["pos"] : end].split("\n")):
                body_start = region_start + first[0]["pos"]
    if body_start is None:
        restart = _find_restart(text[region_start:])
        if restart is not None:
            body_start = restart + region_start
    if body_start is None:
        # TOC uses "Madde N. Title" while the body may use another layout
        # ("Kısa İsim 1. ...", "6. (1) ...").
        for cand in _article_candidates(text[region_start:]):
            if cand["priority"] >= 1:
                body_start = cand["pos"] + region_start
                break
        if body_start is None:
            for cand in _article_candidates(text[region_start:]):
                body_start = cand["pos"] + region_start
                break
        if body_start is None:
            return text

    if body_start - region_start > max(MAX_TOC_CHARS, MAX_TOC_SHARE * len(text)):
        # The restart was the numbering of a schedule ("BİRİNCİ CETVEL 1. ..."):
        # Fasıl 5 lost its articles, and the schedule's items were stored as
        # "Madde 1-28" (22 Dec 2026; also Fasıl 340 and 289).
        earlier = _find_short_restart(text[region_start:], body_start - region_start)
        if earlier is None:
            return text
        body_start = earlier + region_start

    removed = text[region_start:body_start]
    preamble = _LAW_PREAMBLE_RE.search(removed)
    if preamble is not None:
        line_start = removed.rfind("\n", 0, preamble.start()) + 1
        return text[:marker.start()] + "\n" + removed[line_start:].strip() + "\n\n" + text[body_start:]
    return text[:marker.start()] + "\n" + text[body_start:]


def _strip_toc_run(text: str) -> str:
    """Remove a table of contents that has no "İÇDÜZENİ" heading.

    TOC entries are ``Madde 12. Kısa Başlık`` lines packed closely together.
    Body articles are separated by paragraphs, so a run of at least five
    consecutive article headings within 400 characters is a TOC.
    """
    entries: list[tuple[int, int, int]] = []
    for match in _ARTICLE_RE.finditer(text):
        line_end = text.find("\n", match.start())
        if line_end < 0:
            line_end = len(text)
        line = text[match.start():line_end]
        if len(line) > 180 or not _TITLE_AFTER_ARTICLE_RE.match(line):
            continue
        entries.append((match.start(), line_end, int(match.group("num"))))

    best: list[tuple[int, int, int]] = []
    run: list[tuple[int, int, int]] = []
    for entry in entries:
        if run and entry[2] == run[-1][2] + 1 and entry[0] - run[-1][1] < 400:
            run.append(entry)
        else:
            if len(run) > len(best):
                best = run
            run = [entry]
    if len(run) > len(best):
        best = run
    if len(best) < 5 or best[0][0] > len(text) * 0.25:
        return text

    removed_start = best[0][0]
    # A TOC often starts with a bare-number entry ("1. Kısa İsim") before the
    # first "Madde 2." line; include it so it does not become article 1.
    window_start = max(0, removed_start - 300)
    window = text[window_start:removed_start]
    prior = list(
        re.finditer(r"(?m)^[ \t]*\d{1,4}\.\s+[A-ZÇĞİÖŞÜ][^\n]{0,80}$", window)
    )
    if prior:
        removed_start = window_start + prior[-1].start()
    tail_start = best[-1][1]
    candidates = _article_candidates(text[tail_start:])
    if not candidates:
        return text
    body_start = candidates[0]["pos"] + tail_start
    removed = text[removed_start:body_start]
    preamble = _LAW_PREAMBLE_RE.search(removed)
    if preamble is not None:
        line_start = removed.rfind("\n", 0, preamble.start()) + 1
        return text[:removed_start] + removed[line_start:].strip() + "\n\n" + text[body_start:]
    return text[:removed_start] + "\n" + text[body_start:]


_INDEX_HEADING_RE = re.compile(r"(?i)d[İIi]z[İIi]n|[İIi][çÇ][İIi]ndek[İIi]ler|[İIi][çÇ][ \t]*d[üÜ]zen")


def _small_index(text: str, run: list[dict], rest: list[dict], peak: int) -> bool:
    """An index of a short law: 1, 2, 3 ... with every entry a line apart,
    then the same numbers again from 1. Under a "Maddelerin Dizini" heading
    the body may lack the last numbers (Fasıl 257: index to 5, body to 4)."""
    nums = [c["num"] for c in run]
    gaps = [b["pos"] - a["pos"] for a, b in zip(run, run[1:])]
    headed = bool(_INDEX_HEADING_RE.search(text, max(0, run[0]["pos"] - 80), run[0]["pos"] + 20))
    return (
        nums == list(range(1, len(nums) + 1))
        and bool(gaps)
        and statistics.median(gaps) < 90
        and max(gaps) < 200
        and rest[0]["num"] == 1
        and max((c["num"] for c in rest), default=0) >= (peak - 2 if headed else peak)
    )


def _strip_numbered_toc(text: str) -> str:
    """Remove a table of contents written as bare numbered headings.

    mevzuat.mahkemeler.net Word files of the old Cyprus chapters (Sözleşmeler,
    Şirketler, Hukuk Muhakemeleri Usulü, Haksız Fiiller, ...) open with an
    index such as "1.\n\nKısa isim\n2. Yasanın genel yorum kuralı" with no
    "İÇDÜZENİ" heading and no "Madde" keyword, so neither _strip_toc nor
    _strip_toc_run sees it. Taken as articles, the index swallowed the real
    articles: the whole body ended up under the last index entry (audit of
    2026-11-05: 38 of 626 laws, among them Fasıl 113, 149, 6 and 148).

    The index is recognised by its shape: a run of at least ten numbered
    entries packed closely together (median gap < 150 characters), after
    which the numbering restarts at 1 or 2 and the entries are spaced like
    article bodies.
    """
    # Laws whose articles say "MADDE N" (with bodies after them) have their
    # index handled by _strip_toc / _strip_toc_run; numbered paragraphs inside
    # those articles would look like an index here (1960 Anayasası).
    keyword_starts = [m.start() for m in _ARTICLE_RE.finditer(text)] + [len(text)]
    if sum(1 for a, b in zip(keyword_starts, keyword_starts[1:]) if b - a >= 200) >= 10:
        return text
    candidates = _article_candidates(text)
    if len(candidates) < 6:
        return text
    peak = 0
    for idx, cand in enumerate(candidates):
        # a short law has a short index ("Maddelerin Dizini: 1. Kısa İsim 2.
        # Tefsir ... 6.", Fasıl 141): held to stricter tests below
        small = peak < 10
        if cand["num"] <= 2 and peak >= 3 and idx >= 3 and (not small or _small_index(text, candidates[:idx], candidates[idx:], peak)):
            run = candidates[:idx]
            gaps = [b["pos"] - a["pos"] for a, b in zip(run, run[1:])]
            following = candidates[idx : idx + 8]
            body_gaps = [b["pos"] - a["pos"] for a, b in zip(following, following[1:])]
            increasing = sum(1 for a, b in zip(run, run[1:]) if b["num"] > a["num"]) / max(1, len(run) - 1)
            body_peak = max((c["num"] for c in candidates[idx:]), default=0)
            if (
                gaps
                # An index sits at the top of the document ...
                and run[0]["pos"] < 0.2 * len(text)
                and cand["pos"] < 0.5 * len(text)
                # ... is a dense, mostly increasing list ...
                and statistics.median(gaps) < 150
                # ... without article bodies in it (an OCR tüzük whose annex
                # lists followed seven real articles lost them, 30 Nov 2026) ...
                and sum(1 for g in gaps if g > 1000) <= 0.05 * len(gaps)
                and increasing >= 0.8
                # ... and the body after it is spaced like articles and
                # numbered up to roughly where the index ended. A numbered
                # list inside an article (items 1..12, then "1." again) fails
                # these tests.
                and body_gaps
                and statistics.median(body_gaps) >= 2 * statistics.median(gaps)
                and body_peak >= 0.6 * peak
            ):
                return text[: run[0]["pos"]] + text[cand["pos"] :]
        peak = max(peak, cand["num"])
    return text


def _heading_start(text: str, pos: int, floor: int) -> int:
    """Start of the heading lines right above an article line that has none of its own.

    Up to three heading lines ("ÜÇÜNCÜ BÖLÜM", "Cumhuriyet Meclisinin Bilgi Edinme ...",
    "Genel Olarak Bilgi Edinme ve Denetleme Yetkisi") separated by blank lines;
    a line of article text above them ends the search.
    """
    line_start = text.rfind("\n", 0, pos) + 1
    if text[line_start:pos].strip():
        return pos  # the heading is already on the article's line ("Kısa İsim 1. ...")
    new_start, cursor, taken = pos, line_start, 0
    while taken < 3 and cursor > floor:
        end = cursor - 1
        while end > floor and text[end - 1] in " \t\n":
            end -= 1
        begin = text.rfind("\n", floor, end) + 1
        line = text[begin:end].strip()
        if begin <= floor or not line or not (_looks_like_title(line, max_words=12) or _SECTION_RE.match(line)):
            break
        new_start, cursor, taken = begin, begin, taken + 1
    return new_start


_DASH_START_RE = re.compile(r"(?<![\w./(-])(\d{1,3})[ \t]*-[ \t]+(?=\(1\)|[A-ZÇĞİÖŞÜ])")


def _dashed_as_dotted(text: str) -> Optional[str]:
    """The text with "N- " article starts written "N. ", when at least four of
    them run 1, 2, 3 ... (allowing gaps of one); else None."""
    starts = list(_DASH_START_RE.finditer(text))
    run, last = [], 0
    for m in starts:
        num = int(m.group(1))
        # the first ones may be "1." and "2." ("Kısa İsim 1.", "Tefsir 2.")
        if 1 <= num - last <= 2 or (not run and num <= 4):
            run.append(m)
            last = num
    if len(run) < 4:
        return None
    out, prev = [], 0
    for m in run:
        out.append(text[prev : m.start()] + m.group(1) + ". ")
        prev = m.end()
    return "".join(out) + text[prev:]


def split_articles(text: str) -> list[Chunk]:
    """Split a consolidated law text into article chunks.

    Returns an empty list when the text does not look like an article-based
    law; callers then fall back to paragraph chunking.
    """
    text = _strip_numbered_toc(_strip_toc_run(_strip_toc(normalize_margin_notes(text))))
    candidates = _article_candidates(text)
    selected = _select_article_sequence(candidates) if len(candidates) >= 2 else []
    # Articles numbered "N-" throughout ("Amaç 3- Bu Tüzüğün amacı ...", "Kapsam
    # 4- ...", tuzuk-yari-bagimsiz-hayata-gecis-evleri-tuzugu): read as "N." when
    # that gives a clearly longer sequence.
    dashed = _dashed_as_dotted(text)
    if dashed is not None:
        alt = _select_article_sequence(_article_candidates(dashed))
        if len(alt) >= len(selected) + 3:
            text, selected = dashed, alt
    if len(selected) < 2:
        return []

    selected, annex_start = _cut_annexes(text, selected)
    selected = _inline_articles(text, selected, annex_start)
    selected = _recover_suffixes(text, _recover_gaps(text, _recover_lead(text, selected), annex_start), annex_start)

    chunks: list[Chunk] = []
    preface = text[: selected[0]["pos"]].strip()
    if len(preface) > 120:
        for part in split_paragraphs(preface, kind="preamble"):
            part.ref = "Başlangıç"
            chunks.append(part)

    # A heading printed on its own line above "Madde 84" belongs to article 84,
    # not to the end of article 83 ("Yasama Dokunulmazlığı" in the Anayasa).
    starts = [cand["pos"] for cand in selected]
    for idx in range(1, len(selected)):
        if not selected[idx]["title"]:
            moved = _heading_start(text, starts[idx], selected[idx - 1]["pos"])
            # keep the previous article's text: "Madde 1\n\nKısa İsim\n\nMadde 2" is a heading of article 1
            if len(text[starts[idx - 1] : moved].strip()) >= 60:
                starts[idx] = moved
    for idx, cand in enumerate(selected):
        start = starts[idx]
        end = starts[idx + 1] if idx + 1 < len(selected) else (annex_start if annex_start is not None else len(text))
        body = text[start:end].strip()
        if len(body) < 20:
            continue
        ref = f"Madde {cand['num']}{cand['suf']}"
        parts = _split_long(body)
        for part_no, part in enumerate(parts, 1):
            chunks.append(Chunk("article", ref if len(parts) == 1 else f"{ref} ({part_no}/{len(parts)})", part))
    if annex_start is not None:
        for part in split_paragraphs(text[annex_start:], kind="annex"):
            part.ref = "Ek"
            chunks.append(part)
    return chunks


# Annexes after the last article: "EK", "Ek – 1", "EK I", "CETVEL", forms.
_ANNEX_RE = re.compile(r"(?:(?<=\n)|(?<=\s{2}))(?:E[Kk](?:[ \t]*[–\-—][ \t]*\d+|[ \t]+[IVX\d]+|[ \t]*\n)|EKLER\b|CETVEL\b|[IVX]+\.?[ \t]*CETVEL\b)")
_IN_FORCE_RE = re.compile(r"yürürlüğe\s+gir", re.I)
# The entry-into-force article proper: a "Yürürlüğe Giriş" heading or "yürürlüğe
# girer / girecektir / girmiş sayılır". "Bu Yasanın yürürlüğe girmesi üzerine" in an
# earlier article (Fasıl 302 m.41) is not one; the loose match is only a fallback.
_IN_FORCE_LOOSE_RE = re.compile(r"yürürlüğe\s+g[iı]r(?!me|iş)", re.I)
_IN_FORCE_HEAD_RE = re.compile(r"(?-i:YÜRÜRLÜĞE GİRİŞ)|yürürlüğe\s+(?:giriş[ \t]*(?:\n|\d)|(?:Giriş\s+)?g[iı]r(?:er\b|ecek|mektedir|miş))", re.I)
_FORM_FIELD_RE = re.compile(r"\.{6,}|(?:\.\s?){8,}")


_MARGIN_REF_AFTER_RE = re.compile(r"\s*(?:[IVX]+\b\s*)?(?:A\.?\s?E\b|R\.?\s?G\b|\d{1,2}[./]\d{1,2}[./]\d{2,4})")


# The opening line of an annex: "EK", "Ek-1", "BİRİNCİ CETVEL", "I. CETVEL", "ÖRNEK 1", "FORM NO. 1".
_ANNEX_HEAD_RE = re.compile(
    r"^(?:\d{1,4}[ \t]+)?(?:(?:[IVX]+\.?|BİRİNCİ|İKİNCİ|ÜÇÜNCÜ|DÖRDÜNCÜ|\d\.)[ \t]*)?"
    r"(?:E[Kk](?:LER)?(?=$|[ \t:\-–‘'\"(.]|[A-Z0-9])|CETVEL|CEDVEL|Cetvel|ÖRNEK|FORM|Form[ \t]+No)"
)
_IN_FORCE_VERB_RE = re.compile(r"yürürlüğe\s+gir(?:er|ecek|mektedir)", re.I)
# Page furniture of the consolidated PDFs, skipped before the annex heading.
_FURNITURE_TOKEN_RE = re.compile(
    r"\d{1,4}|Merkezi|Mevzuat|Dairesi|Yüksek|Mahkeme|https?://\S+|Tel:|!\[[^\]]*\]|\.+|\d\.A\.E\.\s?\d{1,4}/\d{4}"
)


def _is_furniture(line: str) -> bool:
    """Page furniture of the consolidated PDFs: page numbers, "Merkezi Mevzuat Dairesi https://... Tel: 227 17 01"."""
    return bool(line) and len(line) <= 160 and all(_FURNITURE_TOKEN_RE.fullmatch(tok) for tok in line.split())


def _form_title(line: str) -> bool:
    """An all-capitals form or table title: "MOTORLU ARAÇ DEVRETME MÜRACAAT FORMASI", not "YEDİNCİ KISIM"."""
    line = re.sub(r"^\d{1,4}[ \t]+", "", line)
    letters = [c for c in line if c.isalpha()]
    if len(line.split()) < 3 or len(letters) < 12 or re.search(r"KISIM|BÖLÜM|GEÇİCİ|MADDE", line):
        return False
    return sum(c.isupper() for c in letters) >= 0.8 * len(letters)


def _form_after_in_force(text: str, selected: list[dict], idx: int) -> Optional[int]:
    """Where an annex starts right after the entry-into-force sentence of article idx, if one does.

    Only an annex heading counts ("EK", "CETVEL", "ÖRNEK 1", "FORM NO. 1"), after page
    furniture: transitional articles, amending acts' notes or "(a) ..." paragraphs that
    follow the sentence in consolidated texts are law, not annex.
    """
    start = selected[idx]["pos"]
    end = selected[idx + 1]["pos"] if idx + 1 < len(selected) else len(text)
    # the sentence, not the "Yürürlüğe Giriş" heading
    sentence = _IN_FORCE_VERB_RE.search(text, start, end)
    if sentence is None:
        return None
    stop = text.find(".", sentence.end(), end)
    para = text.find("\n", stop if stop >= 0 else sentence.end(), end)
    if para < 0 or end - para <= 400:
        return None
    pos = para
    for _ in range(8):
        while pos < end and text[pos] in " \t\n":
            pos += 1
        line_end = text.find("\n", pos, end)
        line = text[pos : line_end if line_end >= 0 else end].strip()
        if not line:
            return None
        head = _ANNEX_HEAD_RE.match(line)
        if head is None and _form_title(line) and (
            len(_FORM_FIELD_RE.findall(text, pos, end)) >= 2 or text.count("|", pos, end) >= 6
        ):
            return pos
        if head is not None:
            # "EK III\n\nA.E. 620": a margin reference to an amending act
            return None if _MARGIN_REF_AFTER_RE.match(text, pos + head.end()) else pos
        # page furniture, or a short leftover such as the margin heading "Giriş"
        short_leftover = len(line) <= 40 and not re.match(r"\(|\d{1,4}[A-Z]?\.\s", line) and not line.endswith((".", ";", ":"))
        if not (_is_furniture(line) or short_leftover) or line_end < 0:
            return None
        pos = line_end
    return None


# "CETVEL" on a line of its own with the article it belongs to below it:
# "(Madde 2)", "(2 ve 3. maddeler)", "(9’uncu maddeye bakınız)", "MADDE 11 (1)".
_SCHEDULE_HEAD_RE = re.compile(
    r"(?m)^[ \t]*(?:[A-ZÇĞİIÖŞÜ]+[ \t]+|[IVX]+\.?[ \t]+)?(?:CETVEL|CEDVEL|Cetvel|Cedvel)[ \t]*\n\s*"
    r"(?:\([^()\n]{0,40}[Mm](?:adde|ADDE)[^\n]{0,40}|(?:MADDE|Madde)[ \t]*\d[^\n]{0,20})$"
)


def _schedule_items_as_articles(text: str, selected: list[dict]) -> Optional[tuple[int, int]]:
    """(index of the last real article, where the schedule starts) when the
    schedule's own numbering ran on as articles: Fasıl 289 has three articles,
    and items 4-6 of its schedule became "Madde 4-6"; items 12 and 13 of the
    schedule of Fasıl 340 (eleven articles) likewise (22 Dec 2026).

    Only when the numbers from 1 up to the next "article" are found between the
    heading and that article: then the article continues the schedule's list.
    A schedule without such a list, or law printed after it, is left alone.
    """
    for m in _SCHEDULE_HEAD_RE.finditer(text, selected[0]["pos"]):
        after = next((i for i, cand in enumerate(selected) if cand["pos"] > m.start()), None)
        if after is None:
            return None
        pos, stop, items, missing = m.end(), selected[after]["pos"], selected[after]["num"] - 1, 0
        for num in range(1, items + 1):
            item = re.compile(rf"(?m)^[ \t]*{num}\.(?!\d)").search(text, pos, stop)
            if item is None:
                missing += 1
            else:
                pos = item.end()
        # one number of a longer list may stand inside a line (item 8 of Fasıl 340)
        if after and items and missing <= (1 if items >= 6 else 0):
            return after - 1, m.start()
    return None


def _cut_annexes(text: str, selected: list[dict]) -> tuple[list[dict], Optional[int]]:
    """Stop the article sequence at the annexes that follow the last article.

    Forms printed after "Yürürlüğe Giriş" ("15. İşverenin adı, soyadı: ....")
    were taken as articles 15-25 of the Daimi İkamet İzni Tüzüğü (11 Nov
    2026), so their text could be cited as "Madde 15". Returns the articles up
    to the entry-into-force article, and where the annex text starts.
    """
    schedule = _schedule_items_as_articles(text, selected)
    if schedule is not None:
        return selected[: schedule[0] + 1], schedule[1]
    heads = [text[cand["pos"] : cand["pos"] + 260] for cand in selected]
    in_force_all = [idx for idx, head in enumerate(heads) if _IN_FORCE_HEAD_RE.search(head)]
    if not in_force_all:
        # "Yürürlükten Kaldırma 17. Bu Tüzüğün yürürlüğe girdiği tarihten ...": the
        # last article of a tüzük whose entry-into-force article was lost. "43. Bu
        # Yasanın yürürlüğe girdiği tarihte ..." without such a heading is not
        # (Fasıl 171, whose m.44 followed it).
        in_force_all = [
            idx
            for idx, head in enumerate(heads)
            if "Yürürlüğe Giriş" in head
            or (selected[idx].get("title", "").startswith("Yürürlü") and _IN_FORCE_LOOSE_RE.search(head))
        ]
    in_force = in_force_all[-1] if in_force_all else None
    if in_force is None:
        return selected, None
    # A form or sample contract printed right after the entry-into-force
    # sentence ran into that article, and its numbered clauses became articles
    # 12-15 of the Mimarlar Odası Vize Tüzüğü (30 Nov 2026). A clause of such a
    # contract may itself say "yürürlüğe girer", so every candidate is tried.
    for idx in in_force_all:
        cut = _form_after_in_force(text, selected, idx)
        if cut is not None:
            return selected[: idx + 1], cut
    start = selected[in_force]["pos"]
    sentence = _IN_FORCE_RE.search(text, start)
    search_from = text.find(".", sentence.end()) + 1 if sentence else start + 20
    if in_force == len(selected) - 1:
        return selected, None
    marker = _ANNEX_RE.search(text, search_from)
    # "EK III\n\nA.E. 321": a margin reference to an amending act, not an annex
    while marker and _MARGIN_REF_AFTER_RE.match(text, marker.end()):
        marker = _ANNEX_RE.search(text, marker.end())
    following = selected[in_force + 1 :]
    if marker and marker.start() <= following[0]["pos"] + 40:
        return selected[: in_force + 1], marker.start()
    # No annex heading: later "articles" that are form fields are the annex.
    def body(i: int) -> str:
        cand = selected[i]
        end = selected[i + 1]["pos"] if i + 1 < len(selected) else len(text)
        return text[cand["pos"] : end]
    forms = [i for i in range(in_force + 1, len(selected)) if _FORM_FIELD_RE.search(body(i))]
    # "Madde 11. Bu Kanunu İcra Hey'eti yürütür." right after a short in-force
    # article is law even when a later transitional article has dotted blanks
    # (Kıbrıs Türk Cemaat Kanunu 10/1961); a treaty printed after it is not.
    short_in_force = len(body(in_force)) <= 600 and in_force + 1 not in forms
    if forms and len(forms) * 2 >= len(following) and not short_in_force:
        return selected[: in_force + 1], selected[in_force + 1]["pos"]
    return selected, None


def split_paragraphs(text: str, *, limit: int = 1500, kind: str = "paragraph") -> list[Chunk]:
    paragraphs = [p.strip() for p in re.split(r"\n\s*\n", text) if p.strip()]
    chunks: list[Chunk] = []
    buf: list[str] = []
    size = 0
    for para in paragraphs:
        if len(para) > limit:
            if buf:
                chunks.append(Chunk(kind, "", "\n\n".join(buf)))
                buf, size = [], 0
            for part in _split_long(para, limit):
                chunks.append(Chunk(kind, "", part))
            continue
        if size + len(para) + 2 > limit and buf:
            chunks.append(Chunk(kind, "", "\n\n".join(buf)))
            buf, size = [], 0
        buf.append(para)
        size += len(para) + 2
    if buf:
        chunks.append(Chunk(kind, "", "\n\n".join(buf)))
    return chunks


def chunk_document(text: str, doc_type: str) -> list[Chunk]:
    text = clean_text(text)
    if not text:
        return []
    if doc_type != "karar":
        articles = split_articles(text)
        if articles:
            return articles
    return split_paragraphs(text)


_NUMBER_PATTERNS = (
    re.compile(r"\b(\d{1,4})\s*/\s*(\d{4})\b"),
    re.compile(r"\b(?:FASIL|BÖLÜM|BOLUM|CAP)\s*(\d{1,4})\b", re.I),
)
_TR_MAP = str.maketrans({"ı": "i", "İ": "i", "ş": "s", "ğ": "g", "ü": "u", "ö": "o", "ç": "c"})


def extract_number(title: str) -> Optional[str]:
    if not title:
        return None
    match = _NUMBER_PATTERNS[0].search(title)
    if match:
        return f"{int(match.group(1))}/{match.group(2)}"
    match = _NUMBER_PATTERNS[1].search(title)
    if match:
        return f"Fasıl {int(match.group(1))}"
    return None


def extract_year(title: str, number: Optional[str]) -> Optional[int]:
    if number and "/" in number:
        year_part = number.rsplit("/", 1)[1].strip()
        # Case numbers such as "E.35/19085" or typos like "20/81988" are not
        # years; only accept a four-digit 19xx/20xx suffix.
        if re.fullmatch(r"(?:19|20)\d{2}", year_part):
            return int(year_part)
    match = re.search(r"\b(19|20)\d{2}\b", title or "")
    return int(match.group(0)) if match else None


def slugify(value: str, *, max_len: int = 70) -> str:
    value = (value or "").translate(_TR_MAP)
    value = unicodedata.normalize("NFKD", value).encode("ascii", "ignore").decode("ascii")
    value = re.sub(r"[^a-zA-Z0-9]+", "-", value).strip("-").lower()
    return value[:max_len].strip("-") or "belge"


_LEADING_ZEROS = re.compile(r"(?<![0-9])0+(?=[0-9])")


def canonical_id(doc_id: str) -> str:
    """'yasa-09-1976' -> 'yasa-9-1976': the two sources write numbers with and
    without leading zeros, and the same statute was kept twice (12 Nov 2026).
    Mirrored in packages/core/src/titles.ts (canonicalDocId)."""
    return _LEADING_ZEROS.sub("", doc_id)


def make_doc_id(prefix: str, number: Optional[str], title: str, fallback: str = "") -> str:
    if number:
        return canonical_id(f"{prefix}-{slugify(number, max_len=24)}")
    if fallback:
        return f"{prefix}-{slugify(fallback, max_len=24)}"
    return f"{prefix}-{slugify(title, max_len=60)}"


def normalize_title(title: str) -> str:
    return fold_tr(clean_text(title)).strip()


def truncate(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    cut = text.rfind(" ", 0, limit)
    return text[: cut if cut > limit * 0.6 else limit].rstrip() + "…"


# Consolidated texts open with the list of amending laws. The wording varies:
#   "(11/1985; ... ve 25/2026 sayılı Değişiklik Yasaları ile değiştirilmiş ve
#    birleştirilmiş şekliyle)"
#   "(31/1982 ve 14/1991 sayılı Yasalar İle Değiştirilmiş ve Birleştirilmiş Şekli)"
#   "(30/2014, 34/2020 ve 8/2025 Sayılı Değişiklik Yasaları İle Birleştirilmiş Şekli)"
#   "[(22.04.1982 – R.G.30 – EK III – A.E. 161) ve (...) Sayılı Tüzükler ile
#    Birleştirilmiş Şekli]"  (regulations: amendments cited by date)
# Matching runs on the Turkish-folded text (same length as the original), so
# İ/ı/Ş casing does not matter.
_CONSOLIDATION = (
    re.compile(r"\(([^()]{0,4000}?)\bsayili\b[^()]{0,160}?birlestirilmis\s+sekl"),
    re.compile(r"\[([^\[\]]{0,4000}?)\bsayili\b[^\[\]]{0,160}?birlestirilmis\s+sekl"),
)
# Fallback for headers with nested parentheses, e.g. "(15.2.2002 – R.G. 17 – EK
# III – A.E. 85 Sayılı Tüzüğün, 22.7.2011 – ... ) Sayılı Tüzükle Birleştirilmiş
# Şekli)": take the paragraph that ends at the anchor.
_ANCHOR = re.compile(r"\bsayili\b[^\n]{0,160}?birlestirilmis\s+sekl")
_LAW_NUMBER = re.compile(r"(?<![\d/.])(\d{1,3})\s*/\s*((?:19|20)\d{2})(?!\d)")
_DATE = re.compile(r"(?<!\d)(\d{1,2})\.(\d{1,2})\.((?:19|20)\d{2})(?!\d)")


def parse_consolidation(text: str) -> Optional[dict]:
    """Amendments named in a consolidated text's header, oldest first.

    Returns ``{"through": "25/2026", "amendments": [...], "count": n}``; for
    regulations whose amendments are cited by date, ``through`` is the latest
    date (YYYY-MM-DD). None when the text carries no such header (not
    consolidated, or never amended).
    """
    head = clean_text(text or "")[:8000]
    folded = fold_tr(head).lower()
    match = None
    for pattern in _CONSOLIDATION:
        candidate = pattern.search(folded)
        if candidate and (match is None or candidate.start() < match.start()):
            match = candidate
    if match:
        span = head[match.start(1) : match.end()]
    else:
        anchor = _ANCHOR.search(folded)
        if not anchor:
            return None
        start = max(folded.rfind("\n\n", 0, anchor.start()) + 1, anchor.start() - 2500)
        span = head[start : anchor.end()]
    numbers: list[tuple[int, int]] = []
    for number, year in _LAW_NUMBER.findall(span):
        key = (int(year), int(number))
        if key not in numbers:
            numbers.append(key)
    if numbers:
        amendments = [f"{n}/{y}" for y, n in sorted(numbers)]
    else:
        dates = sorted({f"{y}-{int(m):02d}-{int(d):02d}" for d, m, y in _DATE.findall(span)})
        if not dates:
            return None
        amendments = dates
    return {"through": amendments[-1], "amendments": amendments, "count": len(amendments)}
