"""Adapters for the two official KKTC sources.

* mevzuat.gov.ct.tr - Merkezi Mevzuat Dairesi, consolidated/current PDFs.
* mevzuat.mahkemeler.net - Mahkemeler Mevzuat Bilgi Sistemi, catalogue,
  full text of many laws and all published court decisions.
"""

from __future__ import annotations

import html
import json
import logging
import re
import time
import urllib.parse
from html.parser import HTMLParser
from pathlib import Path
from typing import Any, Iterable, Optional

from .config import (
    CATALOG_DIR,
    GOV_BASE,
    GOV_CATEGORIES,
    GOV_TIMEOUT,
    MAHKEMELER_BASE,
    RAW_DIR,
    TEXT_DIR,
)
from .http import HttpClient, MahkemelerClient
from .textproc import (
    clean_pdf_pages,
    clean_text,
    extract_number,
    extract_year,
    make_doc_id,
    normalize_title,
    slugify,
    split_articles,
)

log = logging.getLogger(__name__)

GOV_CATEGORY_URLS = {
    "ANAYASA": "/MEVZUAT/ANAYASA",
    "YASALAR": "/MEVZUAT/YASALAR",
    "TÜZÜKLER": "/MEVZUAT/TÜZÜKLER",
    "YÖNETMELİKLER": "/MEVZUAT/YÖNETMELİKLER",
    "EMİRNAMELER": "/MEVZUAT/EMİRNAMELER",
    "KARARNAMELER": "/MEVZUAT/KARARNAMELER",
    "ULUSLARARASI-ANDLAŞMALAR": "/MEVZUAT/ULUSLARARASI-ANDLAŞMALAR",
}

# Categories that currently contain documents. Keeping the full mapping means
# new categories are picked up automatically when the site adds them.
ACTIVE_GOV_CATEGORIES = ("ANAYASA", "YASALAR", "TÜZÜKLER")


class _AnchorParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.anchors: list[tuple[str, str]] = []
        self._href: Optional[str] = None
        self._buf: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, Optional[str]]]) -> None:
        if tag.lower() == "a":
            self._href = dict(attrs).get("href")
            self._buf = []

    def handle_data(self, data: str) -> None:
        if self._href is not None:
            self._buf.append(data)

    def handle_endtag(self, tag: str) -> None:
        if tag.lower() == "a" and self._href is not None:
            text = " ".join("".join(self._buf).split())
            self.anchors.append((self._href, text))
            self._href = None
            self._buf = []


def _parse_anchors(page: str) -> list[tuple[str, str]]:
    parser = _AnchorParser()
    parser.feed(page)
    return parser.anchors


def _is_document_link(href: str) -> bool:
    path = urllib.parse.urlparse(href).path.lower()
    return path.endswith((".pdf", ".doc", ".docx", ".rtf"))


def _clean_title(text: str) -> str:
    text = html.unescape(text)
    text = re.sub(r"\s+", " ", text).strip(" -–—|")
    return text


def _source_date_from_filename(url: str) -> Optional[str]:
    name = urllib.parse.unquote(urllib.parse.urlparse(url).path.rsplit("/", 1)[-1])
    # e.g. "25-1993 YURTTASLIK YASASI 13_10_2026.pdf"
    matches = re.findall(r"(?<!\d)(\d{1,2})[_-](\d{1,2})[_-](\d{4}|\d{2})(?!\d)", name)
    for day, month, year in reversed(matches):
        year_int = int(year) + (2000 if len(year) == 2 else 0)
        try:
            if 1 <= int(day) <= 31 and 1 <= int(month) <= 12 and 1950 <= year_int <= 2100:
                return f"{year_int:04d}-{int(month):02d}-{int(day):02d}"
        except ValueError:
            continue
    return None


def _number_from_file(title: str, url: str) -> str:
    """The title with the number its file carries, when the two disagree.

    The site lists 18/2009 (Av Yasası) as "8/2009 SAYILI ..." while the file is
    "18-2009 Av ve Avla ...pdf", the courts' copy is 18/2009 and decisions cite
    18/2009: our answers cited a law number that is not this law's. Only the
    same year and a number that lost its first digit(s) count as this slip.
    """
    said = re.match(r"\s*0*(\d{1,3})/((?:19|20)\d{2})(?=\s+SAYILI)", title)
    name = urllib.parse.unquote(url.rsplit("/", 1)[-1])
    file = re.match(r"0*(\d{1,3})\s*[-_]\s*((?:19|20)\d{2})(?!\d)", name)
    if not said or not file or said.group(2) != file.group(2) or said.group(1) == file.group(1):
        return title
    if not file.group(1).endswith(said.group(1)):
        log.warning("gov: title says %s, file says %s/%s: %s", said.group(0).strip(), file.group(1), file.group(2), name)
        return title
    return f"{file.group(1)}/{file.group(2)}" + title[said.end():]


