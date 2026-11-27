"""As fontes do Language-DB-V1: o que é cada uma, a versão fixa, a licença e os arquivos.

Uma fonte só entra depois de conferida a licença (ROADMAP, Fase 16). Ficam de fora, por ora: o
PADT árabe (CC BY-NC-SA, não comercial), o Common Voice (o download exige aceitar termos com
uma conta), o Wiktionary e o Språkbanken (a seguir) e as gramáticas em domínio público.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Iterator

from ..i18n import N_
from . import tatoeba, ud, wiki
from .model import Doc


@dataclass(frozen=True)
class RawFile:
    path: str  # relativo a data/ldb/raw, com '/'
    url: str


@dataclass(frozen=True)
class Source:
    id: str
    name: str
    version: str
    license: str  # a da fonte; cada item traz a sua (no UD, a de cada treebank)
    license_url: str
    attribution: str  # N_: dita na língua da interface
    homepage: str
    files: tuple[RawFile, ...]
    build: Callable[[Path], Iterator[Doc]]


def _files(pairs: list[tuple[str, str]]) -> tuple[RawFile, ...]:
    return tuple(RawFile(path, url) for path, url in pairs)


SOURCES: dict[str, Source] = {
    s.id: s
    for s in (
        Source(
            id="wikipedia",
            name="Wikipedia",
            version="2026-11-25",  # o dia em que as revisões foram fixadas (wiki.ARTICLES)
            license="CC BY-SA 4.0",
            license_url="https://creativecommons.org/licenses/by-sa/4.0/",
            attribution=N_("Artigos de gramática da Wikipédia em inglês, cada um numa revisão fixa; "
                           "autores: os colaboradores da Wikipédia."),
            homepage="https://en.wikipedia.org",
            files=_files(wiki.files()),
            build=wiki.build,
        ),
        Source(
            id="tatoeba",
            name="Tatoeba",
            version="2026-11-21",  # a semana do export
            license=tatoeba.LICENSE,
            license_url="https://creativecommons.org/licenses/by/2.0/fr/",
            attribution=N_("Frases do Tatoeba (tatoeba.org), cada uma com o número e o autor, e as "
                           "traduções ligadas a ela."),
            homepage="https://tatoeba.org",
            files=_files(tatoeba.files()),
            build=tatoeba.build,
        ),
        Source(
            id="ud",
            name="Universal Dependencies",
            version=ud.TAG,
            license="CC BY-SA 4.0 / CC BY-SA 3.0",
            license_url="https://universaldependencies.org/#license",
            attribution=N_("Frases analisadas dos treebanks Universal Dependencies: norueguês bokmål "
                           "(NDT, CC BY-SA 4.0) e o árabe paralelo (PUD, CC BY-SA 3.0)."),
            homepage="https://universaldependencies.org",
            files=_files(ud.files()),
            build=ud.build,
        ),
    )
}


def pick(ids: list[str] | None) -> list[Source]:
    if not ids:
        return list(SOURCES.values())
    unknown = [i for i in ids if i not in SOURCES]
    if unknown:
        raise KeyError(f"fonte desconhecida: {', '.join(unknown)} (há: {', '.join(SOURCES)})")
    return [SOURCES[i] for i in ids]


def languages() -> set[str]:
    """As línguas (ISO 639-3) que a coleção cobre: as das frases, dos treebanks e dos artigos."""
    return set(tatoeba.LANGS) | set(ud.TREEBANKS) | set(wiki.ARTICLES)


def download_size(lock: dict) -> int:
    """Bytes a baixar de todas as fontes (pelas somas fixadas)."""
    paths = {f.path for s in SOURCES.values() for f in s.files}
    return sum(v.get("size", 0) for k, v in lock["files"].items() if k in paths)
