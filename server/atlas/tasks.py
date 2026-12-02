"""As tarefas em segundo plano do Isogloss, registradas na fila de atlas/jobs.py.

| Tarefa  | Fila    | O que faz                                                        |
| ------- | ------- | ---------------------------------------------------------------- |
| scan    | library | varre a biblioteca (catalog/scan.py)                             |
| extract | library | extrai o texto dos livros (content/extract.py)                   |
| topic   | model   | monta um tema: plano, páginas, exemplos, investigação            |
| lesson  | model   | prepara uma lição de percurso: textos, vocabulário, perguntas    |
| listen  | model   | transcreve as faixas e acha os exemplos nas gravações            |
| closing | model   | faz o balanço de uma sessão encerrada (refeito se cair)          |
| path    | model   | planeja um percurso a partir de um tema (passos conferidos)      |
| check   | model   | confere se os exemplos de um tema já montado são do tema         |
| lesson_audio | model | acha na gravação do curso o trecho de cada linha de uma lição |
| lesson_points | model | acha os pontos (gramática, usos, pronúncia) de uma lição pronta |
| vectors | model   | indexa as páginas de uma língua para a busca semântica           |
| support | model   | traduz para a língua de apoio o que o tutor escreveu em outra    |
| ldb     | library | baixa as fontes abertas e monta o Language-DB-V1 (firstrun.py)   |

As tarefas da fila "model" rodam na língua de apoio (o que escrevem é do tutor).
"""

from __future__ import annotations

import asyncio
import json
import sqlite3

from . import firstrun, jobs
from .i18n import N_
from .ai import providers
from .catalog.scan import scan_library
from .config import get_settings
from .content import vectors
from .content.extract import extract_materials
from .ai.errors import ProviderError
from .learn import closing, lesson_audio, lesson_points, lessons, listening, paths, relevance, sessions, topic_paths
from .learn import support
from .learn import topics as learn


@jobs.task("scan", lane="library", label=N_("uma varredura"))
def _scan(conn: sqlite3.Connection, p: dict, progress: jobs.Progress) -> dict:
    return scan_library(conn, get_settings().library_root, analyze=p.get("analyze", True), progress=progress)


@jobs.task("ldb", lane="library", label=N_("a montagem do Language-DB-V1"), resumable=True)
def _ldb(conn: sqlite3.Connection, p: dict, progress: jobs.Progress) -> dict:
    return firstrun.build_ldb(conn, progress)


@jobs.task("extract", lane="library", label=N_("uma extração"), by_params=True)
def _extract(conn: sqlite3.Connection, p: dict, progress: jobs.Progress) -> dict:
    return extract_materials(
        conn, get_settings().library_root, material_ids=p.get("material_ids"), langs=p.get("langs"),
        force=p.get("force", False), progress=progress,
    )  # fmt: skip


@jobs.task(
    "topic", lane="model", label=N_("a construção de um tema"),
    on_abort=lambda conn, row, error: learn.abort_build(conn, row["topic_id"], error),
)  # fmt: skip
def _topic(conn: sqlite3.Connection, p: dict, progress: jobs.Progress) -> dict:
    row = conn.execute("SELECT lang FROM topics WHERE id = ?", (p["topic_id"],)).fetchone()
    if row:
        ensure_vectors(conn, row["lang"])  # este tema usa o índice que houver; os próximos, o completo
    return learn.run_build(
        conn, p["topic_id"], get_settings(), progress=progress, max_pages=p.get("max_pages", 10),
        extra_queries=p.get("queries") or (),
    )  # fmt: skip


@jobs.task("vectors", lane="model", label=N_("o índice de busca semântica de uma língua"), by_params=True)
def _vectors(conn: sqlite3.Connection, p: dict, progress: jobs.Progress) -> dict:
    vconn = vectors.connect_vectors(vectors.vectors_path(conn))
    try:
        result = vectors.index(conn, vconn, p["lang"], model=vectors.embed_model(), progress=progress)
    finally:
        vconn.close()
    return {"lang": p["lang"], **result}


