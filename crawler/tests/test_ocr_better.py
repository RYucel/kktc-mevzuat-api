from kktc import cli


def body(nums: list[int]) -> str:
    return "\n\n".join(f"Başlık {n}\n{n}. Bu madde {n} numaralı kuralı koyar ve uygulanır." for n in nums)


def entry(text: str) -> dict:
    return {"text": text, "models": ["m"], "pages": 3, "empty_pages": 0, "looped_pages": 0}


def doc(**kw) -> dict:
    d = {"_id": "tuzuk-619-2006", "type": "tuzuk", "source": "mahkemeler", "pdf_url": "https://x/st619-2006.pdf",
         "extra": {"extraction": {"method": "pypdf"}}}
    d.update(kw)
    return d


def test_ocr_with_fewer_gaps_replaces_the_text_layer() -> None:
    own = body([1, 2, 3, 4, 5, 6, 7, 9, 11, 12])
    ocr_text = body(list(range(1, 13)))
    d = doc()
    out = cli._better_ocr(d, own, {"tuzuk-619-2006": entry(ocr_text)})
    assert out == ocr_text
    ex = d["extra"]["extraction"]
    assert ex["method"] == "ocr" and ex["replaced"] == "pypdf" and ex["gaps_before"] == 2 and ex["gaps_after"] == 0


def test_worse_or_equal_ocr_keeps_the_own_text() -> None:
    own = body(list(range(1, 13)))
    for ocr_text in (body([1, 2, 3, 5, 6, 7, 8, 9, 10, 11, 12]), body(list(range(1, 13)))):
        d = doc()
        assert cli._better_ocr(d, own, {"tuzuk-619-2006": entry(ocr_text)}) is own
        assert d["extra"]["extraction"]["method"] == "pypdf"


def test_ocr_targets() -> None:
    docs = [
        doc(content=body([1, 2, 3, 4, 5, 6, 9, 12])),
        doc(_id="tuzuk-1-2020", content=body(list(range(1, 9)))),
        doc(_id="yasa-1", source="gov", content=body([1, 2, 5, 9])),
        doc(_id="tuzuk-2-2020", extra={"extraction": {"method": "ocr"}}, content=body([1, 2, 5, 9])),
    ]
    assert [t["doc_id"] for t in cli.ocr_targets(docs)] == ["tuzuk-619-2006"]
    assert cli.ocr_targets(docs)[0]["gaps"] == 4
