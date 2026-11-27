"""Configuração de sessão: o que fazer agora, a partir da língua (ou surpresa), do modo, da
duração e de um tema opcional (learn/planner.py; a escolha é do código, sem modelo)."""

from __future__ import annotations

import sqlite3

from fastapi import APIRouter, Depends, Query

from ..learn import planner
from .deps import get_conn, model_ready

router = APIRouter()


@router.get("/api/plan")
def plan_get(
    lang: str | None = None,
    mode: str | None = None,
    minutes: int = Query(10, ge=1, le=60),
    request: str = Query("", max_length=200),
    seed: int | None = None,
    conn: sqlite3.Connection = Depends(get_conn),
) -> dict:
    """As opções para começar uma sessão, da mais indicada à menos indicada; cada uma diz o que
    fazer (`action`) e quanto tempo leva, mais ou menos (`minutes`)."""
    return planner.plan(
        conn, lang=lang or None, mode=mode, minutes=minutes, request=request, seed=seed, model=model_ready(conn)
    )