def crawl_gov(client: Optional[HttpClient] = None, *, categories: Iterable[str] = ACTIVE_GOV_CATEGORIES) -> list[dict[str, Any]]:
    client = client or HttpClient(GOV_BASE, verify=False, timeout=GOV_TIMEOUT)
    docs: list[dict[str, Any]] = []
    for category in categories:
        url = GOV_BASE + urllib.parse.quote(GOV_CATEGORY_URLS[category])
        log.info("gov: %s", url)
        page = client.get(url).text
        by_href: dict[str, str] = {}
        for href, label in _parse_anchors(page):
            if not href or not _is_document_link(href):
                continue
            absolute = urllib.parse.urljoin(url, href)
            label = _clean_title(label)
            # The DNN pages sometimes split a title across two anchors that
            # point at the same file. Keep the longest label.
            if len(label) > len(by_href.get(absolute, "")):
                by_href[absolute] = label
        for absolute, title in by_href.items():
            doc_type = GOV_CATEGORIES[category]
            title = _number_from_file(title, absolute)
            number = extract_number(title)
            docs.append(
                {
                    "type": doc_type,
                    "title": title,
                    "number": number,
                    "year": extract_year(title, number),
                    "date": None,
                    "language": "tr",
                    "source": "gov",
                    "source_url": absolute,
                    "pdf_url": absolute,
                    "content": "",
                    "extra": {
                        "category": category,
                        "source_updated": _source_date_from_filename(absolute),
                    },
                }
            )
        log.info("gov: %s -> %d documents", category, len(by_href))
    dedup: dict[str, dict[str, Any]] = {}
    for doc in docs:
        dedup.setdefault(doc["pdf_url"], doc)
    return list(dedup.values())


def _mahkemeler_abs(link: str) -> str:
    """Absolute mahkemeler.net file URL without its random cache-buster.

    The API adds "?rnd=NNNNN" to every DownloadLink, a new number on each
    request. Kept, it changed pdf_url and sources_json of 10,390 of 10,595
    documents on every run, so the incremental D1 export rewrote them all
    (diagnosed 2026-11-09), and it missed the text cache, which is keyed by
    URL. The files are served without it.
    """
    if not link:
        return ""
    url = urllib.parse.urljoin(MAHKEMELER_BASE + "/", link)
    parts = urllib.parse.urlsplit(url)
    if not parts.query:
        return url
    query = [(k, v) for k, v in urllib.parse.parse_qsl(parts.query, keep_blank_values=True) if k.lower() != "rnd"]
    return urllib.parse.urlunsplit(parts._replace(query=urllib.parse.urlencode(query)))


def crawl_mahkemeler_yasa(client: MahkemelerClient) -> list[dict[str, Any]]:
    docs: list[dict[str, Any]] = []
    start = 0
    total = None
    while total is None or start < total:
        payload = client.grid(
            "/MEVZUAT/Yasa/LoadDataForGrid",
            {
                "start": start,
                "length": 500,
                "Numara": "",
                "YasaAd": "",
                "YasaMetin": "",
                "YasaTurPkey": "",
            },
        )
        total = int(payload.get("recordsTotal") or 0)
        rows = payload.get("data") or []
        if not rows:
            break
        for row in rows:
            title = _clean_title(row.get("YasaAd") or "")
            number = (row.get("Numara") or "").strip() or extract_number(title)
            language = "en" if (row.get("DilAd") or "").lower().startswith("ingiliz") else "tr"
            content = clean_text(row.get("YasaMetin") or "")
            docs.append(
                {
                    "type": "yasa",
                    "title": title,
                    "number": number or None,
                    "year": extract_year(title, number),
                    "date": None,
                    "language": language,
                    "source": "mahkemeler",
                    "source_url": f"{MAHKEMELER_BASE}/MEVZUAT/Yasa/Duzenle?YasaPkey={row.get('Pkey')}",
                    "pdf_url": _mahkemeler_abs(row.get("DownloadLink") or ""),
                    "content": content,
                    "extra": {
                        "pkey": row.get("Pkey"),
                        "dosya": row.get("DosyaAd"),
                        "yasa_turu": row.get("YasaTurPkey"),
                    },
                }
            )
        log.info("mahkemeler yasa: %d/%s", min(start + len(rows), total), total)
        start += len(rows)
        time.sleep(0.2)
    return docs


def crawl_mahkemeler_tuzuk(client: MahkemelerClient) -> list[dict[str, Any]]:
    docs: list[dict[str, Any]] = []
    start = 0
    total = None
    while total is None or start < total:
        payload = client.grid(
            "/MEVZUAT/Enstruman/LoadDataForGrid",
            {
                "start": start,
                "length": 500,
                "TurPkey": "",
                "UstSayi": "",
                "AltSayi": "",
                "Ad": "",
                "Yasa": "",
                "AmmeEnstrumanNo": "",
                "AmmeEnstrumanTur": "",
            },
        )
        total = int(payload.get("recordsTotal") or 0)
        rows = payload.get("data") or []
        if not rows:
            break
        for row in rows:
            title = _clean_title(row.get("Ad") or "")
            number = (row.get("AmmeEnstrumanNo") or "").strip() or extract_number(title)
            date = (row.get("ResmiGazeteTarih") or "")[:10] or None
            docs.append(
                {
                    "type": "tuzuk" if (row.get("TurGorunumAd") or "Tüzük").lower().startswith("tüz") else (row.get("TurGorunumAd") or "tuzuk").lower(),
                    "title": title,
                    "number": number or None,
                    "year": row.get("Yil") or extract_year(title, number),
                    "date": date,
                    "language": "tr",
                    "source": "mahkemeler",
                    "source_url": f"{MAHKEMELER_BASE}/MEVZUAT/Enstruman/Duzenle?EnstrumanPkey={row.get('Pkey')}",
                    "pdf_url": _mahkemeler_abs(row.get("DownloadLink") or ""),
                    "content": "",
                    "extra": {
                        "pkey": row.get("Pkey"),
                        "dosya": row.get("DosyaAd"),
                        "tur": row.get("AmmeEnstrumanTur"),
                        "yasa": row.get("Yasa"),
                        "ust_sayi": row.get("UstSayi"),
                        "alt_sayi": row.get("AltSayi"),
                    },
                }
            )
        log.info("mahkemeler tuzuk: %d/%s", min(start + len(rows), total), total)
        start += len(rows)
        time.sleep(0.2)
    return docs


