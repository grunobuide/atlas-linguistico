"""Limpeza do texto extraído, forma normalizada para busca e trechos com destaque."""

from __future__ import annotations

import re
import unicodedata
from functools import lru_cache

# Letras de cada escrita (ISO 15924), para medir quanto da escrita da língua o PDF entrega.
SCRIPT_RANGES: dict[str, str] = {
    "Arab": "؀-ۿݐ-ݿࢠ-ࣿ",
    "Cyrl": "Ѐ-ԯ",
    "Grek": "Ͱ-Ͽἀ-῿",
    "Hebr": "֐-׿",
    "Deva": "ऀ-ॿ",
    "Hans": "㐀-䶿一-鿿",
    "Hant": "㐀-䶿一-鿿",
    "Jpan": "぀-ヿ㐀-䶿一-鿿",
    "Kore": "가-힯ᄀ-ᇿ㄰-㆏",
    "Geor": "Ⴀ-ჿ",
    "Armn": "԰-֏",
    "Thai": "฀-๿",
}

# Ligaturas latinas (ﬁ) e formas de apresentação árabes (ﻗ, ﻷ): viram letras comuns.
# O resto fica intacto — NFKC geral destruiria IPA (pʰ → ph).
_COMPAT = re.compile("[ﬀ-ﬆﭐ-﷿ﹰ-﻿]")
_CONTROL = re.compile("[\x00-\x08\x0b\x0c\x0e-\x1f\x7f￾￿]")
_AR_MARKS = "ً-ٰٟ"
_AR_BASE = "ء-يٱ-ۓ"
_MARK_FIRST = re.compile(f"([{_AR_MARKS}]+)([{_AR_BASE}])")
_MARK_AFTER_GAP = re.compile(f"(?:^|[\\s(\\[«\"'/])[{_AR_MARKS}]", re.M)
_AR_MARK = re.compile(f"[{_AR_MARKS}]")
_TRAILING = re.compile(r"[ \t ]+\n")
_BLANKS = re.compile(r"\n{3,}")
_ALEF = str.maketrans({"أ": "ا", "إ": "ا", "آ": "ا", "ٱ": "ا"})


def _fix_arabic_mark_order(text: str) -> str:
    """Alguns PDFs emitem a vogal árabe antes da letra (َﻗْﺪ em vez de قَدْ).

    Em texto lógico uma marca nunca vem depois de espaço; se isso é frequente na página,
    o PDF está no modo "marca primeiro" e cada marca é movida para depois da sua letra.
    """
    marks = len(_AR_MARK.findall(text))
    if marks < 4:
        return text
    if len(_MARK_AFTER_GAP.findall(text)) / marks < 0.15:
        return text
    return _MARK_FIRST.sub(r"\2\1", text)


def clean_page_text(text: str) -> str:
    text = _CONTROL.sub("", text)
    text = _COMPAT.sub(lambda m: unicodedata.normalize("NFKC", m.group()), text)
    text = _fix_arabic_mark_order(text)
    text = unicodedata.normalize("NFC", text)
    text = _TRAILING.sub("\n", text)
    text = _BLANKS.sub("\n\n", text)
    return text.strip()


def search_form(text: str) -> str:
    """Forma usada no índice: árabe sem vogais/tatwil e com alef unificado.

    Espaços e quebras de linha viram um espaço só, para frases atravessarem linhas.
    Diacríticos latinos e caixa ficam a cargo do tokenizador (trigram remove_diacritics).
    """
    return " ".join(_AR_MARK.sub("", text).replace("ـ", "").translate(_ALEF).split())


def script_coverage(texts: list[str], script: str | None) -> float | None:
    """Fração das letras do livro que estão na escrita da língua (None para escrita latina)."""
    rng = SCRIPT_RANGES.get(script or "")
    if not rng:
        return None
    in_script = re.compile(f"[{rng}]")
    target = letters = 0
    for t in texts:
        for ch in t:
            if ch.isalpha():
                letters += 1
                if in_script.match(ch):
                    target += 1
    return round(target / letters, 4) if letters else None


def script_letters(text: str, script: str | None) -> int:
    """Quantas letras de `text` estão na escrita `script` (0 para escrita latina)."""
    rng = SCRIPT_RANGES.get(script or "")
    return len(re.findall(f"[{rng}]", text)) if rng else 0


# Diacríticos soltos que PDFs emitem como caracteres próprios (ba¯bun, sˇahrun, kabı-run),
# letras modificadoras (ʿ ʾ) e pontuação usada em transliteração.
_TRANSLIT_DROP = re.compile("[\u00a8\u00af\u00b4\u00b8\u02b0-\u02ff'\u2019\u2018`\\-\u2010\u00b7.\ufffd]")
_REPEAT = re.compile(r"(.)\1+")


def translit_fold(text: str) -> str:
    """Forma para comparar transliterações e escrita latina entre livros e respostas.

    kitāb, kitaab, kita¯b e KITĀB viram todos "kitab": sem diacríticos, caixa, ʿ/ʾ,
    hífens, e com letras repetidas reduzidas (vogal longa e geminação variam entre livros).
    """
    text = _TRANSLIT_DROP.sub("", text.replace("ı", "i"))
    text = unicodedata.normalize("NFKD", text.lower())
    text = "".join(ch for ch in text if not unicodedata.combining(ch))
    return " ".join(_REPEAT.sub(r"\1", text).split())


