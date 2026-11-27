"""As línguas para estudar, escolhidas no assistente da primeira vez (Fase 19).

Sem escolha (instalações de antes do assistente), valem as línguas piloto de languages.toml na
Biblioteca e tudo o que tem texto na configuração de sessão, como antes.
"""

from __future__ import annotations

import json
import sqlite3

from ..db import get_setting, set_setting
from ..i18n import tr
from .rules import load_languages

KEY = "study_langs"


def study_langs(conn: sqlite3.Connection) -> list[str]:
    try:
        codes = json.loads(get_setting(conn, KEY) or "[]")
    except json.JSONDecodeError:
        return []
    known = load_languages()
    return [c for c in codes if isinstance(c, str) and c in known] if isinstance(codes, list) else []


def set_study_langs(conn: sqlite3.Connection, codes: list[str]) -> list[str]:
    known = load_languages()
    if unknown := [c for c in codes if c not in known]:
        raise ValueError(tr("Língua desconhecida: {code}", code=", ".join(unknown)))
    chosen = list(dict.fromkeys(codes))
    set_setting(conn, KEY, json.dumps(chosen))
    return chosen


def first(conn: sqlite3.Connection, codes: list[str]) -> list[str]:
    """As línguas escolhidas que estão em `codes`, ou `codes` inteiro se nenhuma está."""
    chosen = set(study_langs(conn))
    return [c for c in codes if c in chosen] or codes
