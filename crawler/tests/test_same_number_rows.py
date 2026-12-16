"""Rows of one source that share a number (lean-kktc-law check, 16 Dec 2026)."""
from kktc import sources


def _row(pkey, number, title, *, typ="tuzuk", pdf="", content=""):
    return {
        "type": typ,
        "title": title,
        "number": number,
        "source": "mahkemeler",
        "source_url": f"https://mevzuat.mahkemeler.net/x?Pkey={pkey}",
        "pdf_url": pdf,
        "content": content,
        "extra": {"pkey": pkey},
    }


def _ids(docs):
    return sorted(d["_id"] for d in docs)


def test_numberless_regulations_keep_their_own_ids():
    rows = [
        _row(4452, "Birleştirilmiş", "2003 Oteller Tüzüğü"),
        _row(5178, "Birleştirilmiş", "Besin Katkı Maddeleri Tüzüğü"),
        _row(4389, "DÜZELTME", "Ateşli Silahlar Ruhsat ve Harçları Tüzüğü"),
        _row(4618, "Düzeltme", "Başka Bir Tüzük"),
    ]
    assert _ids(sources.merge_documents([rows])) == ["tuzuk-p4389", "tuzuk-p4452", "tuzuk-p4618", "tuzuk-p5178"]


def test_other_document_with_the_same_number_is_kept():
    rows = [
        _row(7140, "12/2024", "Satış Tüzüğü"),
        _row(7141, "12/2024", "Satış (Değişiklik) Tüzüğü"),
    ]
    docs = sources.merge_documents([rows])
    assert _ids(docs) == ["tuzuk-12-2024", "tuzuk-12-2024-p7141"]


def test_same_document_listed_twice_keeps_the_row_with_the_file():
    rows = [
        _row(36, "49/2014", "Örnek Yasası", typ="yasa"),
        _row(35, "49/2014", "Örnek Yasası", typ="yasa", pdf="https://mevzuat.mahkemeler.net/49-2014.doc"),
    ]
    (doc,) = sources.merge_documents([rows])
    assert doc["_id"] == "yasa-49-2014"
    assert doc["pdf_url"].endswith("49-2014.doc")
    assert doc["extra"]["pkey"] == 35


def test_the_other_source_still_merges():
    gov = {"type": "yasa", "title": "ÖRNEK YASASI", "number": "49/2014", "source": "gov", "source_url": "g", "pdf_url": "g.pdf", "content": "", "extra": {}}
    (doc,) = sources.merge_documents([[_row(35, "49/2014", "Örnek Yasası", typ="yasa")], [gov]])
    assert doc["source"] == "gov" and len(doc["sources"]) == 2


def test_english_row_and_same_file_are_the_same_document():
    rows = [
        _row(706, "Fasıl 44", "Soruşturma Komisyonları Yasası", typ="yasa"),
        _row(707, "Fasıl 44", "Commissions of InquiryLaw", typ="yasa"),
    ]
    assert _ids(sources.merge_documents([rows])) == ["yasa-fasil-44"]
    a = _row(6941, "1035-2023", "Elektronik Haberleşme Yasası Telsiz (Değişiklik) Tüzüğü")
    b = _row(6943, "1035-2023", "Telsiz Tüzüğü")
    a["extra"]["dosya"] = b["extra"]["dosya"] = "1035-2023.pdf"
    assert _ids(sources.merge_documents([[a, b]])) == ["tuzuk-1035-2023"]


def test_amending_regulation_under_the_base_number_is_its_own_document():
    rows = [_row(5645, "194/2007", "2007 Boğazköy Kamu Sağlığı (Değişiklik) Tüzüğü"), _row(5646, "194/2007", "2007 Boğazköy Kamu Sağlığı Tüzüğü")]
    assert _ids(sources.merge_documents([rows])) == ["tuzuk-194-2007", "tuzuk-194-2007-p5646"]
