"""Sessões guardadas no servidor: investigações (exploração) e leituras (percursos).

A sessão nasce no servidor e guarda cada passo (learn/sessions.py); o balanço é uma tarefa.
"""

from __future__ import annotations

import sqlite3

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from .. import tasks
from ..ai import providers
from ..ai.errors import ProviderError
from ..ai.prompts import TutorRequest
from ..config import get_settings
from ..learn import closing, lesson_audio, lessons, sessions, sources
from .deps import get_conn
from ..i18n import tr

router = APIRouter()


class SessionStart(BaseModel):
    restart: bool = False  # encerra a sessão em andamento e começa outra
    minutes: int | None = Field(None, ge=1, le=120)  # duração escolhida na configuração da sessão


class AnswerIn(BaseModel):
    step: int  # índice da etapa na atividade
    answer: str = Field(max_length=4000)


class LookupIn(BaseModel):
    word: str = Field(max_length=200)
    text: int = 0  # índice do texto da lição
    line: int = 0  # índice da linha no texto


class DictationIn(BaseModel):
    text: int = Field(0, ge=0)  # índice do texto da lição
    line: int = Field(0, ge=0)  # índice da linha no texto
    answer: str = Field(max_length=1000)


class CorrectionIn(BaseModel):
    group: str
    index: int
    correction: str = ""


def _session(conn: sqlite3.Connection, session_id: str) -> dict:
    if not (s := sessions.get_session(conn, session_id)):
        raise HTTPException(404, tr("Sessão não encontrada"))
    return s


@router.post("/api/topics/{topic_id}/sessions", status_code=201)
def topics_session_start(
    topic_id: int, body: SessionStart | None = None, conn: sqlite3.Connection = Depends(get_conn)
) -> dict:
    """Começa a investigação do tema (ou a leitura da lição), ou devolve a que está em
    andamento (`restart` encerra a atual, com balanço, e começa outra)."""
    body = body or SessionStart()
    if body.restart and (current := sessions.active_id(conn, topic_id)):
        tasks.close_session(conn, current)
    try:
        s = sessions.start(conn, topic_id, minutes=body.minutes)
    except LookupError as e:
        raise HTTPException(404, str(e)) from e
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    if s["mode"] == "reading":
        tasks.prepare_next_lesson(conn, topic_id)  # a lição seguinte fica pronta enquanto esta é lida
    else:
        tasks.prepare_next_step(conn, topic_id)  # num percurso de tema, o passo seguinte também
    return s


@router.get("/api/sessions")
def sessions_list(lang: str | None = None, conn: sqlite3.Connection = Depends(get_conn)) -> list[dict]:
    """Sessões em andamento (investigações e leituras)."""
    return sessions.list_active(conn, lang=lang)


@router.get("/api/sessions/{session_id}")
def sessions_get(session_id: str, conn: sqlite3.Connection = Depends(get_conn)) -> dict:
    return _session(conn, session_id)


@router.post("/api/sessions/{session_id}/hints")
def sessions_hint(session_id: str, conn: sqlite3.Connection = Depends(get_conn)) -> dict:
    try:
        sessions.open_hint(conn, session_id)
    except LookupError as e:
        raise HTTPException(404, str(e)) from e
    except sessions.NotActive as e:
        raise HTTPException(409, str(e)) from e
    return _session(conn, session_id)


