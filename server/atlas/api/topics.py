"""Temas e lições: construção, exemplos, escuta, perguntas aos livros, prática, revisão, memória e o
mapa de conhecimento."""

from __future__ import annotations

import sqlite3
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import BaseModel, Field

from .. import jobs, tasks
from ..ai import providers
from ..ai.errors import ProviderError
from ..ai.prompts import passages_block
from ..config import get_settings
from ..content import audio, speech
from ..learn import exercises, knowledge_map, listening, memory, profile, sessions, sources
from ..learn import prompts as lprompts
from ..learn import support
from ..learn import topics as learn
from .deps import check_json_model, get_conn, latest
from ..i18n import tr

router = APIRouter()

BUILD_KINDS = ("topic", "lesson")  # tarefas que montam o conteúdo de um tema (ou de uma lição)


class TopicCreate(BaseModel):
    lang: str
    request: str


class TopicBuild(BaseModel):
    max_pages: int = 8


class UnitUpdate(BaseModel):
    hidden: bool


class AttemptIn(BaseModel):
    exercise: str
    unit_id: int | None = None
    key: str | None = None
    answer: str = ""
    try_n: int = 1
    give_up: bool = False  # desistiu depois da pista: conta como erro
    session: str | None = None  # id da prática/revisão/descoberta (gerado no navegador)
    mode: str = "practice"  # practice | review


class AskIn(BaseModel):
    question: str


class ListenRequest(BaseModel):
    force: bool = False


def _start_topic_build(conn: sqlite3.Connection, topic_id: int, max_pages: int) -> dict:
    check_json_model(conn)
    return jobs.enqueue(conn, "topic", {"topic_id": topic_id, "max_pages": max_pages}, topic_id=topic_id)


@router.get("/api/topics")
def topics_list(lang: str | None = None, conn: sqlite3.Connection = Depends(get_conn)) -> list[dict]:
    """Temas de exploração (as lições dos percursos ficam em /api/paths)."""
    return learn.list_topics(conn, lang)


@router.post("/api/topics", status_code=202)
def topics_create(body: TopicCreate, conn: sqlite3.Connection = Depends(get_conn)) -> dict:
    check_json_model(conn)
    try:
        topic_id = learn.create_topic(conn, body.lang, body.request)
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    job = _start_topic_build(conn, topic_id, max_pages=10)
    return {"topic": learn.get_topic(conn, topic_id), "job": job}


@router.get("/api/topics/job")
def topics_job(topic_id: int | None = None, conn: sqlite3.Connection = Depends(get_conn)) -> dict:
    """A construção em andamento (a de um tema ou lição, com `topic_id`), senão a última."""
    if topic_id is not None:
        row = conn.execute("SELECT kind FROM topics WHERE id = ?", (topic_id,)).fetchone()
        return latest(conn, "lesson" if row and row["kind"] == "lesson" else "topic", topic_id=topic_id)
    return latest(conn, "topic")


@router.get("/api/topics/{topic_id}")
def topics_get(topic_id: int, conn: sqlite3.Connection = Depends(get_conn)) -> dict:
    t = learn.get_topic(conn, topic_id)
    if not t:
        raise HTTPException(404, tr("Tema não encontrado"))
    t["memory"] = memory.topic_memory(conn, topic_id)
    t["session"] = sessions.active_brief(conn, topic_id)  # investigação (ou leitura) em andamento
    t["check"] = latest(conn, "check", topic_id=topic_id)  # conferência dos exemplos (tema já montado)
    audio.attach(conn, get_settings().library_root, t["units"])
    listening.attach(conn, t["units"], key="id")
    return t


@router.get("/api/topics/{topic_id}/listening")
def topics_listening(topic_id: int, conn: sqlite3.Connection = Depends(get_conn)) -> dict:
    """Quantas faixas do tema já foram transcritas e quantos exemplos têm trecho; e a tarefa."""
    if not learn.get_topic(conn, topic_id):
        raise HTTPException(404, tr("Tema não encontrado"))
    st = listening.status(conn, get_settings().library_root, topic_id)
    st["job"] = jobs.latest(conn, "listen", topic_id=topic_id)
    return st


