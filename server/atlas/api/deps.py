"""Dependências comuns das rotas: conexão por requisição, tarefas e modelo de extração."""

from __future__ import annotations

import sqlite3
from typing import Iterator

from fastapi import HTTPException

from .. import jobs
from ..ai import providers
from ..ai.errors import ProviderError
from ..config import get_settings
from ..db import connect


def get_conn() -> Iterator[sqlite3.Connection]:
    conn = connect(get_settings().db_path)
    try:
        yield conn
    finally:
        conn.close()


def latest(conn: sqlite3.Connection, kind: str, **refs) -> dict:
    """A tarefa em andamento (ou a última) de um tipo; {"running": False} se não há nenhuma."""
    return jobs.latest(conn, kind, **refs) or {"running": False}


def model_ready(conn: sqlite3.Connection) -> bool:
    """Há um modelo real para montar temas e preparar lições? (o mock não serve)"""
    try:
        providers.JsonModel(conn, get_settings()).close()
    except ProviderError:
        return False
    return True


def check_json_model(conn: sqlite3.Connection) -> None:
    """Falha cedo (400) se o provedor atual não serve para extrair dos livros (mock)."""
    try:
        providers.JsonModel(conn, get_settings()).close()
    except ProviderError as e:
        raise HTTPException(400, str(e)) from e
