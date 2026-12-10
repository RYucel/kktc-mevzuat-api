from __future__ import annotations

from kktc import sources
from kktc.sources import EXTRACTOR_VERSION, _choose, _redownload, article_quality

FULL = "\n\n".join(f"Başlık {n}\n{n}. (1) Bu maddenin kuralları uygulanır ve ayrıntılar burada yazılıdır." for n in range(1, 9))
# pypdf-like: the margin column with numbers 4 and 5 is lost
GAPPY = "\n\n".join(
    (f"Başlık {n}\n{n}. (1) Bu maddenin kuralları uygulanır ve ayrıntılar burada yazılıdır." if n not in (4, 5)
     else "(1) Bu maddenin kuralları uygulanır ve ayrıntılar burada yazılıdır.")
    for n in range(1, 9)
)


def test_article_quality_counts_gaps() -> None:
    assert article_quality(FULL)[0] == 0
    assert article_quality(GAPPY)[0] == 2
    assert article_quality("düz metin, madde yok") == (10**6, 0)


def test_choose_keeps_text_with_fewer_gaps() -> None:
    better = _choose({"method": "pypdf", "text": GAPPY, "status": "full"}, [("pdftotext-layout", FULL)])
    assert better["method"] == "pdftotext-layout" and better["text"] == FULL
    assert better["quality"]["pypdf"][0] == 2 and better["quality"]["pdftotext-layout"][0] == 0
    kept = _choose({"method": "pypdf", "text": FULL, "status": "full"}, [("pdftotext-layout", GAPPY)])
    assert kept["method"] == "pypdf"  # a tie or a worse alternative keeps the original


class _Resp:
    def __init__(self, content: bytes) -> None:
        self.content = content


class _Client:
    def __init__(self, content: bytes) -> None:
        self.content = content

    def get(self, url: str) -> _Resp:
        return _Resp(self.content)


def test_outdated_extractor_is_extracted_again_from_same_bytes(monkeypatch) -> None:
    data = b"%PDF-same-bytes"
    digest = sources._sha256(data)
    monkeypatch.setattr(sources, "extract_document_text",
                        lambda url, d, articles=False: {"status": "full", "method": "x", "text": FULL, "extractor": EXTRACTOR_VERSION})
    cached = {"status": "full", "method": "pypdf", "text": GAPPY, "sha256": digest, "bytes": len(data)}
    fresh = _redownload("https://e.invalid/a.pdf", cached, _Client(data), 10**9, articles=True)
    assert fresh is not None and fresh["extractor"] == EXTRACTOR_VERSION
    # court decisions (articles=False) and up-to-date entries are left alone
    assert _redownload("https://e.invalid/a.pdf", cached, _Client(data), 10**9, articles=False) is None
    current = dict(cached, extractor=EXTRACTOR_VERSION)
    assert _redownload("https://e.invalid/a.pdf", current, _Client(data), 10**9, articles=True) is None


# the last article (often the regulation-making power) lost in one candidate
NO_LAST = "\n\n".join(f"Başlık {n}\n{n}. (1) Bu maddenin kuralları uygulanır ve ayrıntılar burada yazılıdır." for n in range(1, 8))
ONE_GAP = "\n\n".join(
    (f"Başlık {n}\n{n}. (1) Bu maddenin kuralları uygulanır ve ayrıntılar burada yazılıdır." if n != 3
     else "(1) Bu maddenin kuralları uygulanır ve ayrıntılar burada yazılıdır.")
    for n in range(1, 9)
)


def test_losing_the_last_article_counts_as_a_gap() -> None:
    # v2 ranked NO_LAST (0 gaps up to 7) above ONE_GAP (1 gap up to 8); both miss one article,
    # so the tie goes to the original text, which keeps the last article
    kept = _choose({"method": "pypdf", "text": ONE_GAP, "status": "full"}, [("pdftotext-layout", NO_LAST)])
    assert kept["method"] == "pypdf"
    assert kept["quality"]["pdftotext-layout"][0] == 1
