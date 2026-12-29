from __future__ import annotations

from kktc.textproc import (
    Chunk,
    chunk_document,
    clean_text,
    extract_number,
    extract_year,
    fold_tr,
    index_text,
    normalize_margin_notes,
    split_articles,
    split_paragraphs,
)

LAW = """Kuzey Kıbrıs Türk Cumhuriyeti Cumhuriyet Meclisi

İÇDÜZENİ

Kısa İsim 1. Bu Yasa, 2024 Yılı ...
Tefsir 2. Bu Yasa'da ...
Kapsam 3. ...
Yürütme 4. ...
Yürürlük 5. ...

Kuzey Kıbrıs Türk Cumhuriyeti Cumhuriyet Meclisi aşağıdaki Yasayı yapar:

Kısa İsim 1. Bu Yasa, 2024 Yılı Mali Yasa'sı olarak adlandırılır.

Tefsir 2. Bu Yasa'da "Bakanlık", Maliye Bakanlığını ifade eder.

Kapsam 3. Bu Yasa, kamu kurumlarının bütçelerini kapsar.

Yürütme 4. Bu Yasa'nın yürütülmesi Bakanlar Kuruluna aittir.

Yürürlük 5. Bu Yasa Resmî Gazete'de yayımlandığı tarihte yürürlüğe girer.
"""


def test_fold_preserves_length() -> None:
    text = clean_text(
        "Iıİi ŞşĞğÜüÖöÇç ÂâÎîÛû “tırnak” – tire — çizgi 12/2024"
    )
    folded = fold_tr(text)
    assert len(folded) == len(text)
    assert folded == "iiii ssgguuoocc aaiiuu \"tirnak\" - tire - cizgi 12/2024"


def test_index_text_makes_fractions_single_tokens() -> None:
    assert index_text("Pay 2/3 oranı") == "pay f2of3 orani"
    assert index_text("1 / 3 pay") == "f1of3 pay"
    assert index_text("üçte iki") == "ucte iki"  # word expansion is query-side


def test_index_text_keeps_law_numbers_and_dates() -> None:
    assert index_text("24/1982 sayılı Yasa") == "24/1982 sayili yasa"
    assert index_text("13/10/2026 tarihli") == "13/10/2026 tarihli"
    assert index_text("1122-2024") == "1122-2024"


def test_clean_text_normalises_layout() -> None:
    raw = "\ufeff  Madde\u00a01.\r\n\r\n\r\n metin\u200b  "
    assert clean_text(raw) == "Madde 1.\n\nmetin"


def test_extract_number_and_year() -> None:
    assert extract_number("Aile (Değişiklik) Yasası 34/2015") == "34/2015"
    assert extract_number("Fasıl 57 Evlilik Yasası") == "Fasıl 57"
    assert extract_number("Anayasa") is None
    assert extract_year("Aile Yasası", "34/2015") == 2015
    assert extract_year("1962 tarihli karar", None) == 1962
    assert extract_year("Yargıtay Hukuk", "E.35/19085") is None
    assert extract_year("Telekomünikasyon Yasası", "20/81988") is None


def test_split_articles_removes_toc_and_keeps_body() -> None:
    chunks = split_articles(LAW)

    assert [c.ref for c in chunks] == [
        "Başlangıç",
        "Madde 1",
        "Madde 2",
        "Madde 3",
        "Madde 4",
        "Madde 5",
    ]
    articles = chunks[1:]
    assert all(c.kind == "article" for c in articles)
    assert articles[0].text.startswith("Kısa İsim 1. Bu Yasa, 2024 Yılı Mali")
    assert "İÇDÜZENİ" not in "".join(c.text for c in chunks)
    assert "Resmî Gazete" in articles[-1].text


def test_split_articles_does_not_attach_previous_article_body() -> None:
    chunks = split_articles(LAW)
    # TOC entry text must not leak into the following article.
    assert "Bu Yasa'da ..." not in "".join(c.text for c in chunks)


def test_split_articles_reads_madde_layout_and_suffix() -> None:
    text = """
MADDE 1. Amaç
Bu Yasa'nın amacı düzenlemektir.

MADDE 2. Kapsam
Bu Yasa tüm kurumları kapsar.

MADDE 2A. Ek madde
Ek hükümler uygulanır.

MADDE 3. Yürürlük
Bu Yasa yayımıyla yürürlüğe girer.
"""
    chunks = split_articles(clean_text(text))
    assert [c.ref for c in chunks] == ["Madde 1", "Madde 2", "Madde 2A", "Madde 3"]


def test_split_articles_strips_madde_dizini_index() -> None:
    text = """BÖLÜM 154 CEZA YASASI

MADDE DİZİNİ

1. KISIM GENEL KURALLAR
Birinci Bölüm Başlangıç
Madde 1 Kısa İsim
Madde 2 Korumalar
Madde 3 Yorum
Madde 4 Uygulama
Madde 5 Yürürlük

BÖLÜM 154 CEZA YASASI
1. KISIM GENEL KURALLAR

Kısa İsim 1. Bu Yasa Ceza Yasası olarak adlandırılır.

Korumalar 2. Bu Yasa aşağıdaki hususları etkilemez.

Yorum 3. Bu Yasa yasal yorum ilkeleri uyarınca yorumlanır.

Uygulama 4. Bu Yasa ülke içinde uygulanır.

Yürürlük 5. Bu Yasa yayımıyla yürürlüğe girer.
"""
    chunks = split_articles(text)
    assert [c.ref for c in chunks] == [
        "Madde 1",
        "Madde 2",
        "Madde 3",
        "Madde 4",
        "Madde 5",
    ]
    body = "".join(c.text for c in chunks)
    assert "MADDE DİZİNİ" not in body
    assert "Madde 1 Kısa İsim" not in body
    assert "Kısa İsim 1. Bu Yasa Ceza Yasası" in chunks[0].text


def test_split_articles_handles_bare_num_and_footnote_layouts() -> None:
    text = """Kısa İsim 1. Bu Yasa Ceza Yasası olarak adlandırılır.

Hayvanı Terk Etmek
9(2).17/2025 2. (1) Her kim bir hayvanı terk ederse suç işler.

Hayvanın Tutsak Edilmesi 9(2).17/2025 3. Yürürlükteki kurallar saklıdır.
"""
    chunks = split_articles(clean_text(text))
    assert [c.ref for c in chunks] == ["Madde 1", "Madde 2", "Madde 3"]
    # The margin note moves behind the article number, still in the text.
    assert chunks[1].text.startswith("Hayvanı Terk Etmek\n2. (1) Her kim bir hayvanı terk ederse suç işler. [9(2).17/2025]")
    assert chunks[2].text.startswith("Hayvanın Tutsak Edilmesi 9(2).17/2025 3.")


