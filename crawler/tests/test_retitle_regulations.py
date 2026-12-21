from kktc.build import retitle_regulations


def doc(title: str, content: str, source: str = "mahkemeler", type_: str = "tuzuk") -> dict:
    return {"_id": "tuzuk-162-2020", "type": type_, "source": source, "title": title, "content": content}


TEXT = (
    "Sayı : 162\n\nORGANİK TARIM YASASI\n\n(20/2018 Sayılı Yasa)\n\nMadde 40 Altında Yapılan Tüzük\n\n"
    "Kısa İsim 1. Bu Tüzük, Organik Ürünlerin Etiketlenmesi Tüzüğü olarak isimlendirilir.\n"
)


def test_listed_under_the_parent_law() -> None:
    d = doc("Organik Tarım Yasası", TEXT)
    assert retitle_regulations([d]) == 1
    assert d["title"] == "Organik Ürünlerin Etiketlenmesi Tüzüğü"
    assert d["extra"]["listed_title"] == "Organik Tarım Yasası"


def test_own_titles_and_other_sources_stay() -> None:
    docs = [
        doc("Organik Ürünlerin Etiketlenmesi Tüzüğü", TEXT),
        doc("ORGANİK TARIM YASASI", TEXT, source="gov"),
        doc("Organik Tarım Yasası", TEXT, type_="yasa"),
        doc("Organik Tarım Yasası", "Bu Tüzük yürürlüğe girer."),
    ]
    assert retitle_regulations(docs) == 0
    assert [d["title"] for d in docs] == ["Organik Ürünlerin Etiketlenmesi Tüzüğü", "ORGANİK TARIM YASASI", "Organik Tarım Yasası", "Organik Tarım Yasası"]