def crawl_mahkemeler_karar(client: MahkemelerClient) -> list[dict[str, Any]]:
    docs: list[dict[str, Any]] = []
    start = 0
    total = None
    seen: set[int] = set()
    while total is None or start < total:
        payload = client.grid(
            "/MEVZUAT/Karar/LoadDataForGrid",
            {
                "start": start,
                "length": 500,
                "AnaTurPkey": "",
                "TurPkey": "",
                "Yild": "",
                "Yile": "",
                "Dnumara": "",
                "Enumara": "",
                "Taraflar": "",
                "Konu": "",
                "YasaMadde": "",
                "Ozet": "",
                "KararMetin": "",
                "Siralama": "",
            },
        )
        total = int(payload.get("recordsTotal") or 0)
        rows = payload.get("data") or []
        if not rows:
            break
        for row in rows:
            pkey = row.get("Pkey")
            if pkey in seen:
                continue
            seen.add(int(pkey))
            date = (row.get("Tarih") or "")[:10] or None
            court = _clean_title(row.get("TurGorunumAd") or "")
            docs.append(
                {
                    "type": "karar",
                    "title": _decision_title(row, court),
                    "number": _decision_number(row),
                    "year": row.get("Yile") or (int(date[:4]) if date else None),
                    "date": date,
                    "language": "tr",
                    "source": "mahkemeler",
                    "source_url": f"{MAHKEMELER_BASE}/MEVZUAT/Karar/Duzenle?KararPkey={pkey}",
                    "pdf_url": _mahkemeler_abs(row.get("DownloadLink") or ""),
                    "content": clean_text(row.get("KararMetin") or ""),
                    "court": court or None,
                    "parties": _clean_title(row.get("Taraflar") or "") or None,
                    "subject": _clean_title(row.get("Konu") or "") or None,
                    "summary": _clean_title(row.get("Ozet") or "") or None,
                    "extra": {
                        "pkey": pkey,
                        "dosya": row.get("DosyaAd"),
                        "yasa_madde": _clean_title(row.get("YasaMadde") or "") or None,
                        "tur_eski": row.get("TurEski"),
                        "eklenme": (row.get("EklenmeTarih") or "")[:10] or None,
                        "enumara": row.get("Enumara"),
                        "yile": row.get("Yile"),
                        "dnumara": row.get("Dnumara"),
                        "yild": row.get("Yild"),
                    },
                }
            )
        log.info("mahkemeler karar: %d/%s", min(start + len(rows), total), total)
        start += len(rows)
        time.sleep(0.2)
    return docs


def _decision_number(row: dict[str, Any]) -> Optional[str]:
    en, yil = row.get("Enumara"), row.get("Yile")
    dn, dy = row.get("Dnumara"), row.get("Yild")
    if en and yil:
        return f"E.{en}/{yil}"
    if dn and dy:
        return f"D.{dn}/{dy}"
    return None


def _decision_title(row: dict[str, Any], court: str) -> str:
    parties = _clean_title(row.get("Taraflar") or "")
    number = _decision_number(row)
    subject = _clean_title(row.get("Konu") or "")
    bits = [court or "Mahkeme Kararı"]
    if number:
        bits.append(number)
    if parties:
        bits.append(parties)
    title = " - ".join(bits)
    if subject:
        title += f" ({subject})"
    return title[:300]


def save_catalog(name: str, docs: list[dict[str, Any]]) -> Path:
    path = CATALOG_DIR / f"{name}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "saved_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "count": len(docs),
        "documents": docs,
    }
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    log.info("wrote %s (%d documents)", path, len(docs))
    return path


def load_catalog(name: str) -> list[dict[str, Any]]:
    path = CATALOG_DIR / f"{name}.json"
    if not path.exists():
        return []
    payload = json.loads(path.read_text(encoding="utf-8"))
    return payload.get("documents", [])


def _text_cache_path(url: str) -> Path:
    import hashlib

    return TEXT_DIR / f"{hashlib.sha1(url.encode('utf-8')).hexdigest()}.json"


def _read_text_cache(url: str) -> Optional[dict[str, Any]]:
    path = _text_cache_path(url)
    if not path.exists():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return None


def _write_text_cache(url: str, payload: dict[str, Any]) -> None:
    path = _text_cache_path(url)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")


