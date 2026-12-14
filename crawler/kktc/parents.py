"""Parent law of a regulation (OPUS-GOREVLER-4 item 8).

Regulations open with the law they are made under, in one of these forms:

    ŞİRKETLER YASASI (28/1974, 7/1977, ... Sayılı Yasalar) Bakanlar Kurulu,
    Şirketler Yasası'nın 93, 97 ... maddelerinin verdiği yetkiye dayanarak ...

    Bakanlar Kurulu, 60/2000 sayılı "Atatürk Öğretmen Akademisi Kuruluş
    Yasası'nın 6(2)(A) maddesi uyarınca ...

The law's name is matched against the titles of the laws we hold (the first
number in the header is often an amendment, e.g. Şirketler Yasası is Fasıl
113); a "n/yyyy sayılı" number is used when the name does not match.
"""
from __future__ import annotations

import re
from typing import Iterable, Optional

from .amendments import is_amendment
from .textproc import fold_tr

# "MAL VE HİZMETLER (DÜZENLEME VE DENETİM) YASASI (21/1977, ..." -> name, first number
_HEADER = re.compile(
    r"((?:[A-ZÇĞİÖŞÜÂÎÛ0-9][A-ZÇĞİÖŞÜÂÎÛ0-9'’\-.,]*\s+|\([A-ZÇĞİÖŞÜÂÎÛ ,\-]+\)\s+){1,14})YASASI\s*\(+\s*(?:FASIL\s*(\d+)|(\d{1,3})\s*/\s*((?:19|20)\d{2}))"
)
# "ÇOCUKLAR YASASI (Fasıl 352, ..." / "YABANCILAR VE MUHACERET YASASI Fasıl 105"
_FASIL = re.compile(r"YASASI\s*\(?\s*Fas[ıiIİ][lıI]\s*(\d+)", re.I)
# "AVUKATLAR YASASI 14 A Maddesi Uyarınca": an upper-case law name alone
_NAME_ONLY = re.compile(r"((?:[A-ZÇĞİÖŞÜÂÎÛ][A-ZÇĞİÖŞÜÂÎÛ'’\-.,]*\s+|\([A-ZÇĞİÖŞÜÂÎÛ ,\-]+\)\s+){1,14})YASASI\b")
# "Şirketler Yasası'nın 93 ... maddesinin" / "Yasasının 4' üncü maddesinin"
_PROSE = re.compile(r"([A-ZÇĞİÖŞÜ][\wçğıöşüâîû()\- ,]{3,140}?\s+Yasası)\s*['’]?\s*n[ıi]n\b")
# "Fasıl 274 Evlȃt Edinme Yasası", "Fasıl 189 Tereke İdare Yasası Altında": the chapter before the name
_FASIL_BEFORE = re.compile(r"Fas[ıiIİ][lıI]\s*(\d+)\s+([^()\d\n]{3,80}?Yasas[ıiIİ])", re.I)
# Turkish letters read as cp1252 ("YASASý", "Sayýlý"; 2006 PDFs)
_MOJIBAKE = str.maketrans({"ý": "ı", "þ": "ş", "ð": "ğ", "Ý": "İ", "Þ": "Ş", "Ð": "Ğ"})
# "Yüksek Mahkeme Anayasa'nın 154'üncü maddesinin (kendisine) verdiği yetkiye dayanarak"
_ANAYASA = re.compile(
    r"Anayasa(?:s[ıi])?\s*['’]?\s*n[ıi]n\s+\d+\s*['’]?\s*\w*\s+[Mm]addesi\w*\s+(?:kendisine\s+)?verdi[ğg]i\s+yetki"
)
ANAYASA_ID = "anayasa-kktc-anayasasi"
# The end of a consolidation note: "(26.10.2001 – R.G. 111 – ...) Sayılı Tüzükler İle Birleştirilmiş Şekli)"
_CONSOLIDATED = re.compile(r"Birle[şs]tirilmi[şs]\s+[ŞS]ekli\W{0,3}", re.I)
# Leading chapter in a law's title: "Fasıl 254 ECZACILIK VE ZEHİRLER YASASI", "BÖLÜM 154 CEZA YASASI"
_CHAPTER = re.compile(r"^\s*(?:fas[ıi]l|b[öo]l[üu]m)\s*\d+\s+", re.I)
# "60/2000 sayılı"
_NUMBER = re.compile(r"(?<![\d/])(\d{1,3})\s*/\s*((?:19|20)\d{2})\s*s\s*ay[ıi]l[ıi]\b", re.I)


