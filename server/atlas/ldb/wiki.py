"""Artigos de gramática da Wikipédia em inglês (CC BY-SA 4.0), cada um numa revisão fixa.

São o lado descritivo da coleção: como nos livros, as explicações são achadas pelos termos de
busca do tema (os corpora não têm metalinguagem), e os exemplos citados nelas são conferidos no
texto. O HTML da revisão (a API de parse) vira texto: parágrafos, itens de lista e linhas de
tabela (as células separadas por " | ", o que guarda os paradigmas); sem notas, referências,
caixas de navegação e as seções finais (ver também, referências). Páginas de até ~2500
caracteres, uma nova a cada seção de nível 2; cada página é um item que cita o artigo e a revisão.
"""

from __future__ import annotations

import json
import re
from html.parser import HTMLParser
from pathlib import Path
from typing import Iterator
from urllib.parse import quote

from .model import Doc, Item, Pager

LICENSE = "CC BY-SA 4.0"
API = "https://en.wikipedia.org/w/api.php"
MAX_CHARS = 2500
MIN_BEFORE_BREAK = 400

# (título, revisão): a versão fixa de cada artigo
ARTICLES: dict[str, list[tuple[str, int]]] = {
    "ara": [
        ("Arabic grammar", 1387428824),
        ("Arabic nouns and adjectives", 1381928544),
        ("Arabic verbs", 1387843563),
        ("Broken plural", 1382265378),
        ("Arabic definite article", 1374216977),
        ("Standard Arabic phonology", 1386846749),
        ("Arabic alphabet", 1386701763),
    ],
    "nor": [
        ("Norwegian language", 1383844642),
        ("Bokmål", 1380751331),
        ("Norwegian phonology", 1381984262),
        ("Norwegian orthography", 1380384399),
        ("Danish and Norwegian alphabet", 1386343139),
        # o "V2 word order" fica de fora: os exemplos dele são de várias línguas germânicas, seção
        # por seção (sueco, alemão, islandês), e passariam por norueguês
    ],
}

SKIP_TAGS = {"style", "script", "noscript", "figure", "math", "audio", "video"}
SKIP_CLASSES = {
    "shortdescription", "hatnote", "infobox", "navbox", "navbox-styles", "metadata", "ambox", "sidebar",
    "reflist", "references", "mw-references-wrap", "mw-editsection", "noprint", "thumb", "mw-empty-elt",
    "toc", "sistersitebox", "side-box", "portalbox", "vertical-navbox", "mw-cite-backlink", "reference",
    "mwe-math-element", "gallery", "mw-kartographer-maplink", "authority-control",
}  # fmt: skip
VOID = {"br", "img", "meta", "link", "hr", "input", "wbr", "col", "source", "area", "base", "track", "embed"}
BLOCKS = {"p", "li", "dd", "dt", "caption", "pre", "blockquote"}
HEADINGS = {"h2": 1, "h3": 2, "h4": 3}
# as seções do fim do artigo, sem conteúdo para os temas
STOP = re.compile(
    r"^(see also|references|notes|further reading|external links|bibliography|sources|citations|"
    r"footnotes|works cited|literature|notes and references)$", re.IGNORECASE,
)
# seções sobre outras línguas, fora do documento (o "Broken plural" trata também do hebraico e do
# ge'ez): os exemplos delas não são da língua do tema
OTHER_LANGUAGES: dict[str, set[str]] = {
    "Broken plural": {"Hebrew", "Geʽez & Amharic"},
    "Arabic definite article": {"In other languages"},
}


def slug(title: str) -> str:
    return re.sub(r"[^\w-]+", "_", title).strip("_")


def article_url(title: str, rev: int) -> str:
    return f"https://en.wikipedia.org/w/index.php?title={quote(title.replace(' ', '_'))}&oldid={rev}"


def files() -> list[tuple[str, str]]:
    return [
        (f"wikipedia/{lang}/{slug(title)}.json",
         f"{API}?action=parse&oldid={rev}&prop=text%7Crevid&format=json&formatversion=2"
         "&disableeditsection=1&disablelimitreport=1&disabletoc=1")
        for lang, arts in ARTICLES.items() for title, rev in arts
    ]  # fmt: skip