# Version of the text extraction. Bump it when the extraction changes in a way
# that should reach already cached texts: revalidation runs then extract the
# downloaded file again even when its bytes did not change, and history.py
# stores the new text as a fresh baseline instead of reporting an amendment.
#   1: pypdf / soffice txt / python-docx
#   2: for legislation, the better of that and `pdftotext -layout` (a .doc via
#      soffice -> PDF), judged by the article split: pypdf and soffice drop the
#      margin column where consolidated texts print the article number and
#      heading (KTFD Anayasası: 0 articles with pypdf, 139 with pdftotext;
#      lean-kktc-law issue #154: 135 of 229 lost articles back on 157 documents)
#   3: same candidates, but gaps are counted up to the highest article number any
#      candidate reaches. Version 2 counted each text against its own highest
#      number, so a text that lost the LAST article (often "Tüzük yapma yetkisi",
#      right before the schedules) had no gap there and could win: Fasıl 302
#      m.43 and Fasıl 171 m.44 disappeared, leaving every regulation made under
#      them pointing at a missing article. On the 157 + 60 measured documents:
#      articles 5025 -> 5111, documents losing their last article 10 -> 5.
#   4: for a PDF with a margin column (the Merkezi Mevzuat Dairesi consolidated
#      texts), the body text without it (margin.py): amendment numbers out of
#      the sentences, side headings in front of the article, header and footer
#      dropped; used unless its article split has more gaps than version 3's
#      choice. On the 327 mevzuat.gov.ct.tr PDFs (18 Dec 2026): 292 use it,
#      articles 9711 -> 9718, footer lines 7665 -> 963, margin amendment
#      numbers in the text 2427 -> 268, bare "N/YYYY" not followed by "sayılı"
#      17096 -> 4146 (the rest are real references and the 29 PDFs that keep
#      version 3's text).
#   5: the .doc -> PDF conversion uses a LibreOffice profile of its own and is
#      tried twice. In the version 4 refresh it failed silently for about 96
#      laws on the CI runner, which fell back to the soffice txt (fewer
#      articles; yasa-11-1970: 2 articles instead of 6).
#   6: footer lines with their page number ("14 Merkezi Mevzuat Dairesi") are
#      dropped anywhere in the lowest quarter of a page; on letter-size PDFs
#      they sat above the bottom band and stayed in about 1190 chunks.
#   7: the footer "N Merkezi Mevzuat Dairesi https://mevzuat.gov.ct.tr/" is
#      also removed from texts without the margin split (pypdf, -layout,
#      copies of the PDFs): 543 passages in 37 documents on 20 Dec 2026.
EXTRACTOR_VERSION = 7


def _pdftotext_layout(pdf: bytes) -> str:
    """`pdftotext -layout` text (poppler-utils), page breaks kept as form feeds."""
    import shutil
    import subprocess
    import tempfile
    from pathlib import Path as _Path

    if not shutil.which("pdftotext"):
        return ""
    with tempfile.TemporaryDirectory() as tmp:
        src = _Path(tmp) / "input.pdf"
        src.write_bytes(pdf)
        try:
            result = subprocess.run(
                ["pdftotext", "-enc", "UTF-8", "-layout", str(src), "-"],
                check=True,
                capture_output=True,
                timeout=300,
            )
        except Exception as exc:  # pragma: no cover - depends on poppler
            log.debug("pdftotext failed: %s", exc)
            return ""
    return clean_pdf_pages(result.stdout.decode("utf-8", errors="replace").split("\f"))


def _doc_to_pdf(data: bytes, suffix: str) -> bytes:
    """A .doc/.rtf converted to PDF by LibreOffice, so pdftotext can read its layout."""
    import shutil
    import subprocess
    import tempfile
    from pathlib import Path as _Path

    binary = shutil.which("soffice") or shutil.which("libreoffice")
    if not binary or not shutil.which("pdftotext"):
        return b""
    with tempfile.TemporaryDirectory() as tmp:
        src = _Path(tmp) / f"input{suffix}"
        src.write_bytes(data)
        out = _Path(tmp) / "input.pdf"
        # A profile of its own: the default one can still be locked by the
        # soffice that just made the txt, and then the conversion fails
        # silently (96 laws lost their layout text in the 18 Dec 2026 refresh).
        profile = (_Path(tmp) / "profile").as_uri()
        for attempt in (1, 2):
            try:
                subprocess.run([binary, f"-env:UserInstallation={profile}", "--headless", "--convert-to", "pdf",
                                "--outdir", tmp, str(src)], check=True, capture_output=True, timeout=300)
            except Exception as exc:  # pragma: no cover
                log.warning("soffice -> pdf failed (attempt %d): %s", attempt, exc)
            if out.exists() and out.stat().st_size:
                return out.read_bytes()
        log.warning("soffice -> pdf gave no PDF; keeping the soffice text")
        return b""


def article_numbers(text: str) -> set[int]:
    """Article numbers the split finds in a text."""
    nums = set()
    for chunk in split_articles(clean_text(text)):
        m = re.match(r"Madde (\d+)", chunk.ref or "")
        if chunk.kind == "article" and m:
            nums.add(int(m.group(1)))
    return nums


def article_quality(text: str, upto: int | None = None) -> tuple[int, int]:
    """(article numbers missing between 1 and ``upto``, -articles): smaller is better.

    ``upto`` defaults to the text's own highest number; _choose passes the
    highest number any candidate reaches, so losing the last article counts.
    A text whose split finds no article at all ranks last.
    """
    nums = article_numbers(text)
    if not nums:
        return (10**6, 0)
    top = max(upto or 0, max(nums))
    return (len(set(range(1, top + 1)) - nums), -len(nums))


def _choose(payload: dict[str, Any], alternatives: list[tuple[str, str]]) -> dict[str, Any]:
    """Keep the payload's text unless an alternative splits into articles with fewer gaps."""
    cands = [(str(payload.get("method")), payload.get("text") or "")] + [(m, t) for m, t in alternatives if t]
    nums = {m: article_numbers(t) for m, t in cands}
    upto = max((max(n) for n in nums.values() if n), default=0)

    def q(m: str) -> tuple[int, int]:
        n = nums[m]
        return (10**6, 0) if not n else (len(set(range(1, max(upto, max(n)) + 1)) - n), -len(n))

    quality = {m: list(q(m)) for m, _ in cands}
    base_m = cands[0][0]
    best_q, best = q(base_m), None
    for method, text in cands[1:]:
        if q(method) < best_q:
            best_q, best = q(method), (method, text)
    if best:
        payload = dict(payload, method=best[0], text=best[1], status="full" if len(best[1]) >= 300 else payload.get("status"))
    payload["quality"] = quality
    return payload


