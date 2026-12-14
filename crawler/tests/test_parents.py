from kktc.parents import LawIndex, parent_by_title, parent_law

LAWS = LawIndex(
    [
        ("yasa-fasil-113", "Şirketler Yasası"),
        ("yasa-28-1974", "Şirketler (Değişiklik) Yasası"),
        ("yasa-60-2000", "60/2000 SAYILI ATATÜRK ÖĞRETMEN AKADEMİSİ KURULUŞ YASASI"),
        ("yasa-fasil-352", "BÖLÜM 352 ÇOCUKLAR YASASI"),
        ("yasa-fasil-2", "Avukatlar Yasası"),
        ("yasa-47-1992", "Katma Değer Vergisi Yasası"),
    ]
)


def test_header_name_wins_over_first_number():
    head = "Sayı : 154 ŞİRKETLER YASASI (28/1974, 7/1977 Sayılı Yasalar) Bakanlar Kurulu, Şirketler Yasası'nın 93 maddesinin"
    assert parent_law(head, LAWS) == "yasa-fasil-113"


def test_number_in_prose():
    head = "Bakanlar Kurulu, 60/2000 s ayılı “Atatürk Öğretmen Akademisi Kuruluş Yasası’nın 6(2)(A) maddesi uyarınca"
    assert parent_law(head, LAWS) == "yasa-60-2000"


def test_fasil_and_consolidation_list_skipped():
    head = (
        "KORUYUCU AİLE TÜZÜĞÜ [(5.1.2007 – RG.2 – EK III- AE. 4 Sayılı Tüzüğün), (11.09.2019)] "
        "ÇOCUKLAR YASASI (Fasıl 352, 22/1959 Sayılı Yasalar) Madde 14 Altında Yapılan Tüzük"
    )
    assert parent_law(head, LAWS) == "yasa-fasil-352"


def test_name_only_header():
    head = "AVUKAT VE STAJYERLERİN KIYAFET TÜZÜĞÜ (15.6.2015 Sayılı Tüzük) AVUKATLAR YASASI 14 A Maddesi Uyarınca Yapılan Tüzük"
    assert parent_law(head, LAWS) == "yasa-fasil-2"


def test_unknown_parent():
    assert parent_law("Sayı : 850", LAWS) is None


def test_a_suffix_in_the_law_name_does_not_send_the_regulation_elsewhere():
    laws = LawIndex(
        [
            ("yasa-16-1987", "Turizm Endüstri Teşvik Yasası"),
            ("yasa-47-2000", "Teşvik Yasası"),
            ("yasa-fasil-113", "Şirketler Yasası"),
            ("yasa-58-2006", "Lisanslı Harita Kadastro Büroları ve Şirketleri Yasası"),
        ]
    )
    head = (
        "İTHAL GÜMRÜK VERGİSİ MUAFİYET TÜZÜĞÜ TURİZM ENDÜSTRİSİ TEŞVİK YASASI (16/1987, 67/1988 Sayılı Yasalar) "
        "Madde 13 ve 14 Altında Yapılan Tüzük"
    )
    assert parent_law(head, laws) == "yasa-16-1987"
    # a two-word remnant is not matched by suffix: the number decides
    head = "LİSANSLI HARİTA KADASTRO MÜHENDİSLİK BÜROLARI VE ŞİRKETLERİ YASASI (58/2006) (Madde 4 (2))"
    assert parent_law(head, laws) == "yasa-58-2006"


MORE = LawIndex(
    [
        ("yasa-46-1988", "Enformasyon Dairesi (Kuruluş, Görev Ve Çalışma Esasları) Yasası"),
        ("yasa-fasil-274", "Evlât Edinme Yasası"),
        ("yasa-fasil-261", "FASIL 261 GIDA MADDELERİ VE İLAÇLARIN SATIŞI"),
        ("yasa-63-2006", "63/2006 SAYILI YABANCILARIN ÇALIŞMA İZİNLERİ YASASI"),
        ("yasa-21-2010", "Su Yasası (Değ) Yasası"),
    ]
)


def test_letters_read_as_cp1252():
    # tuzuk-552-2006: "YASASý (46/1988, 58/1991 Sayýlý Yasalar)", the first number is the law
    head = "Sayý 552 ENFORMASYON DAIRESI (KURULUÞ, GÖREV VE ÇALIÞMA ESASLARI) YASASý (46/1988, 58/1991 Sayýlý Yasalar) (Madde 5)"
    assert parent_law(head, MORE) == "yasa-46-1988"


def test_chapter_before_the_law_name():
    # tuzuk-707-1954: "Fasıl 274 Evlât Edinme Yasası ve A.B. hakkında"
    assert parent_law("Mahkemesinde. No. Fasıl 274 Evlât Edinme Yasası ve A.B. (1) hakkında.", MORE) == "yasa-fasil-274"
    # the name must agree with the chapter's title
    assert parent_law("Fasıl 274 Avukatlar Yasası uyarınca", MORE) is None


