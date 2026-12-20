"""KGTY-era .doc laws: heading, bare number without a full stop, text (14/1970)."""
from kktc.textproc import clean_text, split_articles

TEXT = """Kıbrıs Geçici Türk Yönetimi Meclisi'nin 25 Mart,1970 tarihli oturumunda geçirilen "1970 Kıbrıs'ı İzinsiz Terk edenler Kuralı" ilan olunur.

Sayı 14/1970
KIBRIS'I İZİNSİZ TERKEDENLER YASASI
Kıbrıs Geçici Türk Yönetimi Meclisi aşağıdaki Yasayı yapar:

Kısa İsim 1 Bu Yasa, 1970 Kıbrıs'ı İzinsiz Terk edenler Yasası diye isimlendirilir
Tefsir 2 Bu Yasada metin başka türlü gerektirmedikçe :-
"Mücahit" tabiri Ana Tüzük'te derpiş edilen manayı ifade eder.
Kuralın Kapsamı; 3 Bu Kuralın kapsamına;
(a) 21 Aralık 1963 tarihinde Kıbrıs Cumhuriyeti Hükümeti memuru olanlar;

girerler
Yasa kapsamına
giren şahısların tabi
tutulacağı
hükümler 4 Bu Yasa maksatları bakımından bu Yasanın kapsamına giren şahıslar aşağıdaki hükümlere tâbi olurlar.
Tefsir
3.5/1974 5 Bu Yasa hükümleri saklıdır.
Yürürlüğe Giriş 6 Bu Yasa Resmi Gazetede yayınlandığı tarihten itibaren yürürlüğe girer.
"""


def test_kgty_bare_numbers() -> None:
    refs = [c.ref for c in split_articles(clean_text(TEXT)) if c.kind == "article"]
    assert refs == ["Madde 1", "Madde 2", "Madde 3", "Madde 4", "Madde 5", "Madde 6"]


def test_wrapped_heading_belongs_to_its_article() -> None:
    art4 = next(c for c in split_articles(clean_text(TEXT)) if c.ref == "Madde 4")
    assert art4.text.startswith("Yasa kapsamına")
    art3 = next(c for c in split_articles(clean_text(TEXT)) if c.ref == "Madde 3")
    assert "girerler" in art3.text


def test_not_outside_kgty_texts() -> None:
    text = TEXT.replace("Kıbrıs Geçici Türk Yönetimi", "Cumhuriyet")
    refs = [c.ref for c in split_articles(clean_text(text)) if c.kind == "article"]
    assert "Madde 4" not in refs