# Diacrítico solto depois da letra → diacrítico combinado (a¯ → ā, sˇ → š, t˙ → ṭ, h˘ → ḫ).
_LOOSE_MARK = re.compile("([A-Za-z])([¯ˇ˘˙´¨])")
_COMBINING = {"¯": "̄", "ˇ": "̌", "´": "́", "¨": "̈"}
_DOT_BELOW = set("tTsSdDzZhH")  # consoantes enfáticas e faríngeas: ṭ ṣ ḍ ẓ ḥ


def _combine(m: re.Match) -> str:
    base, mark = m.group(1), m.group(2)
    if mark == "˙":
        comb = "̣" if base in _DOT_BELOW else "̇"
    elif mark == "˘":
        comb = "̮" if base in "hH" else "̆"
    else:
        comb = _COMBINING[mark]
    return unicodedata.normalize("NFC", base + comb)


def repair_translit(text: str) -> str:
    """Desfaz o ruído que alguns PDFs deixam na transliteração (ba¯bun → bābun, kabı-run → kabīrun).

    O caractere de substituição (glifo de ʿ/ʾ sem mapeamento) vira um apóstrofo neutro.
    """
    text = re.sub("ı[-¯]", "ī", text)
    text = _LOOSE_MARK.sub(_combine, text)
    return text.replace("ı", "i").replace("�", "’")


# ---------------------------------------------------------------- trechos


@lru_cache(maxsize=8192)
def _fold_char(c: str) -> str:
    base = unicodedata.normalize("NFD", c)[0].lower()
    return base if len(base) == 1 else c  # mantém 1:1 com o texto original


def fold(text: str) -> str:
    """Caixa e diacríticos latinos removidos, preservando o comprimento (para mapear posições)."""
    return "".join(_fold_char(c) for c in text)


def make_snippet(text: str, terms: list[str], width: int = 260) -> list[dict]:
    """Trecho em volta da primeira ocorrência, como segmentos {text, hit}."""
    flat = text.replace("\n", " ")
    folded = fold(flat)
    spans: list[tuple[int, int]] = []
    for t in {fold(t) for t in terms if t}:
        start = 0
        while (i := folded.find(t, start)) != -1:
            spans.append((i, i + len(t)))
            start = i + len(t)
    if not spans:
        return [{"text": flat[:width] + ("…" if len(flat) > width else ""), "hit": False}]
    spans.sort()
    merged: list[list[int]] = []
    for a, b in spans:
        if merged and a <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], b)
        else:
            merged.append([a, b])

    lo = max(0, merged[0][0] - width // 3)
    if lo > 0 and (sp := flat.find(" ", lo, merged[0][0])) != -1:
        lo = sp + 1
    hi = min(len(flat), lo + width)
    if hi < len(flat) and (sp := flat.rfind(" ", max(lo, merged[0][1]), hi)) != -1:
        hi = sp

    out: list[dict] = []
    if lo > 0:
        out.append({"text": "…", "hit": False})
    pos = lo
    for a, b in merged:
        if a >= hi:
            break
        a, b = max(a, lo), min(b, hi)
        if a > pos:
            out.append({"text": flat[pos:a], "hit": False})
        out.append({"text": flat[a:b], "hit": True})
        pos = b
    if pos < hi:
        out.append({"text": flat[pos:hi], "hit": False})
    if hi < len(flat):
        out.append({"text": "…", "hit": False})
    return out


# ---------------------------------------------------------------- romanização (cirílico, grego)
# Escritas alfabéticas com romanização regular: a resposta pode vir em letras latinas mesmo
# quando o livro não traz transliteração. Aceita a forma prática (zh, sh, ya) e a científica
# (ž, š, ja); diacríticos e letras dobradas somem em translit_fold.

_CYRL_PRACTICAL = dict(zip(
    "абвгдеёжзийклмнопрстуфхцчшщъыьэюяіїєґўјљњћђџ",
    "a b v g d e yo zh z i y k l m n o p r s t u f kh ts ch sh shch _ y _ e yu ya i yi ye g w j lj nj c dj dz".split(),
))  # fmt: skip
_CYRL_SCIENTIFIC = {
    **_CYRL_PRACTICAL,
    **dict(zip("ёжйхцчшщэюяїє", "ë ž j x c č š šč è ju ja ji je".split())),
}
_GREK = dict(zip(
    "αβγδεζηθικλμνξοπρσςτυφχψω",
    "a v g d e z i th i k l m n x o p r s s t y f ch ps o".split(),
))  # fmt: skip
_GREK_ALT = {**_GREK, "β": "b", "η": "e", "υ": "i", "χ": "kh", "ξ": "ks"}
ROMANIZABLE = {"Cyrl", "Grek"}


def _apply(table: dict[str, str], text: str) -> str:
    out = []
    for ch in text:
        low = ch.lower()
        r = table.get(low)
        out.append(ch if r is None else ("" if r == "_" else r))
    return "".join(out)


def romanizations(text: str, script: str | None, lang: str | None = None) -> list[str]:
    """Romanizações aceitas para comparar com a resposta (vazio se a escrita não tem regra)."""
    if script == "Cyrl":
        tables = [_CYRL_PRACTICAL, _CYRL_SCIENTIFIC, {**_CYRL_PRACTICAL, "ё": "e"}]  # ё escrito como е
        if lang in ("ukr", "bel"):
            tables.append({**_CYRL_PRACTICAL, "г": "h", "и": "y", "е": "e", "є": "ie"})
        base = text
    elif script == "Grek":
        tables = [_GREK, _GREK_ALT]
        base = "".join(c for c in unicodedata.normalize("NFD", text) if not unicodedata.combining(c))
    else:
        return []
    return list(dict.fromkeys(_apply(t, base) for t in tables))