def test_ocr_fasil():
    # tuzuk-503-2006: "Besin ve İlaç Sabş Yasası (Fasıı 261)"
    assert parent_law("Sayı: 503 Besin ve İlaç Sabş Yasası (Fasıı 261) Madde 16 Albnda Tüzük", MORE) == "yasa-fasil-261"


def test_parent_by_title():
    assert parent_by_title("YABANCILARIN ÇALIŞMA İZİNLERİ TÜZÜĞÜ", MORE) == "yasa-63-2006"
    # an amending regulation is made under the same law
    assert parent_by_title("Yabancıların Çalışma İzinleri (Değişiklik) Tüzüğü", MORE) == "yasa-63-2006"
    assert parent_by_title("Evlat Edinme Tüzüğü", MORE) == "yasa-fasil-274"
    assert parent_by_title("Basın Kartı Tüzüğü", MORE) is None


def test_abbreviated_amendment_law_is_never_a_parent():
    assert MORE.by_name("Su Yasası") is None


CHAPTERS = LawIndex(
    [
        ("yasa-fasil-254", "Fasıl 254 ECZACILIK VE ZEHİRLER YASASI"),
        ("yasa-fasil-154", "BÖLÜM 154 CEZA YASASI"),
        ("yasa-33-1977", "33/1977 SAYILI AKARYAKIT (DEPOLAMA, NAKLİYE VE SATIŞ) YASASI"),
        ("yasa-60-1990", "Yüksek İdare Mahkemesi (Kuruluş, Yetki ve Yargılama Usulü) Yasası"),
    ],
    extra_ids=["anayasa-kktc-anayasasi"],
)


def test_chapter_in_the_law_title():
    # tuzuk-adli-eczacilik-tuzugu: the law's title starts with "Fasıl 254"
    head = "ADLİ ECZACILIK TÜZÜĞÜ ... Birleştirilmiş Şekli] Fasıl 254 ECZACILIK VE ZEHİRLER YASASI (59/1962, 5/1970 ve 21/1976 Sayılı Yasalar) 9.Maddenin 1.Fıkrası Altında"
    assert parent_law(head, CHAPTERS) == "yasa-fasil-254"
    assert parent_by_title("Eczacılık ve Zehirler Tüzüğü", CHAPTERS) == "yasa-fasil-254"


def test_made_under_the_anayasa():
    # 1997 Yüksek İdare / Anayasa Mahkemesi tüzükleri
    head = "1997 YÜKSEK İDARE MAHKEMESİ TÜZÜĞÜ [(...)] Yüksek Mahkeme Anayasa’nın 154’üncü maddesinin verdiği yetkiye dayanarak aşağıdaki Tüzüğü yapar. ... 60/1990 sayılı Yasa"
    assert parent_law(head, CHAPTERS) == "anayasa-kktc-anayasasi"
    head = "Yüksek Mahkeme, Kuzey Kıbrıs Türk Cumhuriyeti Anayasası’nın 154'üncü Maddesinin kendisine verdiği yetkiyi kullanarak"
    assert parent_law(head, CHAPTERS) == "anayasa-kktc-anayasasi"
    # not where the Anayasa id is not held
    assert parent_law(head, LawIndex([])) is None


def test_law_after_a_long_consolidation_note():
    # 2001 Petrol Ürünleri: the note runs to 3,400 characters, in round brackets
    note = "(26.10.2001 – R.G. 111 – EK III – A.E. 822 Sayılı Tüzüğün), " + "(1.1.2005 – R.G. 1 – EK III – A.E. 1), " * 60
    head = (
        "2001 PETROL ÜRÜNLERİ FİYATLANDIRMA ESASLARINI DÜZENLEYEN TÜZÜK " + note
        + "Sayılı Tüzükler İle Birleştirilmiş Şekli) AKARYAKIT (DEPOLAMA, NAKLİYE VE SATIŞ) YASASI (33/1977, 56/1988 ve 45/1995 Sayılı Yasalar) Madde 9 Altında Tüzük"
    )
    assert parent_law(head, CHAPTERS) == "yasa-33-1977"


def test_law_named_in_quoted_new_wording_is_not_the_parent():
    # tuzuk-185-2026 amends a sentence that mentions the Ceza Yasası
    head = 'Esas Tüzük, 6\'ncı maddesi değiştirilir: "(C) Dilekçe sahibi ... ve Ceza Yasasının cinsel nitelikli suçlar başlığı altında sayılan suçlar hariç'
    assert parent_law(head, CHAPTERS) is None
