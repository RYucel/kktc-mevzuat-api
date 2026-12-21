import importlib.util
from pathlib import Path

import pytest

spec = importlib.util.spec_from_file_location("kpatch", Path(__file__).resolve().parents[2] / "scripts" / "kaggle_ocr_targets_patch.py")
kpatch = importlib.util.module_from_spec(spec)
spec.loader.exec_module(kpatch)


def code(src: str) -> dict:
    return {"cell_type": "code", "metadata": {}, "outputs": [], "execution_count": None, "source": src.splitlines(keepends=True)}


def notebook() -> dict:
    guard = "DEAD_IDS = set()\nif True:\n    _pdf_ids = set()\n    _done = set()\n    _left = _pdf_ids - _done - DEAD_IDS\n"
    select = "def file_url(r):\n    return r['pdf_url']\npdfs = [r for r in missing if True]\n"
    full = "by_id = {safe_id(r): r for r in pdfs}\n"
    return {"cells": [code(guard), {"cell_type": "markdown", "source": ["x"]}, code(select), code(full)]}


def test_patch_once() -> None:
    nb = notebook()
    assert kpatch.patch(nb) is True
    srcs = ["".join(c["source"]) for c in nb["cells"]]
    assert "_pdf_ids |= _ocr_target_ids()" in srcs[0] and "def _ocr_target_ids" in srcs[0]
    assert "pdfs = pdfs + _extra" in srcs[3]
    for s in (srcs[0], srcs[3]):
        compile(s, "cell", "exec")
    assert kpatch.patch(nb) is False


def test_unexpected_notebook_is_left_alone() -> None:
    nb = notebook()
    nb["cells"][0]["source"] = ["print('başka')\n"]
    with pytest.raises(SystemExit):
        kpatch.patch(nb)