def test_normalize_margin_notes_moves_leading_refs_to_line_end() -> None:
    text = "41/2002 2. (1) Metin.\n\n5. 11/1985\n6(1), 41/2002\n3. (1) Başka metin."
    assert normalize_margin_notes(text).splitlines() == [
        "2. (1) Metin. [41/2002]",
        "",
        "3. (1) Başka metin. [5. 11/1985; 6(1), 41/2002]",
    ]


def test_normalize_margin_notes_keeps_prose_citation() -> None:
    text = "11/1985 sayılı Yasa uyarınca işlem yapılır."
    assert normalize_margin_notes(text) == text


def test_normalize_margin_notes_joins_wrapped_heading() -> None:
    text = "Onaylanmış\nliman. 3. Bakanlar Kurulu ilan edebilir."
    assert normalize_margin_notes(text) == "Onaylanmış liman. 3. Bakanlar Kurulu ilan edebilir."


def test_split_articles_handles_number_alone_on_its_line() -> None:
    text = """Birinci Madde
1.

Birinci maddenin metni.

İkinci Madde 2. İkinci maddenin metni.
"""
    chunks = split_articles(clean_text(text))
    assert [c.ref for c in chunks] == ["Madde 1", "Madde 2"]
    assert chunks[0].text.startswith("Birinci Madde\n1.")
    assert "İkinci maddenin metni" not in chunks[0].text


def test_split_articles_does_not_number_transitional_articles() -> None:
    text = """Kısa İsim 1. Bu Yasa örnek yasadır.

Geçici Madde 2. Geçici hüküm burada yer alır.

Kapsam 3. Bu Yasa kapsamı düzenler.
"""
    chunks = split_articles(clean_text(text))
    assert [c.ref for c in chunks] == ["Madde 1", "Madde 3"]
    assert "Geçici Madde 2" in chunks[0].text


def test_split_articles_handles_heading_joined_to_preamble() -> None:
    text = """Kuzey Kıbrıs Türk Cumhuriyeti Cumhuriyet Meclisi aşağıdaki Yasayı yapar: Kısa İsim 1. Bu Yasa Bilgi Yasası olarak isimlendirilir.

Tefsir 2. Bu Yasa'da kullanılan terimler aşağıda tanımlanmıştır.

Amaç 3. Bu Yasa bilgi edinme hakkını düzenler.
"""
    chunks = split_articles(clean_text(text))
    assert [c.ref for c in chunks] == ["Madde 1", "Madde 2", "Madde 3"]
    assert chunks[0].text.startswith("Kısa İsim 1. Bu Yasa Bilgi Yasası")


def test_split_articles_handles_heading_with_period_and_blank_line() -> None:
    text = """Kısa isim. 1. Bu Yasa Çocuklar Yasası olarak isimlendirilir.

Yorum. 2. Bu Yasa'da geçen terimler aşağıda tanımlanmıştır.

Amaç 3. Bu Yasa çocukların korunmasını düzenler.
"""
    chunks = split_articles(clean_text(text))
    assert [c.ref for c in chunks] == ["Madde 1", "Madde 2", "Madde 3"]
    assert chunks[0].text.startswith("Kısa isim. 1. Bu Yasa")


def test_split_articles_returns_empty_for_plain_prose() -> None:
    assert split_articles("Bu bir karar metnidir. Maddeler yoktur.") == []


def test_split_paragraphs_respects_limit() -> None:
    text = "\n\n".join("Paragraf " + "x" * 200 for _ in range(20))
    chunks = split_paragraphs(text, limit=500)
    assert len(chunks) > 1
    assert all(len(c.text) <= 500 for c in chunks)
    assert all(isinstance(c, Chunk) for c in chunks)


def test_split_paragraphs_keeps_articles_together() -> None:
    text = (
        "Birinci paragraf. " * 60
        + "\n\n"
        + "İkinci paragraf. " * 60
    )
    chunks = split_paragraphs(text, limit=1500)
    assert len(chunks) == 2
    assert chunks[0].text.startswith("Birinci")
    assert chunks[1].text.startswith("İkinci")


def test_day_of_month_is_not_an_article_number() -> None:
    from kktc.textproc import chunk_document

    text = (
        "Kuzey Kıbrıs Türk Cumhuriyeti Cumhuriyet Meclisi'nin 2 Kasım, 1999 tarihli birleşiminde kabul olunan "
        "Deneme Yasası, Anayasa'nın 94'üncü maddesi gereğince yayımlanır.\n\n"
        "Kısa İsim 1. Bu Yasa, Deneme Yasası olarak isimlendirilir.\n\n"
        "Tefsir 2. Bu Yasada metin başka türlü gerektirmedikçe; \"Bakanlık\" Maliye Bakanlığını anlatır.\n\n"
        "Hukuk Meclisi tarafından 11 Şubat 1974 tarihinde yapılmıştır.\n\n"
        "Yürürlüğe Giriş 3. Bu Yasa, Resmi Gazete'de yayımlandığı tarihte yürürlüğe girer.\n"
    )
    refs = [c.ref for c in chunk_document(text, "yasa") if c.kind == "article"]
    assert refs == ["Madde 1", "Madde 2", "Madde 3"]


def test_long_article_keeps_its_heading_with_the_text() -> None:
    from kktc.textproc import _split_long

    parts = _split_long("Tefsir\n\n2. " + "Bu Yasada metin başka türlü gerektirmedikçe tanım. " * 80, limit=1200)
    assert parts[0].startswith("Tefsir\n\n2.") and len(parts[0]) > 120


def test_enabling_article_in_the_heading_is_not_article_3() -> None:
    # "Madde 3 Altında Yapılan Tüzük" came first, so articles 1 and 2 were dropped
    text = (
        "TAPU VE KADASTRO DAİRESİ (HARÇ VE ÜCRETLER) YASASI\n\n"
        "Madde 3 Altında Yapılan Tüzük\n\n"
        "Bakanlar Kurulu, Yasanın 3'üncü maddesinin verdiği yetkiye dayanarak aşağıdaki Tüzüğü yapar.\n\n"
        "Kısa İsim 1. Bu Tüzük, Tapu ve Kadastro Dairesi (Harçlar ve Ücretler) (Değişiklik) Tüzüğü olarak isimlendirilir.\n\n"
        "Esas Tüzüğe Ekli Cetvelin Değiştirilmesi 2. Esas Tüzük, ekli Cetvel kaldırılmak ve yerine aşağıdaki yeni Cetvel konmak suretiyle değiştirilir.\n\n"
        "Yürürlüğe Giriş 3. Bu Tüzük, Resmi Gazete'de yayımlandığı tarihten itibaren yürürlüğe girer.\n\n"
        "EK\n\nCETVEL\n\n1. Her dilekçe için kabul harcı 90.-\n\n2. Dilekçedeki her parsel için 20.-\n"
    )
    refs = [c.ref for c in chunk_document(text, "tuzuk") if c.kind == "article"]
    assert refs == ["Madde 1", "Madde 2", "Madde 3"]


