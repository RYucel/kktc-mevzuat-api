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
