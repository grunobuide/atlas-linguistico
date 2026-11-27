"""Fala do estudante: leitura em voz alta das linhas de uma lição e respostas ditas nos exercícios.

A gravação chega crua no corpo da requisição (o que o MediaRecorder do navegador gravou, WebM ou
Ogg com Opus), é transcrita pelo reconhecedor de fala local e descartada (learn/speaking.py).
"""

from __future__ import annotations

import sqlite3
import threading

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from starlette.concurrency import run_in_threadpool

from ..content import speech
from ..learn import sessions, speaking
from .deps import get_conn
from ..i18n import tr

router = APIRouter()


async def _audio(request: Request) -> bytes:
    if int(request.headers.get("content-length") or 0) > speaking.MAX_BYTES:
        raise HTTPException(413, tr("A gravação é longa demais."))
    data = await request.body()
    if len(data) > speaking.MAX_BYTES:
        raise HTTPException(413, tr("A gravação é longa demais."))
    if not data:
        raise HTTPException(400, tr("A gravação veio vazia."))
    return data


@router.get("/api/speech")
def speech_status() -> dict:
    ok, reason = speech.available()
    return {"available": ok, "reason": reason, "model": speech.model_name(), "loaded": speech.loaded(),
            "max_seconds": speaking.MAX_SECONDS}  # fmt: skip


_warming = threading.Lock()


def _warm() -> None:
    if not _warming.acquire(blocking=False):
        return
    try:
        speech.load_model()
        speech.keep_warm()
    except Exception:  # noqa: BLE001 — o erro aparece na primeira gravação
        pass
    finally:
        _warming.release()


@router.post("/api/speech/warm", status_code=202)
def speech_warm() -> dict:
    """Carrega o reconhecedor em segundo plano enquanto o estudante grava a primeira fala."""
    ok, reason = speech.available()
    if not ok:
        raise HTTPException(400, tr("Fala indisponível: {reason}.", reason=reason))
    if not speech.loaded():
        threading.Thread(target=_warm, daemon=True).start()
    return {"loaded": speech.loaded()}


@router.post("/api/sessions/{session_id}/read-aloud")
async def sessions_read_aloud(
    session_id: str,
    request: Request,
    text: int = Query(0, ge=0),
    line: int = Query(0, ge=0),
    conn: sqlite3.Connection = Depends(get_conn),
) -> dict:
    data = await _audio(request)
    try:
        return await run_in_threadpool(speaking.read_aloud, conn, session_id, text, line, data)
    except LookupError as e:
        raise HTTPException(404, str(e)) from e
    except sessions.NotActive as e:
        raise HTTPException(409, str(e)) from e
    except ValueError as e:  # inclui SpeechError
        raise HTTPException(400, str(e)) from e


@router.post("/api/topics/{topic_id}/attempts/spoken")
async def topics_attempt_spoken(
    topic_id: int,
    request: Request,
    exercise: str,
    unit_id: int,
    key: str | None = None,
    try_n: int = Query(1, ge=1, le=5),
    session: str | None = Query(None, max_length=64),
    mode: str = "practice",
    conn: sqlite3.Connection = Depends(get_conn),
) -> dict:
    data = await _audio(request)
    try:
        result = await run_in_threadpool(
            lambda: speaking.spoken_answer(
                conn, topic_id, unit_id=unit_id, exercise=exercise, key=key, data=data, try_n=try_n,
                session=session, mode=mode,
            )  # fmt: skip
        )
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    if result is None:
        raise HTTPException(404, tr("Exemplo não encontrado"))
    return result