def test_sample_contract_after_entry_into_force_is_an_annex() -> None:
    # The contract's clauses 12-15 were cited as articles 12-15 of the Mimarlar Odası Vize Tüzüğü
    contract = "\n\n".join(f"{n}. MADDE {n} BAŞLIĞI:\n\nBu sözleşmenin {n}'inci hükmü taraflarca kabul edilir ve uygulanır." for n in range(1, 16))
    text = (
        "Kısa İsim 1. Bu Tüzük, Vize Tüzüğü olarak isimlendirilir.\n\n"
        "Tefsir 2. Bu Tüzükte metin başka türlü gerektirmedikçe; “Oda” Mimarlar Odasını anlatır.\n\n"
        "Yürürlüğe Giriş 3. Bu Tüzük Resmi Gazete'de yayınlandığı tarihten başlayarak yürürlüğe girer.\n\n"
        "Ek 1 Proje Sözleşme Örneği\n\n" + contract
    )
    chunks = chunk_document(text, "tuzuk")
    assert [c.ref for c in chunks if c.kind == "article"] == ["Madde 1", "Madde 2", "Madde 3"]
    assert chunks[3].kind == "annex" and chunks[3].text.startswith("Ek 1 Proje")


def test_margin_reference_after_entry_into_force_is_not_an_annex() -> None:
    text = (
        "Kısa İsim 1. Bu Tüzük, Su Ürünleri Tüzüğü olarak isimlendirilir.\n\n"
        "Tefsir 2. Bu Tüzükte metin başka türlü gerektirmedikçe; “Bakanlık” Tarım Bakanlığını anlatır.\n\n"
        "Yürürlükten Kaldırma 3. Bu Tüzüğün yürürlüğe girdiği tarihten başlayarak eski Tüzük yürürlükten kaldırılır.\n\n"
        "EK III\n\nA.E. 620\n\n13.4.2010\n\nR.G.60 " + "Eski Tüzük kuralları saklıdır ve uygulanmaya devam eder. " * 10 + "\n\n"
        "Yürürlüğe Giriş 4. Bu Tüzük, Resmi Gazete'de yayımlandığı tarihten başlayarak yürürlüğe girer.\n"
    )
    refs = [c.ref for c in chunk_document(text, "tuzuk") if c.kind == "article"]
    assert refs == ["Madde 1", "Madde 2", "Madde 3", "Madde 4"]


def test_transitional_text_after_entry_into_force_stays_in_the_article() -> None:
    # consolidated laws: "(a) ..." paragraphs or "YEDİNCİ KISIM GEÇİCİ KURALLAR" are law, not an annex
    text = (
        "Kısa İsim 1. Bu Yasa, Sendikalar Yasası olarak isimlendirilir.\n\n"
        "Tefsir 2. Bu Yasada metin başka türlü gerektirmedikçe; “Bakanlık” Çalışma Bakanlığını anlatır.\n\n"
        "Yürürlüğe Giriş 3. Bu Yasa, Resmi Gazete'de yayımlandığı tarihten başlayarak yürürlüğe girer.\n\n"
        "(a) Bu Yasa gereğince yürürlükten kaldırılan Yasa gereğince kayıtlı bulunan sendikalar, bu Yasa uyarınca kayıtlı sayılır. " * 6
    )
    chunks = chunk_document(text, "yasa")
    assert not [c for c in chunks if c.kind == "annex"]


def test_form_with_a_capitals_title_after_entry_into_force_is_an_annex() -> None:
    text = (
        "Kısa İsim 1. Bu Tüzük, Motorlu Araçlar (Değişiklik) Tüzüğü olarak isimlendirilir.\n\n"
        "Esas Tüzüğün Değiştirilmesi 2. Esas Tüzük, ekli forma kaldırılmak suretiyle değiştirilir.\n\n"
        "Yürürlüğe Giriş 3. Bu Tüzük, 1 Mart 2020 tarihinden başlayarak yürürlüğe girer.\n\n"
        "300\n\nMOTORLU ARAÇ DEVRETME MÜRACAAT FORMASI\n\n"
        + "Kayıt No: ............................................................\n\n" * 8
    )
    chunks = chunk_document(text, "tuzuk")
    assert [c.ref for c in chunks if c.kind == "article"] == ["Madde 1", "Madde 2", "Madde 3"]
    assert any(c.kind == "annex" and "MÜRACAAT FORMASI" in c.text for c in chunks)


def test_heading_above_an_article_line_belongs_to_that_article() -> None:
    # KKTC Anayasası: "Yasama Dokunulmazlığı" ended article 83, so article 84 never said "dokunulmazlık"
    text = (
        "Başkanlık Divanı\n\nMadde 1\n\n(1) Cumhuriyet Meclisi Başkanlık Divanı, milletvekilleri arasından seçilen bir Meclis Başkanından oluşur.\n\n"
        "Yasama Dokunulmazlığı\n\nMadde 2\n\n(1) Milletvekilleri, Cumhuriyet Meclisi çalışmalarındaki oy ve sözlerinden sorumlu tutulamazlar.\n\n"
        "ÜÇÜNCÜ BÖLÜM\n\nMilletvekilliğinin Sona Ermesi\n\nMadde 3\n\n(1) Milletvekilinin ölümü hallerinde milletvekilliği sona erer.\n"
    )
    articles = {c.ref: c.text for c in chunk_document(text, "anayasa") if c.kind == "article"}
    assert articles["Madde 2"].startswith("Yasama Dokunulmazlığı\n\nMadde 2")
    assert articles["Madde 1"].rstrip().endswith("Meclis Başkanından oluşur.")
    assert articles["Madde 3"].startswith("ÜÇÜNCÜ BÖLÜM\n\nMilletvekilliğinin Sona Ermesi\n\nMadde 3")