class _Blocks(HTMLParser):
    """HTML de um artigo → [("heading", nível, texto) | ("text", texto)]."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.out: list[tuple] = []
        self.skip = 0  # profundidade dentro de um elemento descartado
        self.buf: list[str] = []
        self.heading: int | None = None
        self.cells: list[str] | None = None  # a linha de tabela aberta
        self.cell: list[str] | None = None
        self.stopped = False

    def _flush(self) -> None:
        text = " ".join("".join(self.buf).split())
        self.buf = []
        if text and not self.stopped:
            self.out.append(("text", text))

    def handle_starttag(self, tag, attrs):
        if self.stopped:
            return
        if self.skip:
            if tag not in VOID:
                self.skip += 1
            return
        classes = set((dict(attrs).get("class") or "").split())
        if tag in SKIP_TAGS or classes & SKIP_CLASSES or (tag == "sup" and "reference" in classes):
            if tag not in VOID:
                self.skip = 1
            return
        if self.cell is not None:  # dentro de uma célula, tudo é texto da célula
            if tag == "br":
                self.cell.append(" ")
            return
        if tag in HEADINGS:
            self._flush()
            self.heading = HEADINGS[tag]
        elif tag == "tr":
            self._flush()
            self.cells = []
        elif tag in ("td", "th") and self.cells is not None:
            self.cell = []
        elif tag in BLOCKS:
            self._flush()
        elif tag == "br":
            self.buf.append(" ")

    def handle_endtag(self, tag):
        if self.stopped:
            return
        if self.skip:
            self.skip -= 1
            return
        if tag in ("td", "th") and self.cell is not None:
            self.cells.append(" ".join("".join(self.cell).split()))
            self.cell = None
        elif self.cell is not None:
            return
        elif tag == "tr" and self.cells is not None:
            row = [c for c in self.cells if c]
            if row:
                self.out.append(("text", " | ".join(row)))
            self.cells = None
        elif tag in HEADINGS and self.heading is not None:
            text = " ".join("".join(self.buf).split())
            self.buf = []
            if STOP.match(text) and HEADINGS[tag] == 1:
                self.stopped = True
            elif text:
                self.out.append(("heading", self.heading, text))
            self.heading = None
        elif tag in BLOCKS:
            self._flush()

    def handle_data(self, data):
        if self.skip or self.stopped:
            return
        (self.cell if self.cell is not None else self.buf).append(data)

    def close(self):
        super().close()
        self._flush()


def blocks(html: str) -> list[tuple]:
    p = _Blocks()
    p.feed(html)
    p.close()
    return p.out


def article(lang: str, title: str, rev: int, html: str) -> Doc:
    doc = Doc(key=f"ldb/wikipedia/{lang}/{slug(title)}", title=f"{title} (Wikipedia)", lang=lang,
              category="gramatica", meta_lang="eng")  # fmt: skip
    pager = Pager(doc, max_chars=MAX_CHARS)
    skip, skipping = OTHER_LANGUAGES.get(title, set()), False
    for b in blocks(html):
        if b[0] == "heading" and b[1] == 1:
            skipping = b[2] in skip
        if skipping:
            continue
        if b[0] == "heading":
            _, level, text = b
            big = level == 1 and pager.page is not None and len(pager.page.text) >= MIN_BEFORE_BREAK
            pager.add(text, break_before=big)
            doc.sections.append((level, text, pager.page_number))
        else:
            pager.add(b[1])
    url = article_url(title, rev)
    for p in doc.pages:
        p.items = [Item(ref=f"{title}, rev. {rev}", license=LICENSE, author="Wikipedia contributors",
                        url=url, start=0, end=len(p.text))]  # fmt: skip
    return doc


def build(raw: Path) -> Iterator[Doc]:
    for lang, arts in ARTICLES.items():
        for title, rev in arts:
            data = json.loads((raw / "wikipedia" / lang / f"{slug(title)}.json").read_text(encoding="utf-8"))
            parsed = data.get("parse") or {}
            if parsed.get("revid") not in (None, rev):
                raise ValueError(f"{title}: a revisão baixada ({parsed.get('revid')}) não é a fixada ({rev})")
            yield article(lang, title, rev, parsed.get("text") or "")
