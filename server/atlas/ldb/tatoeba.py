"""Tatoeba (tatoeba.org): frases com tradução, CC BY 2.0 FR.

Os exports por língua (refeitos toda semana; a versão é a semana do download, fixada pelas somas
em lock.json): as frases da língua com o autor, os vínculos com as traduções e as frases das
línguas de apoio. Cada frase é um item, com o número, o autor e as traduções (uma por língua de
apoio, a de número mais baixo); páginas de até ~2500 caracteres, na ordem dos números.
"""

from __future__ import annotations

import bz2
from collections import defaultdict
from pathlib import Path
from typing import Iterator

from .model import Doc, Item, Pager

BASE = "https://downloads.tatoeba.org/exports/per_language"
LICENSE = "CC BY 2.0 FR"
# a língua do Isogloss → o código do Tatoeba (o norueguês do Tatoeba é o bokmål)
LANGS = {"nor": "nob", "ara": "ara"}
NAMES = {"nor": "Norwegian Bokmål", "ara": "Arabic"}
SUPPORT = {"eng": "en", "por": "pt", "spa": "es"}  # as traduções guardadas, e como aparecem na página
MAX_CHARS = 2500  # como nos artigos: o bastante para o modelo ler a página inteira


def files() -> list[tuple[str, str]]:
    """(caminho em raw/, endereço) de cada arquivo usado."""
    out = []
    for code in LANGS.values():
        out.append((f"tatoeba/{code}_sentences_detailed.tsv.bz2", f"{BASE}/{code}/{code}_sentences_detailed.tsv.bz2"))
        for s in SUPPORT:
            out.append((f"tatoeba/{code}-{s}_links.tsv.bz2", f"{BASE}/{code}/{code}-{s}_links.tsv.bz2"))
    for s in SUPPORT:
        out.append((f"tatoeba/{s}_sentences.tsv.bz2", f"{BASE}/{s}/{s}_sentences.tsv.bz2"))
    return out


def _rows(path: Path) -> Iterator[list[str]]:
    with bz2.open(path, "rt", encoding="utf-8", newline="") as f:
        for line in f:
            if line := line.rstrip("\r\n"):
                yield line.split("\t")


def _clean(text: str) -> str:
    return " ".join(text.split())


def build(raw: Path) -> Iterator[Doc]:
    base = raw / "tatoeba"
    sentences: dict[str, dict[int, tuple[str, str | None]]] = {}
    links: dict[str, dict[str, dict[int, list[int]]]] = {}
    wanted: dict[str, set[int]] = defaultdict(set)
    for lang, code in LANGS.items():
        sents = {}
        for row in _rows(base / f"{code}_sentences_detailed.tsv.bz2"):
            if len(row) >= 3 and row[0].isdigit() and (text := _clean(row[2])):
                user = row[3] if len(row) > 3 and row[3] not in ("", "\\N") else None
                sents[int(row[0])] = (text, user)
        sentences[lang] = sents
        links[lang] = {}
        for s in SUPPORT:
            by_id: dict[int, list[int]] = defaultdict(list)
            for row in _rows(base / f"{code}-{s}_links.tsv.bz2"):
                if len(row) >= 2 and row[0].isdigit() and row[1].isdigit() and int(row[0]) in sents:
                    by_id[int(row[0])].append(int(row[1]))
                    wanted[s].add(int(row[1]))
            links[lang][s] = by_id
    # as frases das línguas de apoio: só as ligadas a alguma frase das línguas da coleção
    support: dict[str, dict[int, str]] = {}
    for s in SUPPORT:
        need, found = wanted[s], {}
        for row in _rows(base / f"{s}_sentences.tsv.bz2"):
            if len(row) >= 3 and row[0].isdigit() and int(row[0]) in need:
                found[int(row[0])] = _clean(row[2])
        support[s] = found

    for lang in LANGS:
        doc = Doc(key=f"ldb/tatoeba/{lang}", title=f"Tatoeba: {NAMES[lang]} sentences", lang=lang,
                  category="corpus", meta_lang=None)  # fmt: skip
        pager = Pager(doc, max_chars=MAX_CHARS)
        for sid in sorted(sentences[lang]):
            text, user = sentences[lang][sid]
            translations = []
            for s, short in SUPPORT.items():
                tid = min((t for t in links[lang][s].get(sid, []) if t in support[s]), default=None)
                if tid is not None:
                    translations.append({"lang": s, "id": tid, "text": support[s][tid]})
            block = "\n".join([text, *(f"  {SUPPORT[t['lang']]}: {t['text']}" for t in translations)])
            pager.add(block, Item(
                ref=str(sid), license=LICENSE, author=user, url=f"https://tatoeba.org/sentences/show/{sid}",
                data={"translations": translations} if translations else None,
            ))  # fmt: skip
        yield doc