def test_short_first_articles_after_a_heading_only_index_are_kept() -> None:
    # KKTC Anayasası: "İÇİNDEKİLER" lists headings and pages only; articles 1-9 are a sentence or two each
    index = "İÇİNDEKİLER\n\n" + "".join(f"Başlık {n} .................................. {n}\n" for n in range(1, 12)) + "\n"
    body = "".join(
        f"Başlık {n}\n\nMadde {n}\n\n({1}) Bu madde {n} numaralı kuralı koyar ve Devlet organlarını bağlayan temel ilkeyi açıklar.\n\n"
        for n in range(1, 12)
    )
    body = body.replace("Madde 9\n\n(1) Bu madde 9", "Madde 9\n\nBu Anayasanın 1. maddesi ile 2. maddesinin kuralları değiştirilemez; madde 9")
    refs = [c.ref for c in chunk_document(index + body, "anayasa") if c.kind == "article"]
    assert refs[:3] == ["Madde 1", "Madde 2", "Madde 3"] and "Madde 9" in refs


def test_article_one_read_as_a_letter_or_behind_a_margin_reference() -> None:
    assert clean_text("Kısa İsim ı. Bu Tüzük, Deneme Tüzüğü olarak isimlendirilir.") == "Kısa İsim 1. Bu Tüzük, Deneme Tüzüğü olarak isimlendirilir."
    assert clean_text("Kısa İsim\nl. Bu Yasa, Deneme Yasası olarak isimlendirilir.").endswith("1. Bu Yasa, Deneme Yasası olarak isimlendirilir.")
    assert clean_text("Kısa İsim 5.5.2014 R.G. 107 Ek IV A.E. 18 1. Bu İçtüzük, Meclis İçtüzüğü olarak isimlendirilir.").startswith(
        "Kısa İsim 5.5.2014 1. Bu İçtüzük"
    )
    # a margin reference on the line above stays where it is
    assert clean_text("Kısa İsim . A.E.324\n1. Bu Tüzük, Su Tüzüğü olarak isimlendirilir.") == "Kısa İsim . A.E.324\n1. Bu Tüzük, Su Tüzüğü olarak isimlendirilir."


def test_article_with_dash() -> None:
    # Tebliğ layout "Madde – 1" (tuzuk-248-2019 had no articles)
    text = (
        "Kurum aşağıdaki Tebliği yapar:\nKısa İsim\nMadde – 1\nBu Tebliğ “Deneme Tebliği” olarak isimlendirilir.\n\n"
        "Amaç\nMadde – 2\nBu Tebliğ, numara taşınabilirliği hizmet sürecine ilişkin usulleri düzenler.\n\n"
        "Yürürlük\nMadde – 3\nBu Tebliğ yayımı tarihinde yürürlüğe girer.\n"
    )
    assert [c.ref for c in chunk_document(text, "tuzuk")] == ["Madde 1", "Madde 2", "Madde 3"]


# Amending regulations (3 Dec 2026): headings that name the amended provision,
# article numbers the OCR ran into them, and quoted new articles. Each case is
# a document whose split was wrong before.


def _refs(text: str) -> list[str]:
    return [c.ref for c in chunk_document(text, "tuzuk") if c.kind == "article"]


_KISA = "Kısa İsim 1. Bu Tüzük, Deneme (Değişiklik) Tüzüğü olarak isimlendirilir ve Esas Tüzük ile birlikte okunur.\n\n"
_YURURLUK = "Yürürlüğe Giriş 4. Bu Tüzük, Resmi Gazete'de yayımlandığı tarihten başlayarak yürürlüğe girer.\n"


def test_amending_heading_with_digits_starts_the_article() -> None:
    # was merged into article 1 (tuzuk-156-2014: articles 2-5 inside "Madde 1")
    text = _KISA + (
        "Esas Tüzüğün 25'inci Maddesinin Değiştirilmesi 2. Esas Tüzük, 25'inci maddesinin (7)'nci fıkrası kaldırılmak suretiyle değiştirilir.\n\n"
        "Esas Tüzüğün 29'uncu Maddesinin Değiştirilmesi 3. Esas Tüzük, 29'uncu maddesinin (7)'nci fıkrası kaldırılmak suretiyle değiştirilir.\n\n"
    ) + _YURURLUK
    assert _refs(text) == ["Madde 1", "Madde 2", "Madde 3", "Madde 4"]


def test_heading_line_naming_the_amended_article_is_not_that_article() -> None:
    # "Esas Tüzüğün 5. maddesinin ..." on its own line was article 5 (tuzuk-528-2005, tuzuk-859-1999)
    for heading in ("Esas Tüzüğün 5. Maddesinin Değiştirilmesi.", "Esas Tüzüğün 4. B Maddesinin Değiştirilmesi.",
                    "Esas Tüzüğün Yeni 47.(3) fıkrasının eklenmesi"):
        text = _KISA + f"{heading}\n2. Esas Tüzük, ilgili hükmü kaldırılmak ve yerine yeni hüküm konmak suretiyle değiştirilir.\n\n" \
            + "Esas Tüzüğün 9'uncu Maddesinin Değiştirilmesi\n3. Esas Tüzük, 9'uncu maddesi kaldırılmak suretiyle değiştirilir.\n\n" + _YURURLUK
        assert _refs(text) == ["Madde 1", "Madde 2", "Madde 3", "Madde 4"], heading


def test_article_number_below_a_garbled_heading() -> None:
    # tuzuk-585-2005: "2. 'inci" under the heading
    text = _KISA + (
        "Esas Tüzüğün 2. 'inci Maddesinin Değiştirilmesi\n\n2. 'inci\n\n"
        "Esas Tüzük, 2'inci maddesindeki tefsirin (5)'inci fıkrası kaldırılmak suretiyle değiştirilir.\n\n"
        "Esas Tüzüğün 7'nci Maddesinin Değiştirilmesi 3. Esas Tüzük, 7'nci maddesi kaldırılmak suretiyle değiştirilir.\n\n"
    ) + _YURURLUK
    assert _refs(text) == ["Madde 1", "Madde 2", "Madde 3", "Madde 4"]


def test_article_number_run_into_the_heading() -> None:
    # tuzuk-729-2015, tuzuk-754-2016, tuzuk-419-2008
    for heading in ("Esas Tüzüğün 2. 10'uncu Maddesinin Değiştirilmesi", "Esas Tüzüğün 2. (1) 2'inci Maddesinin Değiştirilmesi",
                    "Esas Tüzüğün 2. Cetvel IV'ün Değiştirilmesi"):
        text = _KISA + f"{heading}\n\nEsas Tüzük, ilgili hükmü kaldırılmak ve yerine yeni hüküm konmak suretiyle değiştirilir.\n\n" \
            + "Esas Tüzüğün 9'uncu Maddesinin Değiştirilmesi 3. Esas Tüzük, 9'uncu maddesi kaldırılmak suretiyle değiştirilir.\n\n" + _YURURLUK
        assert _refs(text) == ["Madde 1", "Madde 2", "Madde 3", "Madde 4"], heading