def ensure_vectors(conn: sqlite3.Connection, lang: str) -> dict | None:
    """Põe na fila o índice semântico da língua, quando faltam páginas nele e o modelo está no Ollama."""
    model = vectors.embed_model()
    if not model or not vectors.missing(conn, lang, model) or not vectors.installed(model):
        return None
    return jobs.enqueue(conn, "vectors", {"lang": lang})


@jobs.task(
    "lesson", lane="model", label=N_("a preparação de uma lição"),
    on_abort=lambda conn, row, error: learn.abort_build(conn, row["topic_id"], error),
)  # fmt: skip
def _lesson(conn: sqlite3.Connection, p: dict, progress: jobs.Progress) -> dict:
    result = lessons.run_build(conn, p["topic_id"], get_settings(), progress=progress)
    if lesson_audio.follows(conn, p["topic_id"]):
        prepare_lesson_audio(conn, p["topic_id"])
    return result


@jobs.task("lesson_audio", lane="model", label=N_("a preparação do áudio de uma lição"))
def _lesson_audio(conn: sqlite3.Connection, p: dict, progress: jobs.Progress) -> dict:
    return lesson_audio.prepare(conn, get_settings().library_root, p["topic_id"], progress=progress)


def prepare_lesson_audio(conn: sqlite3.Connection, topic_id: int) -> dict:
    return jobs.enqueue(conn, "lesson_audio", {"topic_id": topic_id}, topic_id=topic_id)


@jobs.task("lesson_points", lane="model", label=N_("a busca dos pontos de uma lição"))
def _lesson_points(conn: sqlite3.Connection, p: dict, progress: jobs.Progress) -> dict:
    return lesson_points.run_extract(conn, p["topic_id"], get_settings(), progress=progress)


def point_topic(conn: sqlite3.Connection, point: dict) -> dict | None:
    """Monta o tema de exploração de um ponto da lição (com o título do livro), se preciso."""
    if not point["build"]:
        job = jobs.latest(conn, "topic", topic_id=point["topic_id"])
        return job if job and job["running"] else None
    params = {"topic_id": point["topic_id"], "max_pages": 10, "queries": point["queries"]}
    return jobs.enqueue(conn, "topic", params, topic_id=point["topic_id"])


@jobs.task("listen", lane="model", label=N_("uma preparação de escuta"))
def _listen(conn: sqlite3.Connection, p: dict, progress: jobs.Progress) -> dict:
    return listening.prepare(conn, get_settings().library_root, p["topic_id"], progress=progress, force=p.get("force", False))


@jobs.task(
    "closing", lane="model", label=N_("o balanço de uma sessão"), resumable=True,
    on_abort=lambda conn, row, error: closing.finalize(conn, row["session_id"], error=error),
)  # fmt: skip
def _closing(conn: sqlite3.Connection, p: dict, progress: jobs.Progress) -> dict:
    llm, label = providers.async_json(conn, get_settings())
    progress("balance", 0, 1)
    asyncio.run(closing.summarize(conn, p["session_id"], llm=llm, model_label=label))
    return {"session_id": p["session_id"]}


@jobs.task(
    "path", lane="model", label=N_("o plano de um percurso"),
    on_abort=lambda conn, row, error: topic_paths.abort(conn, json.loads(row["params"])["path_id"], error),
)  # fmt: skip
def _path(conn: sqlite3.Connection, p: dict, progress: jobs.Progress) -> dict:
    return topic_paths.run_plan(conn, p["path_id"], get_settings(), progress=progress)


@jobs.task("check", lane="model", label=N_("a conferência dos exemplos de um tema"))
def _check(conn: sqlite3.Connection, p: dict, progress: jobs.Progress) -> dict:
    return relevance.run_check(conn, p["topic_id"], get_settings(), progress=progress)


