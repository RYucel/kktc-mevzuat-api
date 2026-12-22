from __future__ import annotations

import re

from kktc.textproc import split_articles


def _articles(text: str) -> dict[str, str]:
    out: dict[str, str] = {}
    for chunk in split_articles(text):
        if chunk.kind == "article":
            out.setdefault(re.sub(r" \(\d+/\d+\)$", "", chunk.ref), chunk.text)
    return out


# 16/2019 Araştırma, Geliştirme ve Tasarım Faaliyetlerinin Desteklenmesi Yasası
# as stored on 2026-11-09: article 9 sat inside article 8.
ARGE = """Kısa İsim 1. Bu Yasa, Araştırma Yasası olarak isimlendirilir.

Amaç 2. Bu Yasanın amacı araştırmayı desteklemektir.

Komisyon Toplantılarına İlişkin Kurallar

8. (1) Komisyon en az altı üyenin katılımı ile toplanır.
(2) Komisyon üyeleri başvuru yapamazlar.

ÜÇÜNCÜ KISIM

İndirim, İstisna, Destek ve Teşvikler

İndirim, İstisna, Destek ve Teşvikler 24/1982 11/1985 67/1987 16/1989 9.

(1) Teknoloji Geliştirme Bölgelerinde yapılacak indirimler uygulanır.

Ar-Ge Merkezleri 10. (1) Ar-Ge Merkezleri kurulur.
"""

# 17/2016 Trafik Dairesi Yasası: article 2 (Tefsir) sat inside article 1.
TRAFIK = """Kısa İsim 1. Bu Yasa, Trafik Dairesi Yasası olarak isimlendirilir.

BİRİNCİ KISIM
Genel Kurallar

Tefsir

.... 2. Bu Yasada metin başka türlü gerektirmedikçe; [50/2000; 9/2001]
“Araç”, karayolunda kullanılabilen taşıtları anlatır.

Amaç 3. Bu Yasanın amacı trafik hizmetlerini düzenlemektir.
"""


def test_article_behind_margin_notes_is_split() -> None:
    articles = _articles(ARGE)
    assert "Madde 9" in articles
    assert "Teknoloji Geliştirme" in articles["Madde 9"]
    assert "Teknoloji Geliştirme" not in articles["Madde 8"]
    assert "Madde 10" in articles


def test_article_behind_dots_is_split() -> None:
    articles = _articles(TRAFIK)
    assert "Madde 2" in articles
    assert "metin başka türlü" in articles["Madde 2"]
    assert "metin başka türlü" not in articles["Madde 1"]
    assert "Madde 3" in articles


def test_law_reference_inside_a_sentence_is_not_an_article() -> None:
    text = """Kısa İsim 1. Bu Yasa, Örnek Yasa olarak isimlendirilir.

Tefsir 2. Bu Yasada; “Yasa”, 24/1982 sayılı Gelir Vergisi Yasasını anlatır.
Bu kural, 11/1985 3. maddesi saklı kalmak koşuluyla uygulanır.

Amaç 3. Bu Yasanın amacı örnektir.
"""
    articles = _articles(text)
    assert articles["Madde 2"].count("11/1985") == 1
    assert articles["Madde 3"].startswith("Amaç 3.")


# 22/1992 İş Yasası as stored on 2026-11-14: from m.44 on the numbers carry no
# full stop, and every later article was quoted as "Madde 43".
IS_YASASI = """İzin
43. (1) Bu Yasa kapsamındaki işyerlerinde çalışan işçilere yıllık ücretli izin verilir:
(A) Hizmet süresi altı aydan beş yıla kadar olanlara yılda on dört iş günü;
(3) Yıllık ücretli izin hakkından vazgeçilemez.

Yıllık Ücretli İzin Hakkının 44 (1) Yıllık ücretli izine hak kazanmak için gerekli süre hesaplanır.
Hesaplan-ması
(2) Bir yıllık süre içinde bu Yasanın 45’inci maddesinde sayılan haller dışındaki nedenlerle.

Çalışılmış Gibi 45 Aşağıda öngörülen süreler çalışılmış süre olarak sayılır:
Sayılan Süreler (1) İşçinin uğradığı kaza günleri;

Yıllık Ücretli İzin Uygulaması
46 (1) Yıllık ücretli izin işveren tarafından bölünemez.
(2) Yıllık ücretli izin günlerinin hesaplanmasında 12 gün sayılmaz.

İşyerinin Değişmesi 47 İşyerinin el değiştirmesi izin haklarını kaldırmaz.
"""


def test_article_numbers_without_full_stop():
    text = "Kısa İsim 1. Bu Yasa İş Yasası olarak isimlendirilir.\n\n" + "\n\n".join(
        f"Başlık {i}\n{i}. (1) Metin {i} burada yer alır." for i in range(2, 43)
    ) + "\n\n" + IS_YASASI
    arts = _articles(text)
    assert "yıllık ücretli izin verilir" in arts["Madde 43"]
    assert "Madde 44" in arts and "hak kazanmak" in arts["Madde 44"]
    assert "Aşağıda öngörülen" in arts["Madde 45"]
    assert "bölünemez" in arts["Madde 46"]
    assert "el değiştirmesi" in arts["Madde 47"]
    assert "Madde 12" in arts and "Metin 12" in arts["Madde 12"]


def test_missing_number_between_two_articles_is_recovered():
    """60/1994 m.9 and m.10 carried no full stop, Fasıl 223 m.10 opens with a
    date and 16/1974 m.6 with a reference: each was stored inside the article
    before it (found on 22 Dec 2026)."""
    body = "Bu maddenin uygulanmasına ilişkin esaslar tüzükle düzenlenir ve ilan edilir."
    long_title = "Taşınmaz Eski Eserler ve Koruma Alanları ile İlgili Karar Alma, İzin Verme Yetkisi ve Yöntem"
    text = "\n\n".join(
        ["Kısa İsim 1. Bu Yasa Örnek Yasası olarak isimlendirilir."]
        + [f"Başlık {i}. (1) {body}" for i in range(2, 9)]
        + [f"Koşulların Belirlenmesi 9 (1) (A) Bu Yasa kurallarına göre {body}"]
        + [f"{long_title} 10 (1) Mülkiyetine bakılmaksızın {body}"]
        + [f"Başlık 11. (1) {body} 12 (1) fıkrasına bakılır."]
        + [f"12. 20 Aralık 1939 tarihinden sonra {body}"]
        + [f"Başlık 13. (1) {body}"]
        + [f"14. 15. maddenin (2). fıkrası kuralı saklı kalmak koşuluyla {body}"]
        + [f"Başlık 15. (1) {body}", f"Başlık 16. (1) {body}"]
    )
    arts = _articles(text)
    assert [f"Madde {i}" for i in range(1, 17)] == list(arts)
    assert arts["Madde 10"].startswith(long_title)
    assert "fıkrasına bakılır" in arts["Madde 11"]


def test_citation_inside_a_numbering_gap_is_not_an_article():
    body = "Bu maddenin uygulanmasına ilişkin esaslar tüzükle düzenlenir ve ilan edilir."
    text = "\n\n".join(
        [f"Başlık {i}. (1) {body}" for i in range(1, 6)]
        + [f"Başlık 6. (1) {body} Ancak 7 (1) fıkrası ile Madde 7 (1) Kuralları saklıdır."]
        + [f"Başlık {i}. (1) {body}" for i in range(8, 11)]
    )
    assert "Madde 7" not in _articles(text)