def test_quoted_new_article_does_not_take_the_next_number() -> None:
    # tuzuk-529-2016 (bare "5.") and tuzuk-603-2012 (with its heading "| 6.")
    for quoted in ("5. (1) Polis Örgütüne ilk atamalarda sağlık şartları aranır.",
                   "Kapalı Zarf Usulü İle Teklif Kabul Etmek | 6. İhale Komisyonu Başkanı gazete ilânı ile teklif ister."):
        text = _KISA + (
            "Esas Tüzüğün 5'inci Maddesinin Değiştirilmesi | 2. Esas Tüzük, 5'inci maddesi kaldırılmak ve yerine aşağıdaki yeni madde konmak suretiyle değiştirilir:\n\n"
            f"{quoted}\n\n"
            "Esas Tüzüğün 6'ncı Maddesinin Değiştirilmesi | 3. Esas Tüzük, 6'ncı maddesi kaldırılmak suretiyle değiştirilir.\n\n"
        ) + _YURURLUK
        assert _refs(text) == ["Madde 1", "Madde 2", "Madde 3", "Madde 4"], quoted


def test_repealed_gaps_and_lettered_articles_stay() -> None:
    # the quoted-article rule must not drop 2A or a real gap (yasa-5-1976, consolidated laws)
    text = (
        "Kısa isim 1. Bu Yasa, Deneme Yasası olarak isimlendirilir.\n\n"
        "Tefsir 2. Bu Yasada metin başka türlü gerektirmedikçe; terimler anlatır.\n\n"
        "Seçmen Yaşı 2A. On sekiz yaşını bitiren her yurttaş seçmendir.\n\n"
        "Kapsam 3. Bu Yasa tüm seçimlere uygulanır.\n\n"
        "Yürürlüğe Giriş 6. Bu Yasa, Resmi Gazete'de yayımlandığı tarihten başlayarak yürürlüğe girer.\n"
    )
    assert _refs(text) == ["Madde 1", "Madde 2", "Madde 2A", "Madde 3", "Madde 6"]


def test_article_starting_mid_line() -> None:
    # tuzuk-ilac-uretimi...: "İlacın Reklamı 13." sat inside article 12 (233 such in 160 documents)
    text = (
        "Kısa İsim 1. Bu Tüzük, İlaç Tüzüğü olarak isimlendirilir ve yürürlükteki mevzuatla birlikte okunur.\n\n"
        "İlaç İthali 2. Tescil edilmiş bir ilacın ithali Ecza Deposu veya Eczahaneler tarafından yapılır. "
        "İlacın Reklamı 3. İlacın reklamı ancak tıbbi dergilerde yapılır.\n\n"
        "Yürürlüğe Giriş 4. Bu Tüzük, Resmi Gazete'de yayımlandığı tarihten başlayarak yürürlüğe girer.\n"
    )
    chunks = {c.ref: c.text for c in chunk_document(text, "tuzuk") if c.kind == "article"}
    assert list(chunks) == ["Madde 1", "Madde 2", "Madde 3", "Madde 4"]
    assert chunks["Madde 3"].startswith("İlacın Reklamı 3.")


def test_mid_line_number_that_is_not_an_article() -> None:
    # a run of margin headings (tuzuk-708-2021) and a reference ("Esas Tüzüğün 6. Maddesi")
    text = (
        "Kısa İsim 1. Bu Emirname, Deneme Emirnamesi olarak isimlendirilir. Tefsir 2. Amaç ve 3. Kapsam Mezarlar 4. Açılırken\n\n"
        "Uygulama 5. Bu Emirname kapsamında yapılacak işlemler Esas Tüzüğün 6. Maddesi uyarınca yürütülür ve Bakanlık bu konuda yetkilidir.\n\n"
        "Yürürlüğe Giriş 7. Bu Emirname, Resmi Gazete'de yayınlandığı tarihten itibaren yürürlüğe girer.\n"
    )
    refs = [c.ref for c in chunk_document(text, "tuzuk") if c.kind == "article"]
    assert refs == ["Madde 1", "Madde 5", "Madde 7"]


def test_in_force_mention_in_earlier_article_does_not_cut_last_articles():
    # Fasıl 302: "Bu Yasanın yürürlüğe girmesi üzerine" in m.41 is not the
    # entry-into-force article; m.42 and m.43 (Tüzük Yapma, here m.5 and m.6) are law, and the
    # agreement printed after them has dotted signature lines.
    body = "Bu madde kuralları uygulanır ve İdare gerekli işlemleri yapar. " * 3
    text = (
        f"Kısa İsim 1. Bu Yasa, Telekomünikasyon Yasası olarak isimlendirilir.\n\n"
        f"Tefsir 2. {body}\n\n"
        f"Tanımlar 3. {body}\n\n"
        f"Telgraf Yasası 4. Bu Yasanın yürürlüğe girmesi üzerine ve girmesinden sonra {body}\n\n"
        f"Emeklilik Projesi 5. İdare, Bakanlar Kurulunca onaylanacak Yönetmelikler yapar. {body}\n\n"
        f"Tüzük Yapma 6. İdare, Resmi Gazete’de yayımlanmak yolu ile yönetmelikler yapabilir. {body}\n\n"
        "Sözleşme imzalanmıştır.\n\nMüdürü ......................\n\nTanık ......................\n"
    )
    refs = [c.ref for c in chunk_document(text, "yasa") if c.kind == "article"]
    assert "Madde 5" in refs and "Madde 6" in refs


def test_short_in_force_article_keeps_following_executive_article():
    # Kıbrıs Türk Cemaat Kanunu 10/1961: m.11 follows a one-line in-force article.
    text = (
        "Madde 1\nBu Kanun, Cemaat Kanunu olarak isimlendirilir.\n\n"
        "Madde 2\nBu Kanunda aksi gerekmedikçe tanımlar uygulanır.\n\n"
        "Madde 3\nBu Kanun 28 Nisan 1961 tarihinden itibaren yürürlüğe girer\n\n"
        "Madde 4\nBu Kanunu İcra Hey’eti yürütür.\n\n"
        "Madde 5\n(1) Bu kanunun yürürlüğe girmesinden önce ...................... yapılan işlemler geçerlidir.\n"
    )
    refs = [c.ref for c in chunk_document(text, "yasa") if c.kind == "article"]
    assert "Madde 4" in refs