def _key(name: str) -> str:
    text = fold_tr(name)
    text = re.sub(r"\([^)]*\)", " ", text)
    text = re.sub(r"[^a-z\s]", " ", text)
    text = re.sub(r"\b\d+\b", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def _same_words(a: list[str], b: list[str]) -> bool:
    """Word by word, one a prefix of the other, at least five letters shared (endüstri/endüstrisi)."""
    if len(a) != len(b) or len(a) < 2:
        return False
    return all(x == y or (min(len(x), len(y)) >= 5 and (x.startswith(y) or y.startswith(x))) for x, y in zip(a, b))


class LawIndex:
    """Laws (type yasa) by normalized title and by id."""

    def __init__(self, laws: Iterable[tuple[str, str]], extra_ids: Iterable[str] = ()):
        # extra_ids: other parents a regulation may name (the Anayasa), by id only
        self.ids: set[str] = set(extra_ids)
        self.by_key: dict[str, list[str]] = {}
        for doc_id, title in laws:
            self.ids.add(doc_id)
            # Amendment laws ("Şirketler (Değişiklik) Yasası") are never a parent.
            if is_amendment(title):
                continue
            key = _key(_CHAPTER.sub("", re.sub(r"^\s*\d{1,3}\s*/\s*\d{4}\s+say[ıi]l[ıi]\s+", "", title, flags=re.I)))
            self.by_key.setdefault(key, []).append(doc_id)

    def by_name(self, name: str) -> Optional[str]:
        key = _key(name)
        # Strip leading words that are not part of the name ("Bakanlar Kurulu, ...");
        # at each step also the same words up to a suffix ("Turizm Endüstrisi Teşvik"
        # in the regulation, "Turizm Endüstri Teşvik" as the law's title). Without
        # that, stripping went on to "Teşvik Yasası" and the wrong law (30 Nov 2026).
        words = key.split()
        for start in range(len(words)):
            rest = words[start:]
            ids = self.by_key.get(" ".join(rest))
            if ids:
                return ids[0] if len(ids) == 1 else sorted(ids, key=len)[0]
            # Not on a remnant such as "Şirketleri Yasası" (Lisanslı Harita Kadastro
            # ... Şirketleri Yasası is not the Şirketler Yasası).
            if len(rest) >= 3:
                fuzzy = {doc_id for other, ids in self.by_key.items() if _same_words(rest, other.split()) for doc_id in ids}
                if len(fuzzy) == 1:
                    return fuzzy.pop()
        return None

    def by_number(self, number: str, year: str) -> Optional[str]:
        doc_id = f"yasa-{int(number)}-{year}"
        return doc_id if doc_id in self.ids else None


def parent_law(head: str, index: LawIndex) -> Optional[str]:
    """The id of the law a regulation is made under, from its opening text."""
    text = re.sub(r"\s+", " ", (head or "").translate(_MOJIBAKE))
    # "YASASý" became "YASASı": upper case again for the header patterns
    text = re.sub(r"\b([A-ZÇĞİÖŞÜ]{3,})ı\b", r"\1I", text)
    # Skip the list of amending instruments ("[(5.2.2009 – R.G. 27 – ...)]").
    opening = re.sub(r"\[\((?:[^\[\]]){0,3000}?\]", " ", text)[:1500]
    # Made by a court under the Anayasa (Yüksek İdare / Anayasa Mahkemesi tüzükleri)
    if ANAYASA_ID in index.ids and _ANAYASA.search(opening):
        return ANAYASA_ID
    found = _scan(opening, index)
    if found:
        return found
    # A long consolidation note in round brackets ("(26.10.2001 – R.G. 111 – ...)
    # Sayılı Tüzükler İle Birleştirilmiş Şekli)", 2001 Petrol Ürünleri: 3,400
    # characters) hides the law: read on after it.
    end = _CONSOLIDATED.search(text[:6000])
    if end and end.start() > 1000:
        after = text[end.end():][:1500]
        if ANAYASA_ID in index.ids and _ANAYASA.search(after[:600]):
            return ANAYASA_ID
        return _scan(after, index)
    return None


def _scan(text: str, index: LawIndex) -> Optional[str]:
    for match in _HEADER.finditer(text):
        name = match.group(1) + "YASASI"
        found = index.by_name(name)
        if found:
            return found
        if match.group(2):
            fasil = f"yasa-fasil-{match.group(2)}"
            if fasil in index.ids:
                return fasil
        elif match.group(3):
            found = index.by_number(match.group(3), match.group(4))
            if found:
                return found
    for match in _FASIL.finditer(text):
        fasil = f"yasa-fasil-{match.group(1)}"
        if fasil in index.ids:
            return fasil
    for match in _NAME_ONLY.finditer(text):
        found = index.by_name(match.group(1) + "YASASI")
        if found:
            return found
    for match in _PROSE.finditer(text):
        # Not inside quoted new wording of an amending regulation ('"(C) ... Ceza
        # Yasasının cinsel nitelikli suçlar ..."', tuzuk-185-2026).
        before = text[: match.start()]
        if before.count('"') % 2 or before.count("“") > before.count("”"):
            continue
        found = index.by_name(match.group(1))
        if found:
            return found
    # Last: a chapter named before the law, when the name agrees with that chapter's title
    for match in _FASIL_BEFORE.finditer(text):
        fasil = f"yasa-fasil-{match.group(1)}"
        if fasil in index.ids and index.by_name(match.group(2)) == fasil:
            return fasil
    for match in _NUMBER.finditer(text):
        found = index.by_number(match.group(1), match.group(2))
        if found:
            return found
    return None


_REG_KIND = re.compile(r"\b(?:tuzugu|tuzuk|emirnamesi|yonetmeligi|teblig[i]?|kararnamesi)\s*$")


def parent_by_title(title: str, index: LawIndex) -> Optional[str]:
    """'1955 Tereke İdare Tüzüğü' -> 'Tereke İdare Yasası' when such a law is
    held under exactly that name. Only an exact name: stripping words would
    take 'Lefke Belediyesi Kanalizasyon Tüzüğü' to some 'Kanalizasyon Yasası'."""
    folded = _key(title or "")
    if not _REG_KIND.search(folded):
        return None
    name = _REG_KIND.sub("yasasi", folded)
    name = re.sub(r"^(?:kktc|kuzey kibris turk cumhuriyeti)\s+", "", name).strip()
    ids = index.by_key.get(name)
    return ids[0] if ids and len(ids) == 1 else None
