"""O assistente da primeira vez (Fase 19; a lógica em atlas/firstrun.py)."""

from __future__ import annotations

import sqlite3

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from .. import firstrun, jobs
from ..config import get_settings
from .deps import get_conn

router = APIRouter()


class StudyLangs(BaseModel):
    langs: list[str]


class KeyIn(BaseModel):
    provider: str
    key: str = ""
    base_url: str | None = None


class LibraryIn(BaseModel):
    path: str = ""


@router.get("/api/setup")
def setup_get(conn: sqlite3.Connection = Depends(get_conn)) -> dict:
    return firstrun.state(conn, get_settings())


@router.put("/api/setup/languages")
def setup_languages(body: StudyLangs, conn: sqlite3.Connection = Depends(get_conn)) -> dict:
    try:
        return {"study_langs": firstrun.set_study_langs(conn, body.langs)}
    except ValueError as e:
        raise HTTPException(400, str(e)) from e


@router.put("/api/setup/key")
def setup_key(body: KeyIn) -> dict:
    """Grava a chave em server/.env; a resposta diz só se há chave (o valor não volta)."""
    try:
        firstrun.save_key(body.provider, body.key, body.base_url)
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    return {"keys": firstrun.keys(get_settings())}


@router.get("/api/setup/ollama")
def setup_ollama() -> dict:
    return firstrun.ollama(get_settings())


@router.post("/api/setup/test")
async def setup_test(conn: sqlite3.Connection = Depends(get_conn)) -> dict:
    return await firstrun.test_tutor(conn, get_settings())


@router.post("/api/setup/library/look")
def setup_library_look(body: LibraryIn) -> dict:
    from pathlib import Path

    path = Path(body.path.strip().strip('"')).expanduser()
    if not body.path.strip() or not path.is_absolute():
        return {"path": body.path, "exists": False, "files": 0, "books": 0, "partial": False}
    return firstrun.look(path)


@router.put("/api/setup/library")
def setup_library(body: LibraryIn, conn: sqlite3.Connection = Depends(get_conn)) -> dict:
    try:
        firstrun.set_library(conn, body.path)
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    return firstrun.library(conn, get_settings())


@router.post("/api/setup/library/catalog", status_code=202)
def setup_library_catalog(conn: sqlite3.Connection = Depends(get_conn)) -> dict:
    return firstrun.catalog_library(conn)


@router.post("/api/setup/ldb", status_code=202)
def setup_ldb(conn: sqlite3.Connection = Depends(get_conn)) -> dict:
    return jobs.enqueue(conn, "ldb")


@router.post("/api/setup/done")
def setup_done(conn: sqlite3.Connection = Depends(get_conn)) -> dict:
    firstrun.finish(conn)
    return {"done": True}
