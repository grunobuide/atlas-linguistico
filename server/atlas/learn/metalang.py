"""Filtro de metalíngua: descarta "exemplos" que são a língua em que o livro explica.

Conferir livro e página não basta em línguas de escrita latina: "likes" está mesmo na
página de uma gramática de alemão escrita em inglês. A pista vem da própria biblioteca.
O texto em letras latinas dos livros de línguas com outra escrita (árabe, russo…) é quase todo
inglês, mais transliteração. Uma palavra quase tão frequente lá quanto nos livros da
língua-alvo é da metalíngua ("likes", "are going"); uma palavra da língua-alvo é rara lá
("schon", "gesehen", "hat").

Só descarta quando todas as palavras do exemplo parecem metalíngua, e só se houver livros
de referência suficientes. Homógrafos isolados ("Gift", "Bad") podem cair; uma frase da
língua-alvo nunca cai inteira.
"""

from __future__ import annotations

import re
import sqlite3
import threading
from collections import Counter

from ..catalog.rules import load_languages

RATIO = 0.5  # frequência na referência / frequência na língua-alvo a partir da qual é metalíngua
MIN_REF_RATE = 0.0005  # e precisa aparecer na referência (≥ 1 página em 2000)
MIN_PAGES = 1000  # páginas de referência e da língua-alvo para o filtro valer
_WORD = re.compile(r"[A-Za-zÀ-ÖØ-öø-ÿĀ-ɏḀ-ỿ]+")

_cache: dict[tuple, tuple[Counter, int]] = {}
_lock = threading.Lock()


def _latin_script(code: str, langs: dict) -> bool:
    return (langs.get(code, {}).get("script") or "Latn") == "Latn"


def _doc_freq(conn: sqlite3.Connection, codes: tuple[str, ...]) -> tuple[Counter, int]:
    """Em quantas páginas cada palavra latina aparece (cache até mudar o número de páginas)."""
    if not codes:
        return Counter(), 0
    marks = ",".join("?" * len(codes))
    stamp = conn.execute(
        f"SELECT COUNT(*), MAX(p.id) FROM pages p JOIN materials m ON m.id = p.material_id "
        f"WHERE m.lang IN ({marks}) AND p.source != 'none'",
        codes,
    ).fetchone()
    key = (codes, tuple(stamp))
    with _lock:
        if key in _cache:
            return _cache[key]
    df: Counter = Counter()
    pages = 0
    for (text,) in conn.execute(
        f"SELECT p.text FROM pages p JOIN materials m ON m.id = p.material_id "
        f"WHERE m.lang IN ({marks}) AND p.source != 'none'",
        codes,
    ):
        pages += 1
        df.update({w.casefold() for w in _WORD.findall(text or "")})
    df = Counter({w: n for w, n in df.items() if n >= 2})  # metade do vocabulário é hápax
    with _lock:
        for k in [k for k in _cache if k[0] == codes]:
            del _cache[k]
        _cache[key] = (df, pages)
    return df, pages


def _reference_langs(conn: sqlite3.Connection, lang: str) -> tuple[str, ...]:
    langs = load_languages()
    have = [r[0] for r in conn.execute("SELECT DISTINCT lang FROM materials WHERE extracted_at IS NOT NULL")]
    return tuple(sorted(c for c in have if c and c != lang and not _latin_script(c, langs)))


def is_metalanguage(words: list[str], ref: tuple[Counter, int], own: tuple[Counter, int]) -> bool:
    (rdf, rn), (odf, on) = ref, own
    if not words or rn < MIN_PAGES or on < MIN_PAGES:
        return False
    for w in words:
        r = rdf.get(w, 0) / rn
        o = max(odf.get(w, 0), 1) / on
        if r < MIN_REF_RATE or r / o < RATIO:
            return False  # ao menos uma palavra é da língua-alvo
    return True


def metalanguage_share(conn: sqlite3.Connection, lang: str, text: str) -> float:
    """A fração das palavras (escrita latina) que parecem metalíngua. Para os exemplos de uma
    seção da lição, em que um comentário do livro ("Pamela and hun are the subjects") cita
    palavras da língua-alvo e passaria pela regra de filter_units. 0.0 sem referência."""
    ref_langs = _reference_langs(conn, lang)
    words = [w.casefold() for w in _WORD.findall(text or "") if len(w) >= 2]
    if not ref_langs or not words:
        return 0.0
    ref, own = _doc_freq(conn, ref_langs), _doc_freq(conn, (lang,))
    return sum(is_metalanguage([w], ref, own) for w in words) / len(words)


def filter_units(conn: sqlite3.Connection, lang: str, units: list[dict]) -> tuple[list[dict], list[dict]]:
    """Separa (mantidos, descartados). Olha o texto em escrita latina, ou a transliteração
    quando foi ela que se achou na página de uma língua de outra escrita."""
    langs = load_languages()
    latin = _latin_script(lang, langs)
    ref_langs = _reference_langs(conn, lang)
    if not ref_langs:
        return units, []
    ref = _doc_freq(conn, ref_langs)
    own = _doc_freq(conn, (lang,))
    kept, dropped = [], []
    for u in units:
        if latin:
            source = u.get("text") or ""
        elif u.get("evidence") == "translit":
            source = u.get("translit") or ""
        else:
            kept.append(u)
            continue
        words = [w.casefold() for w in _WORD.findall(source) if len(w) >= 2]
        (dropped if is_metalanguage(words, ref, own) else kept).append(u)
    return kept, dropped
