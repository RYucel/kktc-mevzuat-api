from kktc.sources import strip_mmd_footer


def test_footer_on_its_own_line() -> None:
    text = "karıştırılması Bakanlığın iznine bağlıdır.\n\n14 Merkezi Mevzuat Dairesi https://mevzuat.gov.ct.tr/\n\n83. Peynir"
    assert strip_mmd_footer(text) == "karıştırılması Bakanlığın iznine bağlıdır.\n\n83. Peynir"


def test_footer_run_into_a_sentence() -> None:
    text = "ilan edilen Merkezi Mevzuat Dairesi https://mevzuat.gov.ct.tr/\n\nkadronun görev, yetki"
    assert strip_mmd_footer(text) == "ilan edilen\n\nkadronun görev, yetki"


def test_footer_with_telephone() -> None:
    text = "tahsil edilir.\n\nMerkezi Mevzuat Dairesi https://mevzuat.gov.ct.tr/ Tel: 227 17 01\n\nCETVEL."
    assert strip_mmd_footer(text) == "tahsil edilir.\n\nCETVEL."


def test_the_office_named_in_the_text_stays() -> None:
    text = "Bu Tüzük, Merkezi Mevzuat Dairesi tarafından yayımlanır. 41/2015 sayılı Yasa"
    assert strip_mmd_footer(text) == text


def test_footer_followed_by_a_heading_stays() -> None:
    text = "yürürlükte kalır.\n\nMerkezi Mevzuat Dairesi https://mevzuat.gov.ct.tr Tel: 227 17 01 Geçici Madde\n\nMadde 20 Genel"
    assert strip_mmd_footer(text) == text