@jobs.task("support", lane="model", label=N_("a tradução para a língua de apoio"), by_params=True)
def _support(conn: sqlite3.Connection, p: dict, progress: jobs.Progress) -> dict:
    llm = providers.JsonModel(conn, get_settings())
    try:
        return support.run(conn, p["lang"], llm=llm, model_label=llm.label, progress=progress)
    finally:
        llm.close()


def check_topic(conn: sqlite3.Connection, topic_id: int) -> dict:
    return jobs.enqueue(conn, "check", {"topic_id": topic_id}, topic_id=topic_id)


def plan_path(conn: sqlite3.Connection, path_id: int) -> dict:
    """Põe o plano do percurso de tema na fila (a tarefa é única por tema de origem)."""
    origin = conn.execute("SELECT topic_id FROM paths WHERE id = ?", (path_id,)).fetchone()["topic_id"]
    return jobs.enqueue(conn, "path", {"path_id": path_id}, topic_id=origin)


def build_step(conn: sqlite3.Connection, step: dict) -> dict | None:
    """Monta o tema de um passo de percurso (com os termos conferidos do passo), se preciso."""
    if not step["build"]:
        job = jobs.latest(conn, "topic", topic_id=step["topic_id"])
        return job if job and job["running"] else None
    params = {"topic_id": step["topic_id"], "max_pages": 10, "queries": step["queries"]}
    return jobs.enqueue(conn, "topic", params, topic_id=step["topic_id"])


def prepare_next_step(conn: sqlite3.Connection, topic_id: int) -> list[dict]:
    """Começou a investigação de um passo de percurso: o tema do passo seguinte, se ainda não
    existe, entra na fila (com um modelo real configurado), para estar pronto quando o estudante
    chegar nele."""
    nxt = topic_paths.next_steps(conn, topic_id)
    if not nxt:
        return []
    try:
        providers.JsonModel(conn, get_settings()).close()
    except ProviderError:
        return []  # mock: montar exige um modelo
    return [j for path_id, n in nxt if (j := build_step(conn, topic_paths.prepare_step(conn, path_id, n)))]


def prepare_next_lesson(conn: sqlite3.Connection, topic_id: int) -> dict | None:
    """Começou a leitura de uma lição: a seguinte do percurso, se ainda não foi preparada, entra
    na fila (com um modelo real configurado), para estar pronta quando o estudante chegar nela."""
    t = conn.execute("SELECT path_id, lesson FROM topics WHERE id = ? AND kind = 'lesson'", (topic_id,)).fetchone()
    if not t:
        return None
    try:
        providers.JsonModel(conn, get_settings()).close()
    except ProviderError:
        return None  # mock: preparar exige um modelo
    lm = paths.lesson_map(conn, conn.execute("SELECT material_id FROM paths WHERE id = ?", (t["path_id"],)).fetchone()[0])
    nxt = next((n for n in lm if n > t["lesson"]), None)
    if nxt is None:
        return None
    tid = paths.lesson_topic(conn, t["path_id"], nxt, create=True)
    if conn.execute("SELECT status FROM topics WHERE id = ?", (tid,)).fetchone()["status"] != "new":
        return None  # já preparada (ou tentada)
    return jobs.enqueue(conn, "lesson", {"topic_id": tid}, topic_id=tid)


def close_session(conn: sqlite3.Connection, session_id: str) -> str:
    """Encerra a sessão. Com modelo, o balanço entra na fila ("closing"); sem modelo, a
    sessão fica registrada sem interpretação ("closed"); sem respostas, ela é descartada."""
    state = sessions.request_close(conn, session_id)
    if state != "closing":
        return state
    llm, _ = providers.async_json(conn, get_settings())
    if llm is None:
        closing.finalize(conn, session_id)
        return "closed"
    topic_id = conn.execute("SELECT topic_id FROM sessions WHERE id = ?", (session_id,)).fetchone()[0]
    jobs.enqueue(conn, "closing", {"session_id": session_id}, topic_id=topic_id, session_id=session_id)
    return "closing"