def _prefer_margin_split(payload: dict[str, Any], data: bytes) -> dict[str, Any]:
    """The text without the margin column (extractor 4), unless the PDF has no
    margin column or that text splits into articles with more gaps."""
    from .margin import split_pdf

    try:
        split = split_pdf(data)
    except Exception as exc:  # pragma: no cover - depends on PDFs
        log.debug("margin split failed: %s", exc)
        return payload
    if split.body_start is None:
        return payload
    text = clean_pdf_pages(split.pages)
    current = payload.get("text") or ""
    nums_new, nums_old = article_numbers(text), article_numbers(current)
    upto = max([max(n) for n in (nums_new, nums_old) if n] or [0])

    def q(nums: set[int]) -> tuple[int, int]:
        return (10**6, 0) if not nums else (len(set(range(1, max(upto, max(nums)) + 1)) - nums), -len(nums))

    quality = dict(payload.get("quality") or {})
    quality["pdftotext-bbox-margin"] = list(q(nums_new))
    payload = dict(payload, quality=quality, margin={"body_start": split.body_start, "lines": len(split.margin)})
    if q(nums_new) <= q(nums_old):
        payload.update(method="pdftotext-bbox-margin", text=text, status="full" if len(text) >= 300 else payload.get("status"))
    return payload


def extract_document_text(url: str, data: bytes, *, articles: bool = False) -> dict[str, Any]:
    """Extract text from PDF/DOCX/DOC bytes. Returns a cache payload.

    ``articles``: the document is legislation; also try ``pdftotext -layout``
    and keep whichever text splits into articles with fewer gaps (see
    EXTRACTOR_VERSION). Court decisions keep the single fast extraction.
    """
    payload = _extract_one(url, data)
    if articles and payload.get("status") not in ("error", "unsupported"):
        lower = urllib.parse.urlparse(url).path.lower()
        if lower.endswith(".pdf") or data[:4] == b"%PDF":
            payload = _choose(payload, [("pdftotext-layout", _pdftotext_layout(data))])
            payload = _prefer_margin_split(payload, data)
        elif lower.endswith(".doc") or lower.endswith(".rtf"):
            pdf = _doc_to_pdf(data, ".rtf" if lower.endswith(".rtf") else ".doc")
            payload = _choose(payload, [("soffice-pdftotext-layout", _pdftotext_layout(pdf) if pdf else "")])
        if payload.get("text"):
            payload["text"] = strip_mmd_footer(payload["text"])
    payload["extractor"] = EXTRACTOR_VERSION
    return payload


# The Merkezi Mevzuat Dairesi page footer as the text extractors leave it when
# the margin split is not used (pypdf, pdftotext -layout) or in copies of those
# PDFs elsewhere: "14 Merkezi Mevzuat Dairesi https://mevzuat.gov.ct.tr/ Tel:
# 227 17 01", on a line of its own or ending a line of the body. The office
# name followed by its address never occurs as legal text. A footer followed
# by more text on its line stays: that text can be a margin heading the
# article splitter reads ("… Tel: 227 17 01 Geçici Madde" in the TCM Temel
# Kurallar: alone on its line it cost 18 of 20 articles).
_MMD_FOOTER = re.compile(
    r"[ \t]*(?:\b\d{1,4}[ \t]+)?Merkezi Mevzuat Dairesi\s+https?://mevzuat\.gov\.ct\.tr/?(?:[ \t]+Tel:?[ \t]*227[ \t]*17[ \t]*01)?[ \t]*(?=\n|$)"
)


def strip_mmd_footer(text: str) -> str:
    """Remove the page footer; a footer alone on its line leaves no empty line behind.

    The head of the text (first 300 characters) is left alone: the article
    splitter's table-of-contents test reads the first lines, and without the
    first page's footer the TCM Temel Kurallar lost 18 of its 20 articles.
    """
    head, text = text[:300], text[300:]
    text = re.sub(r"(?m)^" + _MMD_FOOTER.pattern + r"\n?", "", text)
    text = _MMD_FOOTER.sub(" ", text)
    text = head + text
    text = re.sub(r"[ \t]+\n", "\n", text)
    return re.sub(r"\n{3,}", "\n\n", text)


def _extract_one(url: str, data: bytes) -> dict[str, Any]:
    """The single fast extraction (extractor 1)."""
    lower = urllib.parse.urlparse(url).path.lower()
    if lower.endswith(".pdf") or data[:4] == b"%PDF":
        try:
            import io

            from pypdf import PdfReader

            reader = PdfReader(io.BytesIO(data))
            pages = [(page.extract_text() or "") for page in reader.pages]
            text = clean_pdf_pages(pages)
            return {
                "status": "full" if len(text) >= 300 else "scanned",
                "method": "pypdf",
                "pages": len(pages),
                "text": text,
            }
        except Exception as exc:  # pragma: no cover - depends on PDFs
            return {"status": "error", "method": "pypdf", "error": str(exc), "text": ""}
    if lower.endswith(".docx"):
        try:
            import io

            import docx

            document = docx.Document(io.BytesIO(data))
            text = clean_text("\n\n".join(p.text for p in document.paragraphs))
            return {"status": "full" if text else "empty", "method": "python-docx", "text": text}
        except Exception as exc:  # pragma: no cover
            return {"status": "error", "method": "python-docx", "error": str(exc), "text": ""}
    if lower.endswith(".doc") or lower.endswith(".rtf"):
        return _extract_legacy_doc(url, data)
    return {"status": "unsupported", "method": None, "text": ""}


