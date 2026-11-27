"""Percursos (aprendizagem progressiva): seguir as lições de um livro de curso, ou uma sequência
de temas montada a partir de um tema explorado.

- curso: cada lição vira um tema do tipo "lesson" (learn/paths.py), preparado por uma tarefa da
  fila (learn/lessons.py): os textos de leitura, o vocabulário e as perguntas saem das páginas.
- tema: o plano (tarefa "path", learn/topic_paths.py) propõe os passos e confere cada um nos
  livros; cada passo vira um tema comum, montado na fila quando o estudante chega nele.
"""

from __future__ import annotations

import sqlite3

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel

from .. import jobs, tasks
from ..config import get_settings
from ..content import speech
from ..learn import lesson_audio, lesson_points, lessons, paths, topic_paths
from .deps import check_json_model, get_conn
from ..i18n import tr

router = APIRouter()


class PathCreate(BaseModel):
    material_id: int | None = None  # percurso de um livro de curso
    topic_id: int | None = None  # percurso a partir de um tema explorado


class LessonPrepare(BaseModel):
    rebuild: bool = False  # prepara de novo uma lição já pronta


@router.get("/api/paths")
def paths_list(lang: str | None = None, conn: sqlite3.Connection = Depends(get_conn)) -> list[dict]:
    return paths.list_paths(conn, lang=lang)


@router.get("/api/paths/candidates")
def paths_candidates(lang: str, conn: sqlite3.Connection = Depends(get_conn)) -> list[dict]:
    """Livros da língua que dá para seguir lição por lição."""
    return paths.candidates(conn, lang)


@router.post("/api/paths", status_code=201)
def paths_create(body: PathCreate, conn: sqlite3.Connection = Depends(get_conn)) -> dict:
    """Começa o percurso do livro, ou o de um tema (o plano entra na fila); o mesmo livro ou tema
    devolve o percurso que já existe."""
    if (body.material_id is None) == (body.topic_id is None):
        raise HTTPException(400, tr("Informe o livro (material_id) ou o tema (topic_id) do percurso"))
    try:
        if body.material_id is not None:
            path_id = paths.create_path(conn, body.material_id)
        else:
            known = conn.execute("SELECT id FROM paths WHERE topic_id = ?", (body.topic_id,)).fetchone()
            if not known:
                check_json_model(conn)
            path_id = topic_paths.create(conn, body.topic_id)
            if conn.execute("SELECT status FROM paths WHERE id = ?", (path_id,)).fetchone()["status"] == "planning":
                tasks.plan_path(conn, path_id)
    except LookupError as e:
        raise HTTPException(404, str(e)) from e
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    return paths.get_path(conn, path_id)


@router.get("/api/paths/{path_id}")
def paths_get(path_id: int, conn: sqlite3.Connection = Depends(get_conn)) -> dict:
    if not (p := paths.get_path(conn, path_id)):
        raise HTTPException(404, tr("Percurso não encontrado"))
    return p


@router.delete("/api/paths/{path_id}", status_code=204)
def paths_delete(path_id: int, conn: sqlite3.Connection = Depends(get_conn)) -> Response:
    row = conn.execute("SELECT kind, topic_id FROM paths WHERE id = ?", (path_id,)).fetchone()
    if row and row["kind"] == "topic" and row["topic_id"]:
        if (j := jobs.latest(conn, "path", topic_id=row["topic_id"])) and j["running"]:
            if j["status"] == "running":
                raise HTTPException(409, tr("O plano do percurso ainda está sendo feito"))
            jobs.cancel(conn, j["id"])
    topic_ids = paths.lesson_topic_ids(conn, path_id)
    for tid in topic_ids:
        if (j := jobs.latest(conn, "lesson", topic_id=tid)) and j["status"] == "running":
            raise HTTPException(409, tr("Uma lição do percurso ainda está sendo preparada"))
    for tid in topic_ids:
        for kind in ("lesson", "listen", "lesson_audio", "lesson_points"):
            if (j := jobs.latest(conn, kind, topic_id=tid)) and j["status"] == "queued":
                jobs.cancel(conn, j["id"])
    if not paths.delete_path(conn, path_id):
        raise HTTPException(404, tr("Percurso não encontrado"))
    return Response(status_code=204)


@router.post("/api/paths/{path_id}/plan", status_code=202)
def paths_replan(path_id: int, conn: sqlite3.Connection = Depends(get_conn)) -> dict:
    """Refaz o plano de um percurso de tema (os passos já investigados são reaproveitados: eles
    voltam a apontar para os mesmos temas)."""
    check_json_model(conn)
    row = conn.execute("SELECT topic_id FROM paths WHERE id = ?", (path_id,)).fetchone()
    if row and row["topic_id"] and (j := jobs.latest(conn, "path", topic_id=row["topic_id"])) and j["running"]:
        return paths.get_path(conn, path_id)
    try:
        topic_paths.replan(conn, path_id)
    except LookupError as e:
        raise HTTPException(404, str(e)) from e
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    tasks.plan_path(conn, path_id)
    return paths.get_path(conn, path_id)