def _article_refs(text: str) -> list[str]:
    return [c.ref for c in chunk_document(text, "yasa") if c.kind == "article" and "(" not in c.ref or c.ref.endswith("(1/2)")]


def test_long_heading_on_the_article_line():
    # 39/2007 m.12, cited 31 times by tüzükler
    text = (
        "Kısa İsim 1. Bu Yasa, Vefat Vergisi Yasası olarak isimlendirilir.\n\n"
        "Tefsir 2. Bu Yasada metin başka türlü gerektirmedikçe tanımlar uygulanır.\n\n"
        "Ödeme Sertifikası ve Bu Yasadaki Yükümlülükler Yerine Getirilmeden Vasiyetname İnfaz veya "
        "Tereke İdare Memurluğu Yetkisinin Verilmemesi 3. (1) Vefat edenin yasal temsilcisi ödemekle yükümlüdür.\n\n"
        "Yürürlüğe Giriş 4. Bu Yasa, Resmi Gazete’de yayımlandığı tarihten başlayarak yürürlüğe girer.\n"
    )
    assert [r for r in _article_refs(text)] == ["Madde 1", "Madde 2", "Madde 3", "Madde 4"]


def test_undotted_numbers_under_headings():
    # 11/1970: "Tüzükler\n5 [4,37/1976]\nBakanlar Kurulu ..."; 37/1983 m.194
    text = (
        "Kısa İsim 1. Bu Yasa, Telsiz Telgraf Yasası olarak isimlendirilir.\n\n"
        "Tefsir\nBölüm 307\n2 [2,37/1976]\nİşbu Yasada, metin başka türlü gerektirmedikçe tanımlar uygulanır.\n\n"
        "Ruhsat\nharçları\n2A [2,32/1995; 2,9/2002]\n3'üncü maddede belirtilen ruhsat için harç alınır.\n\n"
        "Cezalar\n3\nİşbu Yasa hükümlerine riayet etmeyenler cezalandırılırlar.\n\n"
        "Ücretleri artırma yetkisi 10,29/1995\n4 Bakanlar Kurulu, bir Tüzükle ücretleri artırabilir.\n\n"
        "Yürürlüğe\nGiriş\n5 [5,37/1976]\nİşbu Yasa, Resmi Gazetede yayınlanmasını müteakip yürürlüğe girer.\n"
    )
    assert _article_refs(text) == ["Madde 1", "Madde 2", "Madde 2A", "Madde 3", "Madde 4", "Madde 5"]


def test_footnote_with_lettered_subsection_before_number():
    # 41/1977 m.64: "33(a).27/1982 64. 63’üncü maddede ..."
    text = (
        "Kısa İsim 1. Bu Yasa, İskan Yasası olarak isimlendirilir.\n\n"
        "Tefsir 2. Bu Yasada metin başka türlü gerektirmedikçe tanımlar uygulanır.\n\n"
        "Puan değeri\n3. Puan değerleri Bakanlar Kurulunca saptanır ve yayımlanır.\n\n"
        "Terk edilen taşınmaz malların değerinin saptanmasında izlenecek yöntem\n"
        "33(a).27/1982 4. 3’üncü maddede belirtilen puan değerin takdir edilebilmesi için kurallar uygulanır.\n"
    )
    assert "Madde 4" in _article_refs(text)


def test_complete_unmarked_contents_list_is_not_the_split():
    # 11/1970 as stored: the whole contents list, then the body with the amending
    # acts above undotted numbers
    text = (
        "TELSİZ TELGRAF YASASI\n(25/1974 ve 37/1976 sayılı Yasalarla değiştirilmiş şekliyle)\n\n"
        "Madde 1 . Kısa İsim\nMadde 2 . Tefsir\nMadde 3 . Tasarruf ruhsatı alınması\nMadde 4 . Cezalar\n"
        "Madde 5 Tüzükler.\nMadde 6 . Yürürlüğe Giriş\n\n"
        "Meclis aşağıdaki Yasayı yapar:\n\n"
        "Kısa İsim 1 İşbu Yasa, 1970 Telsiz Telgraf Yasası\nolarak isimlendirilir.\n\n"
        "Tefsir\nBölüm 307\n2,37/1976\n2\nİşbu Yasada , metin başka türlü gerektirmedikçe tanımlar uygulanır.\n\n"
        "Tasarruf ruhsatı alınması\nBölüm 307\n3\nTelsiz Telgraf Yasası kapsamına giren cihaz için ruhsat alınır.\n\n"
        "Cezalar\n4\nİşbu Yasa hükümlerine riayet etmeyenler cezalandırılırlar.\n\n"
        "Tüzükler\n4,37/1976\n5\nBakanlar Kurulu bu Yasa hükümlerinin tatbiki için Tüzükler yapar.\n\n"
        "Yürürlüğe\nGiriş\n5,37/1976\n6\nİşbu Yasa, Resmi Gazetede yayınlanmasını müteakip yürürlüğe girer.\n"
    )
    arts = {c.ref: c.text for c in chunk_document(text, "yasa") if c.kind == "article"}
    assert list(arts) == ["Madde 1", "Madde 2", "Madde 3", "Madde 4", "Madde 5", "Madde 6"]
    assert "Bakanlar Kurulu" in arts["Madde 5"]
    # the stored text itself (mevzuat.mahkemeler.net, 11/1970)
    from pathlib import Path
    stored = (Path(__file__).parent / "fixtures" / "yasa-11-1970.txt").read_text(encoding="utf-8")
    refs = [c.ref for c in chunk_document(stored, "yasa") if c.kind == "article"]
    assert refs == ["Madde 1", "Madde 2", "Madde 3", "Madde 3A", "Madde 4", "Madde 5", "Madde 6"]


def test_lower_case_long_heading_before_first_subsection():
    # 37/1983 m.30
    text = (
        "Kısa İsim 1. Bu Yasa, Gümrük Yasası olarak isimlendirilir.\n\n"
        "Tefsir 2. Bu Yasada metin başka türlü gerektirmedikçe tanımlar uygulanır.\n\n"
        "Devlet sınırları içerisinde üretilen malların ihraç edildikten sonra tekrar ithali halinde "
        "vergi muafiyetleri 3. (1) Gümrüklerle ilgili diğer mevzuat kuralları saklıdır.\n"
    )
    assert "Madde 3" in [c.ref for c in chunk_document(text, "yasa") if c.kind == "article"]