@router.post("/api/topics/{topic_id}/listening", status_code=202)
def topics_listening_start(
    topic_id: int, body: ListenRequest | None = None, conn: sqlite3.Connection = Depends(get_conn)
) -> dict:
    if not learn.get_topic(conn, topic_id):
        raise HTTPException(404, tr("Tema não encontrado"))
    ok, reason = speech.available()
    if not ok:
        raise HTTPException(503, tr("Reconhecimento de fala indisponível: {reason}", reason=reason))
    force = (body or ListenRequest()).force
    return jobs.enqueue(conn, "listen", {"topic_id": topic_id, "force": force}, topic_id=topic_id)


@router.post("/api/topics/{topic_id}/ask")
async def topics_ask(topic_id: int, body: AskIn, conn: sqlite3.Connection = Depends(get_conn)) -> dict:
    """Pergunta livre sobre o tema, respondida a partir das páginas dos livros."""
    t = learn.get_topic(conn, topic_id)
    if not t:
        raise HTTPException(404, tr("Tema não encontrado"))
    question = " ".join(body.question.split())[:1000]
    if len(question) < 3:
        raise HTTPException(400, tr("Escreva a pergunta"))
    ps = sources.passages(conn, topic_id, forms=question.split(), question=question, semantic=True)
    s = get_settings()
    cfg = providers.describe(conn, s)
    if cfg["provider"] == "mock":
        text = tr("Modo mock: com um modelo configurado, o tutor responderia a partir das páginas abaixo.")
    else:
        units = [u for u in t["units"] if not u["hidden"]][:20]
        try:
            text = await providers.complete(
                cfg["provider"], cfg["model"], s,
                system=lprompts.ASK_SYSTEM,
                user=lprompts.ask_user(learn.prompt_name(t["lang"]), t["title"], units,
                                       passages_block(ps), question),
                support=support.support_lang(conn),
            )  # fmt: skip
        except ProviderError as e:
            raise HTTPException(502, str(e)) from e
    return {"text": text.strip(), "sources": sources.public(ps), "provider": cfg["provider"], "model": cfg["model"]}


@router.delete("/api/topics/{topic_id}", status_code=204)
def topics_delete(topic_id: int, conn: sqlite3.Connection = Depends(get_conn)) -> Response:
    for kind in BUILD_KINDS:
        building = jobs.latest(conn, kind, topic_id=topic_id)
        if building and building["status"] == "running":
            raise HTTPException(409, tr("O tema ainda está sendo construído"))
    for kind in (*BUILD_KINDS, "listen", "check"):  # o que estava na fila para o tema sai da fila
        if (j := jobs.latest(conn, kind, topic_id=topic_id)) and j["status"] == "queued":
            jobs.cancel(conn, j["id"])
    if not learn.delete_topic(conn, topic_id):
        raise HTTPException(404, tr("Tema não encontrado"))
    return Response(status_code=204)


@router.post("/api/topics/{topic_id}/build", status_code=202)
def topics_build(
    topic_id: int, body: TopicBuild | None = None, conn: sqlite3.Connection = Depends(get_conn)
) -> dict:
    t = learn.get_topic(conn, topic_id)
    if not t:
        raise HTTPException(404, tr("Tema não encontrado"))
    if t["kind"] == "lesson":
        raise HTTPException(400, tr("Uma lição é preparada pelo percurso"))
    return _start_topic_build(conn, topic_id, max_pages=(body or TopicBuild()).max_pages)


@router.post("/api/topics/{topic_id}/check", status_code=202)
def topics_check(topic_id: int, conn: sqlite3.Connection = Depends(get_conn)) -> dict:
    """Confere se os exemplos de um tema já montado são do tema (learn/relevance.py)."""
    t = learn.get_topic(conn, topic_id)
    if not t:
        raise HTTPException(404, tr("Tema não encontrado"))
    if t["kind"] == "lesson":
        raise HTTPException(400, tr("O vocabulário de uma lição não passa por esta conferência"))
    building = jobs.latest(conn, "topic", topic_id=topic_id)
    if building and building["running"]:
        raise HTTPException(409, tr("O tema está sendo montado; a montagem já confere os exemplos"))
    if t["scope"] is None:
        check_json_model(conn)  # o alcance do tema vem do modelo
    return tasks.check_topic(conn, topic_id)


