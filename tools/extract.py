"""Metinden yapı çıkarma: maddeler, yürürlük durumu, atıflar.

Saf fonksiyonlar; veritabanı ya da dosya okumaz. generate.py bunları
lean-input.db satırlarına uygular, tests/ doğrudan test eder.

Atıf kalıpları kktc-mevzuat-api'deki scripts/reference_report.py ile
aynıdır, böylece iki raporun sayıları karşılaştırılabilir kalır. Bir
fark: orada "15'inci madde" atfı, 15 yoksa ama 15A varsa çözülmüş
sayılır; burada kimlik birebir eşleşmelidir.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

# 15'inci, 15’nci, 15 inci, 15., 15 (ek yok)
ORD = r"(?:[ \t]*['’`´]?[ \t]*(?:[iıuü]?nc[iıuü]|c[iıuü])\b|\.)?"
INTERNAL = re.compile(
    r"\b[Bb]u[ \t]+(?:Yasa|Tüzü|Yönetmeli|Tebli|Kararname|Anayasa)\w*[ \t]+(\d{1,3})" + ORD + r"[ \t]*([A-Z])?[ \t]*[Mm]adde"
)
EXTERNAL = re.compile(
    r"\b(\d{1,3})/(\d{4})[ \t]+[Ss]ayılı[ \t]+(?:[^\n.;]{0,90}?)(?:Yasa|Kanun)[^\d\n]{0,12}?(\d{1,3})(?:\(\d+\))?" + ORD + r"[ \t]*([A-Z])?[ \t]*[Mm]adde"
)
# "Madde 12", "Madde 30A", "Madde 158 (1/2)"
ARTICLE_REF = re.compile(r"^Madde\s+(\d+)\s*([A-Za-zÇĞİÖŞÜçğıöşü]?)(?:\s+\((\d+)/(\d+)\))?\s*$")
# Maddenin başlığı ve numarası: "Madde 12.", "MADDE 12-", "12.", "Kısa İsim 1."
_HEAD = re.compile(r"^\s*(?:[^\n]{0,80}?\b)?(?:MADDE|Madde)?\s*\d{1,3}\s*[A-Za-z]?\s*[.\-–:)]\s*", re.S)

SITE_PREAMBLE = "baslangic"
SITE_ANNEX = "ek"
SITE_TEXT = "metin"


def fold(text: str) -> str:
    """Türkçe küçük harf: İ→i, I→ı (str.lower 'İ'yi 'i̇' yapar)."""
    return text.replace("İ", "i").replace("I", "ı").lower()


SUFFIX_ORDER = "ABCÇDEFGĞHIİJKLMNOÖPQRSŞTUÜVWXYZ"


def section_ord(number: int, suffix: str) -> int:
    """30 -> 3000, 30A -> 3001; Lean'deki numaralandırma kontrolü bunu karşılaştırır."""
    if not suffix:
        return number * 100
    i = SUFFIX_ORDER.find(suffix.upper()[0])
    return number * 100 + (i + 1 if i >= 0 else 99)


@dataclass
class Section:
    key: str          # "body:30A"
    number: int       # 30
    ord: int          # 3001
    text: str         # parçaları birleştirilmiş madde metni
    status: str = "yururlukte"
    status_source: str = "metin"   # "metin" | "fixes"


@dataclass
class Ref:
    kind: str         # "internal" | "external"
    site: str         # "body:12", "baslangic", "ek", "metin"
    target: str       # internal: "body:15"; external: "24/1982" (çözülmeden önce)
    number: int       # hedef madde numarası
    article: str      # "Madde 15A" (gösterim için)
    start: int        # site metnindeki konum
    end: int
    pattern: str


@dataclass
class Parsed:
    sections: list[Section] = field(default_factory=list)
    site_texts: dict[str, str] = field(default_factory=dict)  # site -> metin (alıntı için)
    refs: list[Ref] = field(default_factory=list)


def article_key(ref: str) -> tuple[str, int, int, int] | None:
    """'Madde 30a (2/3)' -> ('body:30A', 30, 2, 3); madde değilse None."""
    m = ARTICLE_REF.match(ref or "")
    if not m:
        return None
    num, suf = int(m.group(1)), (m.group(2) or "").upper()
    part, parts = int(m.group(3) or 1), int(m.group(4) or 1)
    return f"body:{num}{suf}", num, part, parts