# lean-kktc-law check (11 Dec 2026): lettered articles, odd number formats,
# numbering gaps. Ported from lean-kktc-law tools/extract.py.


def _arts(text: str, doc_type: str = "yasa") -> list[str]:
    return [c.ref for c in chunk_document(text, doc_type) if c.kind == "article"]


def test_spaced_lettered_articles() -> None:
    # yasa-13-1976 "25 B.", yasa-fasil-262 "Çek 73 B. (1)"
    text = (
        "Kısa isim 1. Bu Yasa, Avukatlar Yasası olarak isimlendirilir ve uygulanır.\n\n"
        "Onur Kurulu 2. (1) Onur Kurulu Genel Kurul tarafından seçilen beş üyeden oluşur ve görev yapar.\n\n"
        "Disiplin Suç ve Cezaları\n2 A.\n\nOnur Kurulu, Birlik üyelerinin eylem ve davranışlarını inceler ve karar verir.\n\n"
        "Çek 2 B. (1) Çek karneleri bankalarca basılır veya bastırılır ve müşteriye verilir.\n\n"
        "Yürürlüğe Giriş 3. Bu Yasa, Resmi Gazete'de yayımlandığı tarihten başlayarak yürürlüğe girer.\n"
    )
    assert _arts(text) == ["Madde 1", "Madde 2", "Madde 2A", "Madde 2B", "Madde 3"]


def test_gap_recovered_inside_previous_article() -> None:
    # tuzuk-1024-2018 "Kuş Gribi ve 59. (1)": 58 jumps to 60
    text = (
        "Kısa İsim 1. Bu Tüzük, Hayvan Sağlığı Tüzüğü olarak isimlendirilir ve uygulanır.\n\n"
        "Kapsam 2. Bu Tüzük hayvan hastalıklarına karşı alınacak önlemleri kapsar ve uygulanır.\n"
        "Kuş Gribi ve 3. (1) Kuş gribi görülen işletmelerde Daire gerekli önlemleri alır ve bildirir.\n\n"
        "Yürürlüğe Giriş 4. Bu Tüzük, Resmi Gazete'de yayımlandığı tarihten başlayarak yürürlüğe girer.\n"
    )
    chunks = {c.ref: c.text for c in chunk_document(text, "tuzuk") if c.kind == "article"}
    assert list(chunks) == ["Madde 1", "Madde 2", "Madde 3", "Madde 4"]
    assert chunks["Madde 3"].startswith("Kuş Gribi ve 3. (1)")


def test_odd_number_formats() -> None:
    # "2.- (1)" yasa-46-1963, "23 .\n\n(1)" tuzuk-200-2022, "7- 1." tuzuk-39-2002
    text = (
        "Kısa isim 1. Bu Kanun, Deniz Ticaret Kanunu olarak isimlendirilir ve okunur.\n\n"
        "Tefsir 2.- (1) Bu Kanunda, metin başka türlü gerektirmedikçe terimler anlatır.\n\n"
        "Çiğ Süt ve 3 .\n\n(1) Kolostrum ve çiğ sütün kalite kriterleri Bakanlıkça belirlenir.\n\n"
        "4- 1. Bankalar, kredilerine ve diğer alacaklarına karşılık ayırır.\n\n"
        "Yürürlüğe Giriş 5. Bu Kanun, Resmi Gazete'de yayımlandığı tarihten başlayarak yürürlüğe girer.\n"
    )
    assert _arts(text) == ["Madde 1", "Madde 2", "Madde 3", "Madde 4", "Madde 5"]


def test_numbers_that_are_not_articles() -> None:
    # an amount, an annex list, a reference, a transitional article
    text = (
        "Kısa isim 1. Bu Tüzük, Harçlar Tüzüğü olarak isimlendirilir ve uygulanır.\n\n"
        "Harç 2. Esas Tüzük, \"250.- TL\" söz dizisi kaldırılmak ve yerine \"265.- TL\" konmak suretiyle değiştirilir. "
        "Bu Yasanın 2 A. maddesi saklıdır. Geçici Madde 3. Geçici hüküm burada yer alır ve uygulanır.\n"
        "17. Asetaldehit\n20. Akrolein\n21 . Kadmiyum, krom, demir\n\n"
        "Yürürlüğe Giriş 5. Bu Tüzük, Resmi Gazete'de yayımlandığı tarihten başlayarak yürürlüğe girer.\n"
    )
    assert _arts(text, "tuzuk") == ["Madde 1", "Madde 2", "Madde 5"]


def _body(n: int) -> str:
    return f"Bu maddenin kuralları uygulanır ve gerekli işlemler {n} gün içinde yapılır ve sonuç bildirilir.\n\n"


def test_reference_is_not_a_heading() -> None:
    # "Ancak Tüzüğün 12. maddesindeki istisnalar saklıdır." took article 12 and
    # hid 8-11 (tuzuk-kamu-gorevlileri-performans-degerlendirme-tuzugu)
    text = "".join(f"Başlık {n}\n\n{n}. (1) " + _body(n) for n in range(1, 4))
    text += "Ancak Tüzüğün 12. maddesindeki istisnalar saklıdır.\n\n"
    text += "".join(f"Başlık {n}\n\n{n}. (1) " + _body(n) for n in range(4, 13))
    refs = [c.ref for c in chunk_document(text, "tuzuk") if c.kind == "article"]
    assert refs == [f"Madde {n}" for n in range(1, 13)]


def test_lettered_after_a_repealed_letter() -> None:
    # yasa-13-1976: 25A repealed, "25 B." and "25 C." follow 25
    text = "".join(f"Başlık\n{n}. " + _body(n) * 2 for n in range(1, 4))
    text += "Disiplin Suç ve Cezaları\n3 B.\n\nOnur Kurulu, Birlik üyelerinin eylem ve davranışlarının niteliğine göre ceza verir.\n\n" + _body(1)
    text += "Disiplin Soruşturması Açılması 3 C. (1) Disiplin soruşturmaları şikayet üzerine açılır.\n\n" + _body(2)
    text += "Başlık\n4. " + _body(4) * 2 + "Başlık\n5. " + _body(5)
    refs = [c.ref for c in chunk_document(text, "yasa") if c.kind == "article"]
    assert refs == ["Madde 1", "Madde 2", "Madde 3", "Madde 3B", "Madde 3C", "Madde 4", "Madde 5"]


