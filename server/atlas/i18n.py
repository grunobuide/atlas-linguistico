"""Língua das mensagens do servidor (Fase 15): erros, nomes das tarefas na fila, os porquês do
planejador, os rótulos do perfil e os enunciados dos exercícios.

As frases ficam no código em português, como sempre estiveram: `tr("Tema não encontrado")`.
Os catálogos atlas/locales/en.json e es.json dão a tradução de cada frase; uma frase sem
tradução sai em português. {nome} é trocado pelo argumento de mesmo nome:
`tr("Língua desconhecida: {code}", code=code)`. O plural: `trn(um, vários, n)`, e no catálogo
a lista [um, vários]. Frase guardada numa constante: N_("...") marca, tr(constante) traduz.
tests/test_i18n.py confere os catálogos.

A língua de cada pedido vem do cabeçalho X-Atlas-Lang (api/__init__.py). Fora de um pedido (as
tarefas em segundo plano), vale a língua padrão: a interface guardada nas configurações
(`ui_lang`), aplicada ao subir o servidor e a cada troca.

A língua de apoio (`support_lang`) é outra coisa: é a do tutor, que explica e traduz nela
(ver learn/support.py). Sem escolha própria, segue a da interface.
"""

from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from contextvars import ContextVar
from functools import cache
from pathlib import Path

LANGS = ("en", "pt", "es")
SOURCE = "pt"  # a língua das frases no código

_lang: ContextVar[str | None] = ContextVar("atlas_lang", default=None)
_default = ["en"]


def valid(code: str | None) -> str | None:
    code = (code or "").strip().lower()[:2]
    return code if code in LANGS else None


def set_default(code: str | None) -> None:
    """A língua fora dos pedidos (tarefas em segundo plano, linha de comando)."""
    if code := valid(code):
        _default[0] = code


def default() -> str:
    return _default[0]


def current() -> str:
    return _lang.get() or _default[0]


@contextmanager
def using(code: str | None):
    """A língua de um trecho (um pedido HTTP; nos testes, uma língua escolhida)."""
    token = _lang.set(valid(code))
    try:
        yield
    finally:
        _lang.reset(token)


@cache
def catalog(code: str) -> dict:
    if code == SOURCE:
        return {}
    path = Path(__file__).parent / "locales" / f"{code}.json"
    return json.loads(path.read_text(encoding="utf-8"))


def N_(msg: str) -> str:
    """Marca uma frase guardada numa constante (traduzida depois, com tr(variável))."""
    return msg


def tr(msg: str, **params) -> str:
    value = catalog(current()).get(msg)
    text = value if isinstance(value, str) else msg
    return text.format(**params) if params else text


def trn(one: str, other: str, n: int, **params) -> str:
    value = catalog(current()).get(one)
    forms = value if isinstance(value, list) else (one, other)
    return forms[0 if n == 1 else 1].format(n=n, **params)


def in_text(name: str) -> str:
    """Um nome de língua no meio da frase: \"em norueguês\", \"in Norwegian\"."""
    return name if current() == "en" else name.lower()


def load_default(conn: sqlite3.Connection) -> None:
    """Ao subir o servidor: a língua guardada vale para as tarefas em segundo plano."""
    from .db import get_setting

    set_default(get_setting(conn, "ui_lang"))
