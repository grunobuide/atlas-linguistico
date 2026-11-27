"""O que um construtor de fonte devolve: documentos (os futuros materiais), em páginas, cada página
com os seus itens citáveis e o trecho de cada um no texto."""

from __future__ import annotations

from dataclasses import dataclass, field

from ..content.text import clean_page_text


@dataclass
class Item:
    ref: str  # o nº da frase, o sent_id, o artigo e a revisão
    license: str
    author: str | None = None
    url: str | None = None
    data: dict | None = None  # traduções, anotação
    start: int = 0  # o trecho na página (preenchido por Pager)
    end: int = 0


@dataclass
class Page:
    text: str = ""
    label: str | None = None
    items: list[Item] = field(default_factory=list)


@dataclass
class Doc:
    key: str  # estável: "ldb/tatoeba/nor"
    title: str
    lang: str  # ISO 639-3 como em catalog/languages.toml
    category: str  # "corpus" (frases) ou "gramatica" (descrições)
    meta_lang: str | None  # a língua em que o texto explica; None num corpus
    pages: list[Page] = field(default_factory=list)
    sections: list[tuple[int, str, int]] = field(default_factory=list)  # (nível, título, página)


class Pager:
    """Junta blocos de texto em páginas: até `per_page` itens, ou até `max_chars` caracteres.
    Cada bloco é um item (ou parte do item que abriu a página, em `extend`)."""

    def __init__(self, doc: Doc, *, per_page: int | None = None, max_chars: int | None = None):
        self.doc, self.per_page, self.max_chars = doc, per_page, max_chars
        self.page: Page | None = None

    def _full(self, extra: int) -> bool:
        p = self.page
        if p is None:
            return True
        if self.per_page and len(p.items) >= self.per_page:
            return True
        return bool(self.max_chars and p.text and len(p.text) + extra > self.max_chars)

    def new_page(self, label: str | None = None) -> Page:
        if self.page is not None and not self.page.text:
            self.page.label = label  # a página vazia que já existe serve
            return self.page
        self.page = Page(label=label)
        self.doc.pages.append(self.page)
        return self.page

    def add(self, text: str, item: Item | None = None, *, break_before: bool = False) -> None:
        """Um bloco na página atual, ou numa nova se não cabe (ou com `break_before`). `item`: o
        item do bloco; sem ele, o bloco estende o último item da página, se houver."""
        text = clean_page_text(text)  # como o texto extraído dos livros (NFC, marcas do árabe)
        if not text:
            return
        if break_before or self._full(len(text) + 1):
            self.new_page()
        p = self.page or self.new_page()
        start = len(p.text) + (1 if p.text else 0)
        p.text = f"{p.text}\n{text}" if p.text else text
        if item is not None:
            item.start, item.end = start, len(p.text)
            p.items.append(item)
        elif p.items:
            p.items[-1].end = len(p.text)

    @property
    def page_number(self) -> int:
        return len(self.doc.pages)
