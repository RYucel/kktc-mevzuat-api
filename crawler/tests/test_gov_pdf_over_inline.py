"""A government PDF is read even when mahkemeler.net carries inline text for the same law."""
from kktc import cli, sources


def _mah(content):
    return {"type": "yasa", "title": "Kamu Görevlileri Yasası", "number": "7/1979", "year": 1979,
            "source": "mahkemeler", "source_url": "https://m/1", "pdf_url": "https://m/1.doc", "content": content}


def _gov():
    return {"type": "yasa", "title": "Kamu Görevlileri Yasası", "number": "7/1979", "year": 1979,
            "source": "gov", "source_url": "https://gov/7-1979.pdf", "pdf_url": "https://gov/7-1979.pdf", "content": ""}


INLINE = "Kısa İsim 1. Bu Yasa, Kamu Görevlileri Yasası olarak isimlendirilir.\n\nTefsir 2. Bu Yasada tanımlar uygulanır.\n"
PDF = INLINE + "\nKadroların ayırımı 3. Kadrolar, atanma ve yükselme amaçları için ayrılır.\n"


def test_inline_text_moves_aside_in_either_order():
    for order in ((_mah(INLINE), _gov()), (_gov(), _mah(INLINE))):
        (doc,) = sources.merge_documents([[d] for d in order])
        assert doc["source"] == "gov"
        assert not doc.get("content")
        assert doc["extra"]["inline_text"] == INLINE


def test_build_prefers_the_government_pdf(monkeypatch):
    (doc,) = sources.merge_documents([[_mah(INLINE)], [_gov()]])
    monkeypatch.setattr(cli, "_read_text_cache", lambda url: {"text": PDF, "status": "full", "method": "pypdf", "extractor": 3})
    assert cli._content_for(dict(doc, extra=dict(doc["extra"]))) == PDF
    # the current text wins even when it splits into fewer articles
    monkeypatch.setattr(cli, "_read_text_cache", lambda url: {"text": INLINE[:60], "status": "full", "method": "pypdf", "extractor": 3})
    assert cli._content_for(dict(doc, extra=dict(doc["extra"]))) == INLINE[:60]
    monkeypatch.setattr(cli, "_read_text_cache", lambda url: None)
    d = dict(doc, extra=dict(doc["extra"]))
    assert cli._content_for(d) == INLINE
    assert "inline_text" not in d["extra"]  # not carried into extra_json