@router.post("/api/paths/{path_id}/steps/{n}", status_code=202)
def paths_step_prepare(path_id: int, n: int, conn: sqlite3.Connection = Depends(get_conn)) -> dict:
    """O tema do passo: criado e montado na fila se ainda não existe (ou se a montagem falhou)."""
    try:
        step = topic_paths.prepare_step(conn, path_id, n, before_build=lambda: check_json_model(conn))
    except LookupError as e:
        raise HTTPException(404, str(e)) from e
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    return {"topic_id": step["topic_id"], "job": tasks.build_step(conn, step)}


@router.post("/api/paths/{path_id}/lessons/{lesson}", status_code=202)
def paths_lesson_prepare(
    path_id: int, lesson: int, body: LessonPrepare | None = None, conn: sqlite3.Connection = Depends(get_conn)
) -> dict:
    """Prepara a lição (textos, vocabulário, perguntas) numa tarefa da fila; uma lição pronta só
    é preparada de novo com `rebuild`."""
    check_json_model(conn)
    try:
        topic_id = paths.lesson_topic(conn, path_id, lesson, create=True)
    except LookupError as e:
        raise HTTPException(404, str(e)) from e
    status = conn.execute("SELECT status FROM topics WHERE id = ?", (topic_id,)).fetchone()["status"]
    if status == "ready" and not (body or LessonPrepare()).rebuild:
        return {"topic_id": topic_id, "job": None}
    return {"topic_id": topic_id, "job": jobs.enqueue(conn, "lesson", {"topic_id": topic_id}, topic_id=topic_id)}


@router.post("/api/topics/{topic_id}/lesson-audio", status_code=202)
def lesson_audio_prepare(topic_id: int, conn: sqlite3.Connection = Depends(get_conn)) -> dict:
    """Acha na gravação do curso o trecho de cada linha dos textos da lição (tarefa da fila: as
    faixas que faltam são transcritas pelo reconhecedor de fala local)."""
    try:
        st = lesson_audio.status(conn, get_settings().library_root, topic_id)
    except LookupError as e:
        raise HTTPException(404, str(e)) from e
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    if not st["available"]:
        raise HTTPException(503, tr("Reconhecimento de fala indisponível: {reason}", reason=st["reason"]))
    if not lesson_audio.lessons.reading(conn, topic_id):
        raise HTTPException(400, tr("A lição ainda não foi preparada"))
    if (j := jobs.latest(conn, "lesson", topic_id=topic_id)) and j["running"]:
        raise HTTPException(409, tr("A lição está sendo preparada; o áudio vem depois"))
    return tasks.prepare_lesson_audio(conn, topic_id)


@router.post("/api/topics/{topic_id}/points", status_code=202)
def lesson_points_find(topic_id: int, conn: sqlite3.Connection = Depends(get_conn)) -> dict:
    """Acha os pontos da lição (gramática, usos, pronúncia) numa tarefa da fila: o modelo propõe as
    seções, o código confere o título e os exemplos nas páginas. A preparação da lição já faz isso;
    aqui é para as lições preparadas antes, ou para procurar de novo."""
    t = conn.execute("SELECT kind FROM topics WHERE id = ?", (topic_id,)).fetchone()
    if not t:
        raise HTTPException(404, tr("Lição não encontrada"))
    if t["kind"] != "lesson":
        raise HTTPException(400, tr("Só as lições de percurso têm pontos"))
    if not lessons.reading(conn, topic_id):
        raise HTTPException(400, tr("A lição ainda não foi preparada"))
    check_json_model(conn)
    if (j := jobs.latest(conn, "lesson", topic_id=topic_id)) and j["running"]:
        raise HTTPException(409, tr("A lição está sendo preparada; os pontos vêm com ela"))
    return jobs.enqueue(conn, "lesson_points", {"topic_id": topic_id}, topic_id=topic_id)


@router.post("/api/topics/{topic_id}/points/{n}", status_code=202)
def lesson_point_investigate(topic_id: int, n: int, conn: sqlite3.Connection = Depends(get_conn)) -> dict:
    """O tema de exploração de um ponto de gramática: criado e montado na fila se ainda não existe
    (ou se a montagem falhou), com o título do livro como termo de busca."""
    try:
        point = lesson_points.investigate(conn, topic_id, n, before_build=lambda: check_json_model(conn))
    except LookupError as e:
        raise HTTPException(404, str(e)) from e
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    return {"topic_id": point["topic_id"], "job": tasks.point_topic(conn, point)}