def _extract_legacy_doc(url: str, data: bytes) -> dict[str, Any]:
    """Best-effort extraction for old .doc files.

    LibreOffice (soffice) or catdoc is used when available. Neither is a
    Python dependency, so the crawler still works without them: such
    documents are indexed by metadata and linked to the official file.
    """
    import shutil
    import subprocess
    import tempfile
    from pathlib import Path as _Path

    suffix = ".doc" if url.lower().split("?")[0].endswith(".doc") else ".rtf"
    with tempfile.TemporaryDirectory() as tmp:
        src = _Path(tmp) / f"input{suffix}"
        src.write_bytes(data)
        if shutil.which("soffice") or shutil.which("libreoffice"):
            binary = shutil.which("soffice") or shutil.which("libreoffice")
            try:
                subprocess.run(
                    [binary, "--headless", "--convert-to", "txt:Text", "--outdir", tmp, str(src)],
                    check=True,
                    capture_output=True,
                    timeout=120,
                )
                out = _Path(tmp) / "input.txt"
                if out.exists():
                    text = clean_text(out.read_text(encoding="utf-8", errors="ignore"))
                    return {"status": "full" if text else "empty", "method": "soffice", "text": text}
            except Exception as exc:  # pragma: no cover
                log.debug("soffice failed for %s: %s", url, exc)
        if shutil.which("catdoc"):
            try:
                result = subprocess.run(
                    ["catdoc", "-w", str(src)],
                    check=True,
                    capture_output=True,
                    timeout=120,
                )
                text = clean_text(result.stdout.decode("utf-8", errors="ignore"))
                return {"status": "full" if text else "empty", "method": "catdoc", "text": text}
            except Exception as exc:  # pragma: no cover
                log.debug("catdoc failed for %s: %s", url, exc)
    return {"status": "unsupported", "method": None, "text": ""}


def _sha256(data: bytes) -> str:
    import hashlib

    return hashlib.sha256(data).hexdigest()


def _redownload(
    url: str, cached: dict[str, Any], client: HttpClient, max_bytes: int, *, articles: bool = False
) -> Optional[dict[str, Any]]:
    """Download the file again and compare its bytes with the cached copy.

    Most mevzuat.gov.ct.tr files (275 of 324 in October 2026) carry no date in
    their name, so an amendment can replace a file under the same URL. The whole
    collection is about 150 MB, so every file is fetched each week and compared
    by SHA-256; HTTP headers are not relied on.

    Returns a fresh payload when the content changed, otherwise None (the
    cached text stays). A cache entry made before fingerprints existed only
    records the fingerprint; its text is not re-extracted, so a newer PDF
    library cannot show up as an amendment. The one exception is a cached text
    made by an older EXTRACTOR_VERSION (legislation only): it is extracted again
    from the same bytes, and history.py records that as a new baseline.
    """
    try:
        response = client.get(url)
    except Exception as exc:  # pragma: no cover - network failures
        log.warning("re-download failed for %s: %s; keeping cached text", url, exc)
        return None
    data = response.content
    digest = _sha256(data)
    previous = cached.get("sha256")
    outdated = articles and (cached.get("extractor") or 1) < EXTRACTOR_VERSION
    if previous == digest and not outdated:
        return None
    if not previous and not outdated:
        cached["sha256"] = digest
        cached["bytes"] = len(data)
        _write_text_cache(url, cached)
        return None
    if previous == digest or not previous:
        log.info("re-extracting with extractor %d: %s", EXTRACTOR_VERSION, url)
    else:
        log.info("changed on server: %s (%d -> %d bytes)", url, cached.get("bytes") or 0, len(data))
    return _payload_from(url, data, max_bytes, articles=articles)


def _payload_from(url: str, data: bytes, max_bytes: int, *, articles: bool = False) -> dict[str, Any]:
    if len(data) > max_bytes:
        payload: dict[str, Any] = {"status": "too_large", "method": None, "text": ""}
    else:
        payload = extract_document_text(url, data, articles=articles)
    payload["bytes"] = len(data)
    payload["sha256"] = _sha256(data)
    return payload


def _retryable(cached: dict[str, Any]) -> bool:
    """A cached download error worth trying again: anything but a 404.

    Without this a single failed download (a timeout, a 5xx while the site was
    busy) is cached and every later full-text run skips the file for good. A
    404 means the file is gone from mahkemeler.net, so it is not retried.
    """
    return cached.get("status") == "error" and "HTTP 404" not in (cached.get("error") or "")


# Legislation is split into articles; only these get the article-aware extraction.
ARTICLE_TYPES = {"yasa", "tuzuk", "anayasa"}


def fetch_text_for(
    doc: dict[str, Any],
    client: HttpClient,
    *,
    force: bool = False,
    revalidate: bool = False,
    retry_errors: bool = False,
    max_bytes: int = 80 * 1024 * 1024,
) -> dict[str, Any]:
    url = doc.get("pdf_url") or doc.get("source_url") or ""
    if not url:
        return {"status": "metadata", "method": None, "text": ""}
    articles = (doc.get("type") or "yasa") in ARTICLE_TYPES
    if not force:
        cached = _read_text_cache(url)
        if cached is not None and retry_errors and _retryable(cached):
            cached = None  # an earlier failure (timeout, 5xx) is tried once more
        if cached is not None:
            if revalidate and cached.get("status") == "error":
                cached = None  # a failed download is retried on revalidation runs
            elif not (revalidate and cached.get("text")):
                return cached
        if cached is not None:
            fresh = _redownload(url, cached, client, max_bytes, articles=articles)
            if fresh is None:
                return cached
            _write_text_cache(url, fresh)
            return fresh
    try:
        response = client.get(url)
        payload = _payload_from(url, response.content, max_bytes, articles=articles)
        _write_text_cache(url, payload)
        return payload
    except Exception as exc:  # pragma: no cover - network failures
        log.warning("text extraction failed for %s: %s", url, exc)
        payload = {"status": "error", "method": None, "error": str(exc), "text": ""}
        _write_text_cache(url, payload)
        return payload


