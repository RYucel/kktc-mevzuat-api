"""Which text a few mahkemeler .doc laws get on this machine, and why.

On the 18-19 Dec 2026 refreshes (runner image ubuntu-26.04 20261207) about
96 laws fell from `soffice-pdftotext-layout` to the plain `soffice` text,
with the same LibreOffice and poppler versions as before (image 20261111).
The same files pick the layout text on Ubuntu 24.04 with LibreOffice 24.2.
This prints the tools, the fonts LibreOffice will substitute, and each
candidate's article quality, so two runners can be compared.

Usage (from crawler/): python ../scripts/diag_doc_extraction.py
"""
from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "crawler"))

from kktc.config import MAHKEMELER_BASE  # type: ignore[attr-defined]
from kktc.http import MahkemelerClient
from kktc import sources

FILES = ["/Yasalar/11-1970.doc", "/Yasalar/18-1978.doc", "/Yasalar/89-2007.doc"]


def sh(*cmd: str) -> str:
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=60).stdout.strip()
    except Exception as exc:  # pragma: no cover - diagnostics only
        return f"({exc})"


def main() -> int:
    print("soffice:", shutil.which("soffice"), sh("soffice", "--version"))
    print("pdftotext:", shutil.which("pdftotext"), sh("sh", "-c", "pdftotext -v 2>&1 | head -1"))
    for family in ("Times New Roman", "Arial", "Courier New", "Tahoma"):
        print(f"fc-match {family!r}:", sh("fc-match", family))
    client = MahkemelerClient(MAHKEMELER_BASE)
    client.login()
    worse = 0
    for path in FILES:
        data = client.get(path).content
        txt = sources._extract_one(path, data)
        pdf = sources._doc_to_pdf(data, ".doc")
        layout = sources._pdftotext_layout(pdf) if pdf else ""
        q_txt = sources.article_quality(txt.get("text") or "")
        q_layout = sources.article_quality(layout) if layout else None
        chosen = sources.extract_document_text(path, data, articles=True)
        print(f"{path}: pdf {len(pdf)} bytes; soffice {q_txt}; layout {q_layout}; chosen {chosen['method']}")
        if pdf:
            import tempfile
            with tempfile.NamedTemporaryFile(suffix=".pdf") as f:
                f.write(pdf)
                f.flush()
                print("  pdffonts:", " | ".join(line.split()[0] for line in sh("pdffonts", f.name).splitlines()[2:]))
            print("  layout head:", repr(layout[:300]))
        if chosen["method"] != "soffice-pdftotext-layout":
            worse += 1
    print(f"{worse} of {len(FILES)} files without the layout text")
    return 0


if __name__ == "__main__":
    sys.exit(main())
