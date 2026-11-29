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


def markdown_to_text(markdown: str) -> str:
    """Model markdown -> plain text: keep the words, table cells and line breaks."""
    text = _FENCE.sub("", markdown or "")
    text = _DROP_BLOCKS.sub("\n", text)
    text = _CELL_END.sub(" | ", text)
    text = _ROW_END.sub("\n", text)
    text = _TAG.sub(" ", text)
    text = _HEADING.sub("", text)
    text = text.replace("**", "").replace("__", "")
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
        text = "\n\n".join(t for t in texts if t).strip()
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