@router.patch("/api/topics/{topic_id}/units/{unit_id}")
def topics_unit_update(
    topic_id: int, unit_id: int, body: UnitUpdate, conn: sqlite3.Connection = Depends(get_conn)
) -> dict:
    if not learn.set_unit_hidden(conn, topic_id, unit_id, body.hidden):
        raise HTTPException(404, tr("Exemplo não encontrado"))
    return {"id": unit_id, "hidden": body.hidden}


# ---------------------------------------------------------------- prática, revisão e memória

@router.get("/api/topics/{topic_id}/practice")
def topics_practice(
    topic_id: int,
    n: int = Query(8, ge=1, le=30),
    seed: int | None = None,
    conn: sqlite3.Connection = Depends(get_conn),
) -> dict:
    t = learn.get_topic(conn, topic_id)
    if not t:
        raise HTTPException(404, tr("Tema não encontrado"))
    items = exercises.build_practice(conn, topic_id, n=n, seed=seed)
    audio.attach(conn, get_settings().library_root, items)
    listening.attach(conn, items)
    return {"topic": {k: t[k] for k in ("id", "title", "language", "kind")}, "exercises": items}


@router.post("/api/topics/{topic_id}/attempts")
def topics_attempt(
    topic_id: int, body: AttemptIn, conn: sqlite3.Connection = Depends(get_conn)
) -> dict:
    if body.exercise == "discovery":
        if not learn.get_topic(conn, topic_id):
            raise HTTPException(404, tr("Tema não encontrado"))
        exercises.record_open_answer(conn, topic_id, body.answer, session=body.session)
        return {"recorded": True}
    if body.unit_id is None:
        raise HTTPException(400, tr("Informe unit_id"))
    try:
        result = exercises.check_answer(
            conn, topic_id, unit_id=body.unit_id, exercise=body.exercise, key=body.key,
            answer=body.answer, try_n=body.try_n, give_up=body.give_up, session=body.session,
            mode=body.mode,
        )  # fmt: skip
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    if result is None:
        raise HTTPException(404, tr("Exemplo não encontrado"))
    return result


@router.get("/api/review")
def review_items(
    lang: str | None = None,
    kind: Literal["phenomenon", "lesson"] | None = None,
    n: int = Query(12, ge=1, le=40),
    seed: int | None = None,
    conn: sqlite3.Connection = Depends(get_conn),
) -> dict:
    """Exemplos com revisão vencida (de todos os temas, ou da língua; `kind`: só os dos temas de
    exploração ou só os das lições), um exercício por exemplo."""
    ov = memory.overview(conn, lang=lang)
    items = exercises.build_review(conn, lang=lang, kind=kind, n=n, seed=seed)
    audio.attach(conn, get_settings().library_root, items)
    listening.attach(conn, items)
    return {"items": items, "due": ov["due"], "next_due": ov["next_due"]}


@router.get("/api/memory")
def memory_overview(lang: str | None = None, conn: sqlite3.Connection = Depends(get_conn)) -> dict:
    return memory.overview(conn, lang=lang)


@router.get("/api/map")
def knowledge_map_get(conn: sqlite3.Connection = Depends(get_conn)) -> dict:
    """O mapa de conhecimento: temas, lições, pontos e competências, com as ligações conhecidas."""
    return knowledge_map.build(conn)


class GoalsIn(BaseModel):
    goals: str = Field(default="", max_length=4000)


@router.get("/api/languages")
def languages_list(conn: sqlite3.Connection = Depends(get_conn)) -> list[dict]:
    return profile.languages(conn)


@router.get("/api/languages/{lang}")
def languages_get(lang: str, conn: sqlite3.Connection = Depends(get_conn)) -> dict:
    return profile.profile(conn, lang)


@router.put("/api/languages/{lang}")
def languages_goals(lang: str, body: GoalsIn, conn: sqlite3.Connection = Depends(get_conn)) -> dict:
    return {"goals": profile.set_goals(conn, lang, body.goals)}