def merge_documents(catalogs: Iterable[list[dict[str, Any]]]) -> list[dict[str, Any]]:
    """Merge documents from different sources, preferring official consolidated text.

    A document is considered the same when its type and number match (for
    example ``yasa`` + ``1/1998``). The government copy wins for title, text
    and primary URL; mahkemeler metadata is kept in ``sources``.
    """
    merged: dict[str, dict[str, Any]] = {}
    zero_padded = 0  # copies joined only because of canonical_id (report)
    split_off = 0  # same number, other document of the same source: own id
    retained = 0  # same document listed twice by a source: the row with the file kept
    for docs in catalogs:
        for doc in docs:
            doc = dict(doc)
            doc["type"] = doc.get("type") or "yasa"
            number = doc.get("number")
            pkey = (doc.get("extra") or {}).get("pkey")
            if doc["type"] == "karar":
                # Court decisions frequently share a case number; the row key is
                # the only stable identity.
                base_id = (
                    f"karar-{slugify(str(number), max_len=24)}-{pkey}"
                    if number and pkey
                    else (f"karar-{pkey}" if pkey else make_doc_id("karar", None, doc.get("title", "")))
                )
            else:
                # A "number" with no digit ("Birleştirilmiş", "DÜZELTME") names no
                # document: 19 consolidated regulations came down to one id
                # (16 Dec 2026). The title tells them apart.
                # The row key (EnstrumanPkey) tells them apart: tuzuk-p4452.
                if number and not re.search(r"\d", str(number)):
                    base_id = f"{doc['type']}-p{pkey}" if pkey else make_doc_id(doc["type"], None, doc.get("title", ""))
                else:
                    base_id = make_doc_id(
                        doc["type"],
                        number,
                        doc.get("title", ""),
                        fallback=str(pkey or ""),
                    )
            if doc.get("language") == "en" and not base_id.endswith("-en"):
                base_id += "-en"
            existing = merged.get(base_id)
            if existing is not None and doc["type"] != "karar":
                clash = _same_source_clash(existing, doc)
                if clash == "duplicate":
                    # The same document listed twice by one source (49/2014: a row
                    # without a file and one with it): keep the row that has the file.
                    if (doc.get("pdf_url") or doc.get("content")) and not (existing.get("pdf_url") or existing.get("content")):
                        _take_row(existing, doc)
                        retained += 1
                    continue
                if clash == "other":
                    # A different document with the same number (61/2024 amending
                    # rules, two Satış Tüzükleri 2024, 6/1961): its own id.
                    base_id = f"{base_id}-p{pkey}"
                    split_off += 1
                    existing = merged.get(base_id)
            if existing is None:
                doc["_id"] = base_id
                doc["sources"] = [_source_ref(doc)]
                merged[base_id] = doc
                continue
            # Same document from the other source.
            if number and slugify(str(number), max_len=24) != slugify(str(existing.get("number") or ""), max_len=24):
                zero_padded += 1
            existing.setdefault("sources", []).append(_source_ref(doc))
            for key in ("court", "parties", "subject", "summary", "date", "year", "number"):
                if not existing.get(key) and doc.get(key):
                    existing[key] = doc[key]
            existing.setdefault("extra", {})
            for key, value in (doc.get("extra") or {}).items():
                existing["extra"].setdefault(key, value)
            if doc.get("source") == "gov":
                # Government consolidated text is authoritative.
                existing["title"] = doc.get("title") or existing.get("title")
                existing["source"] = "gov"
                existing["source_url"] = doc.get("source_url") or existing.get("source_url")
                existing["pdf_url"] = doc.get("pdf_url") or existing.get("pdf_url")
                if doc.get("content"):
                    existing["content"] = doc["content"]
                elif doc.get("pdf_url") and existing.get("content"):
                    # mahkemeler.net's inline text (YasaMetin) would otherwise stand in for
                    # the government PDF, which is then never read: 7/1979 kept a text
                    # missing m.57-58, 99-100 and 106. The government copy is the current one;
                    # the inline text is only a fallback when the PDF yields no text.
                    existing["extra"]["inline_text"] = existing.pop("content")
                existing["extra"].update({k: v for k, v in (doc.get("extra") or {}).items() if v})
            elif doc.get("content") and existing.get("source") == "gov" and existing.get("pdf_url") and not existing.get("content"):
                existing.setdefault("extra", {})["inline_text"] = doc["content"]
            elif not existing.get("content") and doc.get("content"):
                existing["content"] = doc["content"]
            existing["_id"] = base_id
    if zero_padded:
        log.info("merged %d copies whose numbers differ only in leading zeros", zero_padded)
    if split_off or retained:
        log.info("same-number rows of one source: %d kept under their own id, %d duplicates replaced by the row with the file", split_off, retained)
    return list(merged.values())