def test_recovered_number_before_a_margin_note_or_a_reference() -> None:
    # yasa-50-2000 "İzin Kurulunun Oluşumu\n4. [14/2014]\n(1)"; yasa-16-1976 "153. 149. maddenin"
    text = "".join(f"Başlık\n{n}. " + _body(n) * 2 for n in range(1, 4))
    text += "İzin Kurulunun Oluşumu 4. [14/2014]\n(1) Bakanlar Kurulu kurul oluşturur.\n\n" + _body(4)
    text += "Yaş ve süreye göre özel uygulama 5. 149. maddenin (1)'nci fıkrasında belirtilen kişiler.\n\n" + _body(5)
    text += "Başlık\n6. " + _body(6) * 2 + "Başlık\n7. " + _body(7)
    refs = [c.ref for c in chunk_document(text, "yasa") if c.kind == "article"]
    assert refs == [f"Madde {n}" for n in range(1, 8)]


def test_short_index_is_not_the_split() -> None:
    # Fasıl 141 / 175A / 257: "Maddelerin Dizini: 1. Kısa İsim 2. Tefsir ..." on top
    index = "MADDELERİN DİZİNİ\n1. Kısa isim\n2. Tefsir\n3. Mermer kullanımına kısıtlamalar\n4. Defterler\n5. Cezalar\n\n"
    body = (
        "Kısa İsim 1. Bu Yasa, Mermer Yasası olarak isimlendirilir.\n\n"
        "Tefsir 2. Bu Yasada metin başka türlü gerektirmedikçe Müdür, Eski Eserler Dairesi Müdürünü anlatır.\n\n"
        "Eşya İmalinde Mermer Kullanımına Kısıtlamalar. 3. (1)Kimse, önceden Müdürden ruhsat almadıkça mermer kullanamaz.\n\n"
        "Defterler 4. İmalatçılar, Müdürün onayladığı biçimde defter tutar ve bunları denetime açık tutar.\n\n"
        "Cezalar 5. Bu Yasaya aykırı davranan kişi suç işlemiş olur ve para cezasına çarptırılabilir.\n"
    )
    arts = {c.ref: c.text for c in chunk_document(index + body, "yasa") if c.kind == "article"}
    assert list(arts) == [f"Madde {n}" for n in range(1, 6)]
    assert "(1)Kimse" in arts["Madde 3"]


def test_articles_numbered_with_a_dash() -> None:
    # tuzuk-yari-bagimsiz-hayata-gecis-evleri-tuzugu: "Amaç 3- Bu Tüzüğün amacı ..."
    text = "Kısa İsim 1. Bu Tüzük, Deneme Tüzüğü olarak isimlendirilir.\n\nTefsir 2. Bu Tüzükte Müdür, Daire Müdürünü anlatır.\n\n"
    heads = {3: "Amaç", 4: "Kapsam", 5: "Başvuru", 6: "Uyulacak Şartlar", 7: "Kalma Süresi"}
    text += "".join(f"{h} {n}- Bu maddenin kuralları uygulanır ve sonuçları yazılı olarak bildirilir ve kayda geçirilir.\n\n" for n, h in heads.items())
    assert _refs(text) == [f"Madde {n}" for n in range(1, 8)]


def test_article_after_the_last_one() -> None:
    # Fasıl 257: "Koruma\nBölüm 153 5. Bu Yasanın içerdiği hiçbir kural ..."
    text = "".join(f"Başlık\n{n}. " + _body(n) * 2 for n in range(1, 5))
    text += "Koruma\nBölüm 153 5. Bu Yasanın içerdiği hiçbir kural, Ölüm Sorgu Yargıçları Yasasını etkilemez.\n"
    assert [c.ref for c in chunk_document(text, "yasa") if c.kind == "article"] == [f"Madde {n}" for n in range(1, 6)]


def test_index_removal_does_not_take_the_schedule_for_the_body() -> None:
    # Fasıl 5: a one-line article 1, and a schedule at the end numbered from 1 again.
    index = "\n".join(f"{n}. {t}" for n, t in enumerate(["Kısa İsim", "Yorum", "İflas Fiili", "Kabz Emri", "İflas İstidası"], 1))
    body = "\n\n".join(
        ["Kısa İsim 1. Bu Yasa, İflas Yasası olarak isimlendirilir."]
        + [f"{h} {n}. (1) " + f"Borçlu hakkında {n} numaralı kural uygulanır ve Mahkeme uygun göreceği emri verir. " * 6 for n, h in ((2, "Yorum"), (3, "İflas Fiili"), (4, "Kabz Emri"), (5, "İflas İstidası"))]
    )
    schedule = "BİRİNCİ CETVEL\n\n" + "\n\n".join(f"{n}. " + f"Alacaklıların {n}. toplantısı Mahkemenin belirleyeceği günde yapılır. " * 5 for n in range(1, 4))
    chunks = split_articles(f"BÖLÜM 5\n\nİFLAS YASASI\n\nMADDE DİZİNİ:\n\n{index}\n\n{body}\n\n{schedule}")
    text = {c.ref: c.text for c in chunks if c.kind == "article"}
    assert "İflas Yasası olarak isimlendirilir" in text["Madde 1"]
    assert "3 numaralı kural" in text["Madde 3"]
    assert "Alacaklıların" not in text["Madde 2"]


def _law_with_schedule(items: list[int], tail: str = "") -> str:
    law = "\n\n".join(
        f"{h} {n}. " + "Bu Yasa kuralları uyarınca Bakanlar Kurulu tüzük yapabilir ve bu Tüzükler Resmi Gazetede yayımlanır. " * 2
        for n, h in ((1, "Kısa İsim"), (2, "Tüzük Yapma Yetkisi"), (3, "Ceza"))
    )
    listed = "\n\n".join(f"{n}. " + "Liman memuru, gemi kaptanından yolcu listesini kendisine sunmasını isteyebilir ve inceler. " * 2 for n in items)
    return f"{law}\n\nCETVEL\n\n(Madde 2)\n\n{listed}{tail}"


def test_schedule_items_do_not_become_articles() -> None:
    # Fasıl 289: three articles; items 4-6 of the schedule were stored as "Madde 4-6".
    chunks = split_articles(_law_with_schedule([1, 2, 3, 4, 5, 6]))
    assert [c.ref for c in chunks if c.kind == "article"] == ["Madde 1", "Madde 2", "Madde 3"]
    annex = "\n".join(c.text for c in chunks if c.kind == "annex")
    assert annex.startswith("CETVEL") and "6. Liman memuru" in annex


def test_law_printed_after_a_schedule_stays_law() -> None:
    # No list from 1 between the heading and article 4: the law goes on.
    chunks = split_articles(_law_with_schedule([4, 5, 6]))
    assert [c.ref for c in chunks if c.kind == "article"] == [f"Madde {n}" for n in range(1, 7)]
