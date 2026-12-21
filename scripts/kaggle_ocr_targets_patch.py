"""Teach the Kaggle OCR notebook to also read ``ocr-targets.json`` (idempotent).

The notebook (kaggle-ocr.yml's KERNEL) reads only PDFs without text
(``text_status = metadata``). ``kktc ocr-targets`` lists scanned PDFs whose own
OCR layer misses article numbers; data.yml publishes the list in the
``history`` release. This script edits the pulled notebook in place:

* the guard cell counts the targets as work, so a finished archive
  (full_complete.json) does not stop the run while targets are left;
* a new cell after the sample-selection cell adds the targets to ``pdfs``,
  which the full-archive cell turns into jobs (documents already in
  ``full/`` on Hugging Face are skipped as before).

Exits non-zero, changing nothing, if the notebook no longer looks as expected.
Usage: python scripts/kaggle_ocr_targets_patch.py nb/<notebook>.ipynb
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

MARK = "# [ocr-targets]"
URL = "https://github.com/RYucel/kktc-mevzuat-api/releases/download/history/ocr-targets.json"

LOAD = f'''{MARK} kktc-mevzuat-api scripts/kaggle_ocr_targets_patch.py
def _ocr_target_ids():
    import json as _j, urllib.request as _u
    try:
        with _u.urlopen("{URL}", timeout=60) as _r:
            return {{str(t["doc_id"]).replace("/", "_") for t in _j.load(_r)["targets"]}}
    except Exception as _e:
        print("ocr-targets okunamadı:", _e)
        return set()
'''

GUARD_ANCHOR = "    _left = _pdf_ids - _done - DEAD_IDS\n"
GUARD_NEW = (
    "    " + MARK + " metni olup madde numarası eksik taranmış PDF'ler de iş sayılır\n"
    "    _pdf_ids |= _ocr_target_ids()\n" + GUARD_ANCHOR
)

TARGET_CELL = LOAD + '''
_targets = _ocr_target_ids()
_have = {str(r["id"]).replace("/", "_") for r in pdfs}
_extra = [r for r in catalog if str(r["id"]).replace("/", "_") in _targets - _have and file_url(r).lower().split("?")[0].endswith(".pdf")]
pdfs = pdfs + _extra
print(f"ocr-targets: {len(_targets)} hedef, {len(_extra)} belge iş listesine eklendi")
'''


def patch(nb: dict) -> bool:
    """Returns True if the notebook changed."""
    cells = nb["cells"]
    src = lambda c: "".join(c.get("source") or [])
    if any(MARK in src(c) for c in cells):
        return False
    guard = next((i for i, c in enumerate(cells) if c["cell_type"] == "code" and GUARD_ANCHOR in src(c)), None)
    select = next(
        (i for i, c in enumerate(cells) if c["cell_type"] == "code" and "pdfs = [r for r in missing" in src(c) and "def file_url" in src(c)),
        None,
    )
    full = next((i for i, c in enumerate(cells) if c["cell_type"] == "code" and "by_id = {safe_id(r): r for r in pdfs}" in src(c)), None)
    if guard is None or select is None or full is None or not (guard < select < full):
        raise SystemExit(f"notebook beklenen biçimde değil (guard={guard}, select={select}, full={full}); değişiklik yapılmadı")
    g = src(cells[guard]).replace(GUARD_ANCHOR, GUARD_NEW, 1)
    g = g.replace("DEAD_IDS = set()\n", "DEAD_IDS = set()\n" + LOAD, 1)
    cells[guard]["source"] = g.splitlines(keepends=True)
    cells.insert(select + 1, {"cell_type": "code", "metadata": {}, "execution_count": None, "outputs": [],
                              "source": TARGET_CELL.splitlines(keepends=True)})
    return True


def main() -> None:
    path = Path(sys.argv[1])
    nb = json.loads(path.read_text(encoding="utf-8"))
    changed = patch(nb)
    if changed:
        path.write_text(json.dumps(nb, ensure_ascii=False, indent=1), encoding="utf-8")
    print("notebook güncellendi" if changed else "notebook zaten güncel")


if __name__ == "__main__":
    main()
