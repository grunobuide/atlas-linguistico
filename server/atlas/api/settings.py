"""Línguas da interface e de apoio (Fase 15), guardadas no servidor.

- ui_lang: a língua das telas e das mensagens do servidor (en, pt ou es); sem escolha, o
  navegador decide (inglês);
- support_lang: a língua em que o tutor explica e traduz; sem escolha própria, a da interface.
  Trocá-la põe na fila o que falta nessa língua (ver learn/support.py).
"""

from __future__ import annotations

import sqlite3

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from .. import i18n, jobs
from ..db import get_setting, set_setting
from ..i18n import tr
from ..learn import support
from .deps import get_conn

router = APIRouter()


class SettingsUpdate(BaseModel):
    ui_lang: str
    support_lang: str | None = None


def describe(conn: sqlite3.Connection) -> dict:
    return {
        "ui_lang": i18n.valid(get_setting(conn, "ui_lang")),
        "support_lang": i18n.valid(get_setting(conn, "support_lang")),
        "langs": list(i18n.LANGS),
        "support": support.support_lang(conn),  # a língua de apoio em vigor
        "translating": job if (job := jobs.latest(conn, "support")) and job["running"] else None,
    }


@router.get("/api/settings")
def settings_get(conn: sqlite3.Connection = Depends(get_conn)) -> dict:
    return describe(conn)


@router.put("/api/settings")
def settings_put(body: SettingsUpdate, conn: sqlite3.Connection = Depends(get_conn)) -> dict:
    ui = i18n.valid(body.ui_lang)
    if not ui:
        raise HTTPException(400, tr("Língua desconhecida: {code}", code=body.ui_lang))
    if body.support_lang and not i18n.valid(body.support_lang):
        raise HTTPException(400, tr("Língua desconhecida: {code}", code=body.support_lang))
    set_setting(conn, "ui_lang", ui)
    set_setting(conn, "support_lang", i18n.valid(body.support_lang) or "")
    i18n.set_default(ui)
    support.prepare(conn)  # o que falta na língua de apoio (com um modelo real)
    return describe(conn)
