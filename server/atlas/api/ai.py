"""Escolha do provedor e do modelo de IA (as chaves ficam só em server/.env)."""

from __future__ import annotations

import sqlite3

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from ..ai import providers
from ..config import get_settings
from .deps import get_conn

router = APIRouter()


class AIConfigUpdate(BaseModel):
    provider: str
    model: str | None = None


@router.get("/api/ai/config")
def ai_config(conn: sqlite3.Connection = Depends(get_conn)) -> dict:
    return providers.describe(conn, get_settings())


@router.put("/api/ai/config")
def ai_config_update(body: AIConfigUpdate, conn: sqlite3.Connection = Depends(get_conn)) -> dict:
    try:
        providers.update(conn, body.provider, body.model)
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    return providers.describe(conn, get_settings())