_REPEAL = re.compile(r"\(\s*mülga\s*\)|\bmülga\b|kaldırılmıştır|yürürlükten\s+kaldırıl")
_ANNUL = re.compile(r"anayasa\s+mahkemesi")


def classify_status(text: str) -> str:
    """Kısa ve kaldırma işareti taşıyan madde mülgadır.

    Uzun bir maddenin içinde "kaldırılmıştır" geçmesi (başka bir hükmün
    kaldırıldığını anlatan cümle) maddeyi mülga yapmaz; bu yüzden
    yalnızca başlık ve numara çıkarıldıktan sonra 250 karakteri aşmayan
    maddelere bakılır. Doğruluğu örneklemle ölçülür; yanlışlar
    fixes/status.json ile düzeltilir.
    """
    body = _HEAD.sub("", text, count=1).strip()
    if len(body) > 250:
        return "yururlukte"
    low = fold(body)
    if _ANNUL.search(low) and "iptal" in low:
        return "iptal"
    if _REPEAL.search(low):
        return "mulga"
    return "yururlukte"


def build_sections(chunks: list[tuple[str, str | None, str]]) -> Parsed:
    """chunks: (kind, ref, text) sırasıyla. Parçalı maddeler birleştirilir."""
    out = Parsed()
    entries: list[list] = []          # [key, number, [metin parçaları]]
    other: dict[str, list[str]] = {}
    for kind, ref, text in chunks:
        if kind == "title":
            continue
        ak = article_key(ref or "") if kind == "article" else None
        if ak:
            key, num, part, _parts = ak
            last = next((e for e in reversed(entries) if e[0] == key), None)
            if part > 1 and last is not None:
                last[2].append(text)          # aynı maddenin devam parçası
            else:
                entries.append([key, num, [text]])  # yeni madde (kimlik tekrarlanırsa mükerrer)
            continue
        site = {"preamble": SITE_PREAMBLE, "annex": SITE_ANNEX}.get(kind, SITE_TEXT)
        other.setdefault(site, []).append(text)
    for key, num, parts in entries:
        body = "\n".join(parts)
        suffix = key.split(":", 1)[1][len(str(num)):]
        out.sections.append(Section(key=key, number=num, ord=section_ord(num, suffix), text=body, status=classify_status(body)))
    return _with_refs(out, other)


def _with_refs(out: Parsed, other: dict[str, list[str]]) -> Parsed:
    sites: list[tuple[str, str]] = []
    counts: dict[str, int] = {}
    for sec in out.sections:
        counts[sec.key] = counts.get(sec.key, 0) + 1
        site = sec.key if counts[sec.key] == 1 else f"{sec.key}#{counts[sec.key]}"
        sites.append((site, sec.text))
    for site in (SITE_PREAMBLE, SITE_TEXT, SITE_ANNEX):
        if site in other:
            sites.append((site, "\n".join(other[site])))
    for site, text in sites:
        out.site_texts[site] = text
        out.refs.extend(find_refs(site, text))
    return out


def find_refs(site: str, text: str) -> list[Ref]:
    refs: list[Ref] = []
    for m in INTERNAL.finditer(text):
        n, suf = int(m.group(1)), (m.group(2) or "")
        refs.append(Ref("internal", site, f"body:{n}{suf}", n, f"Madde {n}{suf}", m.start(), m.end(), "bu_X_N_madde"))
    for m in EXTERNAL.finditer(text):
        law = f"{int(m.group(1))}/{m.group(2)}"
        n, suf = int(m.group(3)), (m.group(4) or "")
        refs.append(Ref("external", site, law, n, f"Madde {n}{suf}", m.start(), m.end(), "N_YYYY_sayili_yasa"))
    refs.sort(key=lambda r: (r.start, r.kind))
    return refs


def snippet(text: str, start: int, end: int, pad: int = 70) -> str:
    return re.sub(r"\s+", " ", text[max(0, start - pad) : end + pad // 2]).strip()