def _same_source_clash(existing: dict[str, Any], doc: dict[str, Any]) -> Optional[str]:
    """None when doc may be merged into existing (the other source's copy, or the
    same row again); "duplicate" when the same source lists the same title under
    another row; "other" when it lists a different document under the same id."""
    pkey = (doc.get("extra") or {}).get("pkey")
    source = doc.get("source")
    if not pkey or not source:
        return None
    rows = [ref for ref in existing.get("sources") or [] if ref.get("source") == source and ref.get("pkey")]
    if not rows or any(str(ref["pkey"]) == str(pkey) for ref in rows):
        return None
    # The same file under two rows is one document whatever the titles say
    # (1035-2023: "Elektronik Haberleşme Yasası Telsiz (Değişiklik) Tüzüğü" and
    # "Telsiz (Değişiklik) Tüzüğü", both 1035-2023.pdf).
    files = {str(ref.get("dosya") or "").lower() for ref in rows} | {str((existing.get("extra") or {}).get("dosya") or "").lower()}
    if str((doc.get("extra") or {}).get("dosya") or "").lower() in files - {""}:
        return "duplicate"
    titles = [existing.get("title") or ""] + [ref.get("title") or "" for ref in rows if ref.get("title")]
    if any(same_title(t, doc.get("title") or "") for t in titles):
        return "duplicate"
    return "other"


# Words that do not tell two titles of one number apart ("2007 Paşaköy Belediyesi
# İhale Tüzüğü" / "Paşaköy Belediyesi İhale Tüzüğü"; "KKTC ..." / "Kuzey Kıbrıs
# Türk Cumhuriyeti ...").
_TITLE_NOISE = {
    "tuzugu", "tuzuk", "nizamnamesi", "nizamname", "yasasi", "yasa", "kanunu", "kanun",
    "ve", "ile", "hakkinda", "sayili", "belediyesi", "belediye", "no", "kktc", "kuzey", "kibris", "turk",
    "cumhuriyeti", "federe", "devleti", "devletinde", "cemaat", "meclisi",
}
_ENGLISH_TITLE = re.compile(r"(?i)(?:\b|[a-z])(law|low|laws|code|ordinance|regulations?|rules|order|act|property)\b")
_TURKISH_TITLE = re.compile(r"(?i)yasa|kanun|t[üu]z[üu]k|emirname|nizamname|y[öo]netmeli")


def _title_words(title: str) -> list[str]:
    folded = re.sub(r"^\s*\d{4}\s+", "", normalize_title(title))
    return [w for w in re.sub(r"[^a-z0-9 ]", " ", folded).split() if len(w) > 1 and not w.isdigit() and w not in _TITLE_NOISE]


def _english(title: str) -> bool:
    """'Advocates Law', 'Commissions of InquiryLaw', 'Peace and Order (Preservatiôiı) Law'."""
    return bool(_ENGLISH_TITLE.search(title or "")) and not _TURKISH_TITLE.search(title or "")


def same_title(a: str, b: str) -> bool:
    """Whether two rows of one source under one number name the same document:
    an English translation row (mahkemeler lists 'Advocates Law' under Fasıl 2
    next to 'Avukatlar Yasası'), the same words with or without the year or the
    'KKTC' prefix, or with a space more ('Taş Ocakları' / 'Taşocakları'). A
    consolidated copy ('... Tüzüğü Birleştirilmiş') is another document."""
    if _english(a) or _english(b):
        return True
    wa, wb = _title_words(a), _title_words(b)
    if ("birlestirilmis" in wa) != ("birlestirilmis" in wb):
        return False
    # an amending regulation is not the one it amends
    if bool({"degisiklik", "deg"} & set(wa)) != bool({"degisiklik", "deg"} & set(wb)):
        return False
    wa = [w for w in wa if w not in ("degisiklik", "deg")]
    wb = [w for w in wb if w not in ("degisiklik", "deg")]
    if not wa or not wb:
        return normalize_title(a) == normalize_title(b)
    if "".join(wa) == "".join(wb):
        return True
    sa, sb = set(wa), set(wb)
    return len(sa & sb) / len(sa | sb) >= 0.5


def _take_row(existing: dict[str, Any], doc: dict[str, Any]) -> None:
    """Replace a same-source row without a file by the one with it."""
    pkey = (doc.get("extra") or {}).get("pkey")
    for ref in existing.get("sources") or []:
        if ref.get("source") == doc.get("source"):
            ref.update(_source_ref(doc))
            break
    if existing.get("source") == doc.get("source"):
        for key in ("source_url", "pdf_url", "content"):
            if doc.get(key):
                existing[key] = doc[key]
        existing.setdefault("extra", {}).update({k: v for k, v in (doc.get("extra") or {}).items() if v})
        existing["extra"]["pkey"] = pkey


def _source_ref(doc: dict[str, Any]) -> dict[str, Any]:
    return {
        "source": doc.get("source"),
        "url": doc.get("source_url"),
        "pdf_url": doc.get("pdf_url"),
        "pkey": (doc.get("extra") or {}).get("pkey"),
        "title": doc.get("title"),
        "dosya": (doc.get("extra") or {}).get("dosya"),
    }


def attach_texts(
    docs: list[dict[str, Any]],
    client: HttpClient,
    *,
    limit: int = 0,
    types: Optional[set[str]] = None,
    force: bool = False,
) -> int:
    """Download and cache text for documents that only have a file URL."""
    done = 0
    for doc in docs:
        if limit and done >= limit:
            break
        if types and doc.get("type") not in types:
            continue
        if doc.get("content") and len(doc["content"]) > 500:
            continue
        if not doc.get("pdf_url"):
            continue
        payload = fetch_text_for(doc, client, force=force)
        if payload.get("text"):
            doc["content"] = payload["text"]
            doc.setdefault("extra", {})["extraction"] = {
                "status": payload.get("status"),
                "method": payload.get("method"),
                "bytes": payload.get("bytes"),
                "extractor": payload.get("extractor") or 1,
            }
            done += 1
            log.info("text %s (%s, %d chars)", doc.get("_id"), payload.get("status"), len(payload["text"]))
    return done