@router.post("/api/sessions/{session_id}/answers")
async def sessions_answer(session_id: str, body: AnswerIn, conn: sqlite3.Connection = Depends(get_conn)) -> dict:
    """Guarda a resposta (antes de chamar o tutor) e o retorno do tutor. Na investigação, o tutor
    lê as páginas de onde vêm os exemplos e as correções a balanços anteriores; na leitura, o
    texto da lição, a pergunta e o vocabulário."""
    try:
        req = sessions.record_answer(conn, session_id, body.step, body.answer)
    except LookupError as e:
        raise HTTPException(404, str(e)) from e
    except sessions.NotActive as e:
        raise HTTPException(409, str(e)) from e
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    s = get_settings()
    if isinstance(req, TutorRequest):
        ps = sources.passages(conn, req.topic_id, forms=[d.text for d in req.data], question=req.user_answer)
        try:
            notes = closing.corrections(conn, req.topic_id)
            r = await providers.tutor_intervention(conn, s, req, ps, notes)
            sessions.set_tutor(conn, session_id, body.step, text=r["text"], sources=sources.public(ps))
        except ProviderError as e:
            sessions.set_tutor(conn, session_id, body.step, failed=tr("Tutor indisponível: {error}", error=e))
    elif req is not None:  # leitura de uma lição
        try:
            r = await providers.tutor_reply(conn, s, system=req.system, user=req.user, mock=req.mock)
            sessions.set_tutor(conn, session_id, body.step, text=r["text"], sources=req.sources)
        except ProviderError as e:
            sessions.set_tutor(conn, session_id, body.step, failed=tr("Tutor indisponível: {error}", error=e))
    return _session(conn, session_id)


@router.post("/api/sessions/{session_id}/lookups")
async def sessions_lookup(session_id: str, body: LookupIn, conn: sqlite3.Connection = Depends(get_conn)) -> dict:
    """Glosa de uma palavra do texto da lição: do vocabulário do livro quando ele a traz, senão
    do tutor (guardada para as próximas consultas). A consulta entra no balanço."""
    try:
        ctx = sessions.lookup_context(conn, session_id, body.text, body.line, body.word)
    except LookupError as e:
        raise HTTPException(404, str(e)) from e
    except sessions.NotActive as e:
        raise HTTPException(409, str(e)) from e
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    gloss = ctx["found"]
    if gloss is None:
        call, label = providers.async_json(conn, get_settings())
        if call is None:
            gloss = lessons.no_gloss(ctx["word"])
        else:
            try:
                data = await call(*lessons.gloss_prompt(ctx))
            except ProviderError as e:
                raise HTTPException(502, tr("Tutor indisponível: {error}", error=e)) from e
            gloss = lessons.save_gloss(conn, ctx, data, label)
    sessions.add_lookup(conn, session_id, gloss)
    return gloss


@router.post("/api/sessions/{session_id}/dictation")
def sessions_dictation(session_id: str, body: DictationIn, conn: sqlite3.Connection = Depends(get_conn)) -> dict:
    """Ditado: a linha que o estudante escreveu depois de ouvir o trecho, conferida palavra por
    palavra (a última tentativa de cada linha fica na sessão e entra no balanço)."""
    try:
        return lesson_audio.dictate(conn, session_id, body.text, body.line, body.answer)
    except LookupError as e:
        raise HTTPException(404, str(e)) from e
    except sessions.NotActive as e:
        raise HTTPException(409, str(e)) from e
    except ValueError as e:
        raise HTTPException(400, str(e)) from e


@router.post("/api/sessions/{session_id}/close")
def sessions_close(session_id: str, conn: sqlite3.Connection = Depends(get_conn)) -> dict:
    """Encerra a sessão: o balanço vai para a fila (sem respostas, a sessão é descartada)."""
    try:
        state = tasks.close_session(conn, session_id)
    except LookupError as e:
        raise HTTPException(404, str(e)) from e
    if state == "discarded":
        return {"id": session_id, "status": "discarded"}
    return _session(conn, session_id)


@router.patch("/api/sessions/{session_id}")
def sessions_correct(session_id: str, body: CorrectionIn, conn: sqlite3.Connection = Depends(get_conn)) -> dict:
    """Correção do estudante a um item do balanço (texto vazio apaga a correção)."""
    try:
        s = closing.correct(conn, session_id, body.group, body.index, body.correction)
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    if not s:
        raise HTTPException(404, tr("Sessão não encontrada"))
    return s
