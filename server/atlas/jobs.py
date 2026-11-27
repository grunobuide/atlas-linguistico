"""Tarefas em segundo plano, guardadas no banco (tabela jobs).

Cada tarefa entra numa fila e roda num executor (uma thread por fila):
- "library": varredura e extração, que escrevem no catálogo;
- "model": construção de temas, preparação da escuta e balanços, que usam o modelo de IA ou
  a GPU (uma de cada vez, para não disputarem a memória da placa).
As duas filas andam em paralelo: uma varredura não segura mais a construção de um tema.

O progresso fica na memória enquanto a tarefa roda (e é gravado no banco a cada segundo); o
cancelamento é cooperativo: a tarefa para na próxima vez que informa o progresso. Se o servidor
cair, as tarefas que estavam rodando aparecem como interrompidas na volta; as que podem ser
refeitas sem efeito duplicado (`resumable`) voltam para a fila.
"""

from __future__ import annotations

import json
import sqlite3
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from . import i18n
from .i18n import tr

Progress = Callable[[str, int, int], None]

ACTIVE = ("queued", "running")
FLUSH_SECONDS = 1.0
INTERRUPTED = "Interrompida: o servidor foi reiniciado."


class Cancelled(BaseException):
    """Levantada no progresso de uma tarefa cancelada (BaseException: passa por `except Exception`)."""


@dataclass(frozen=True)
class Task:
    kind: str
    lane: str
    label: str  # "uma varredura", para "na fila depois de uma varredura"
    run: Callable[[sqlite3.Connection, dict, Progress], dict | None]
    resumable: bool = False  # refazer depois de uma queda não duplica nada
    by_params: bool = False  # a mesma tarefa com outros parâmetros é outra tarefa (extração)
    on_abort: Callable[[sqlite3.Connection, sqlite3.Row, str], None] | None = None


_TASKS: dict[str, Task] = {}


def task(kind: str, *, lane: str, label: str, resumable: bool = False, by_params: bool = False, on_abort=None):
    """Registra a função que executa um tipo de tarefa: fn(conn, params, progress) -> resultado."""

    def deco(fn):
        _TASKS[kind] = Task(kind, lane, label, fn, resumable, by_params, on_abort)
        return fn

    return deco


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _db_path(conn: sqlite3.Connection) -> str:
    return conn.execute("PRAGMA database_list").fetchone()[2]


# ---------------------------------------------------------------- consulta

_lock = threading.Lock()  # registro dos executores (e a decisão de um executor parar)
_enqueue_lock = threading.Lock()  # checagem de duplicata + inserção
_workers: dict[tuple[str, str], threading.Thread] = {}
_live: dict[int, dict] = {}  # progresso das tarefas que rodam neste processo


def public(conn: sqlite3.Connection, row: sqlite3.Row) -> dict:
    status = row["status"]
    live = _live.get(row["id"]) if status == "running" else None
    stage, done, total = (live["stage"], live["done"], live["total"]) if live else (row["stage"], row["done"], row["total"])
    t = _TASKS.get(row["kind"])
    out = {
        "id": row["id"],
        "kind": row["kind"],
        "label": tr(t.label) if t else row["kind"],
        "status": status,
        "running": status in ACTIVE,  # para a interface: ainda não terminou
        "queued": status == "queued",
        "stage": "queued" if status == "queued" else stage,
        "done": done,
        "total": total,
        "result": json.loads(row["result"]) if row["result"] else None,
        "error": row["error"],
        "topic_id": row["topic_id"],
        "session_id": row["session_id"],
        "created_at": row["created_at"],
        "started_at": row["started_at"],
        "finished_at": row["finished_at"],
    }
    if status == "queued":
        out["ahead"] = conn.execute(
            "SELECT COUNT(*) FROM jobs WHERE lane = ? AND status IN ('queued', 'running') AND id < ?",
            (row["lane"], row["id"]),
        ).fetchone()[0]
        first = conn.execute(
            "SELECT kind FROM jobs WHERE lane = ? AND status = 'running' ORDER BY id LIMIT 1", (row["lane"],)
        ).fetchone()
        out["waiting_for"] = (tr(_TASKS[first[0]].label) if first[0] in _TASKS else first[0]) if first else None
    return out


def get(conn: sqlite3.Connection, job_id: int) -> dict | None:
    row = conn.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()
    return public(conn, row) if row else None


def latest(conn: sqlite3.Connection, kind: str, *, topic_id: int | None = None, session_id: str | None = None) -> dict | None:
    """A tarefa em andamento desse tipo (a que roda, senão a primeira da fila); senão, a última."""
    sql, params = "SELECT * FROM jobs WHERE kind = ?", [kind]
    if topic_id is not None:
        sql += " AND topic_id = ?"
        params.append(topic_id)
    if session_id is not None:
        sql += " AND session_id = ?"
        params.append(session_id)
    row = conn.execute(
        sql + " ORDER BY CASE status WHEN 'running' THEN 0 WHEN 'queued' THEN 1 ELSE 2 END, "
        "CASE WHEN status IN ('queued', 'running') THEN id ELSE -id END LIMIT 1",
        params,
    ).fetchone()
    return public(conn, row) if row else None


def active(conn: sqlite3.Connection) -> list[dict]:
    rows = conn.execute("SELECT * FROM jobs WHERE status IN ('queued', 'running') ORDER BY id").fetchall()
    return [public(conn, r) for r in rows]


# ---------------------------------------------------------------- fila

def enqueue(
    conn: sqlite3.Connection, kind: str, params: dict | None = None, *,
    topic_id: int | None = None, session_id: str | None = None,
) -> dict:  # fmt: skip
    """Põe a tarefa na fila (ou devolve a mesma, se já estiver na fila ou rodando)."""
    t = _TASKS[kind]
    blob = json.dumps(params or {}, sort_keys=True, ensure_ascii=False)
    with _enqueue_lock:  # a checagem de duplicata e a inserção não podem se intercalar
        same = conn.execute(
            "SELECT * FROM jobs WHERE kind = ? AND status IN ('queued', 'running') "
            "AND topic_id IS ? AND session_id IS ?" + (" AND params = ?" if t.by_params else "")
            + " ORDER BY id LIMIT 1",
            (kind, topic_id, session_id, *((blob,) if t.by_params else ())),
        ).fetchone()
        if same:
            return public(conn, same)
        with conn:
            cur = conn.execute(
                "INSERT INTO jobs (kind, lane, status, params, topic_id, session_id, created_at) "
                "VALUES (?, ?, 'queued', ?, ?, ?, ?)",
                (kind, t.lane, blob, topic_id, session_id, _now()),
            )
    _kick(_db_path(conn), t.lane)
    return get(conn, cur.lastrowid)


def cancel(conn: sqlite3.Connection, job_id: int) -> dict | None:
    """Tira da fila, ou pede para a tarefa parar no próximo passo."""
    row = conn.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()
    if not row:
        return None
    with conn:  # só sai da fila se o executor ainda não a pegou
        taken = conn.execute(
            "UPDATE jobs SET status = 'cancelled', error = 'Cancelada', finished_at = ? "
            "WHERE id = ? AND status = 'queued'",
            (_now(), job_id),
        ).rowcount
    if taken and (t := _TASKS.get(row["kind"])) and t.on_abort:
        t.on_abort(conn, row, "Cancelada")
    elif not taken and (live := _live.get(job_id)):
        live["cancel"] = True
    return get(conn, job_id)


def recover(conn: sqlite3.Connection) -> int:
    """Na partida do servidor: o que estava rodando foi interrompido; o que dá para refazer volta
    para a fila. Devolve quantas tarefas foram afetadas."""
    rows = conn.execute("SELECT * FROM jobs WHERE status = 'running'").fetchall()
    for row in rows:
        t = _TASKS.get(row["kind"])
        if t and t.resumable:
            with conn:
                conn.execute("UPDATE jobs SET status = 'queued', started_at = NULL WHERE id = ?", (row["id"],))
            continue
        with conn:
            conn.execute(
                "UPDATE jobs SET status = 'interrupted', error = ?, finished_at = ? WHERE id = ?",
                (INTERRUPTED, _now(), row["id"]),
            )
        if t and t.on_abort:
            t.on_abort(conn, row, INTERRUPTED)
    path = _db_path(conn)
    for (lane,) in conn.execute("SELECT DISTINCT lane FROM jobs WHERE status = 'queued'").fetchall():
        _kick(path, lane)
    return len(rows)


# ---------------------------------------------------------------- execução

def _kick(db_path: str, lane: str) -> None:
    """Garante um executor para a fila. A decisão de encerrar o executor é tomada sob o mesmo
    lock, depois de olhar a fila: uma tarefa inserida antes do kick nunca fica órfã."""
    with _lock:
        if (db_path, lane) in _workers:
            return
        th = threading.Thread(target=_worker, args=(db_path, lane), name=f"atlas-jobs-{lane}", daemon=True)
        _workers[(db_path, lane)] = th
    th.start()


def _worker(db_path: str, lane: str) -> None:
    from .db import connect  # importação tardia: db não depende da fila

    conn = None
    try:
        conn = connect(Path(db_path))
        next_sql = "SELECT * FROM jobs WHERE lane = ? AND status = 'queued' ORDER BY id LIMIT 1"
        while True:
            row = conn.execute(next_sql, (lane,)).fetchone()
            if row is None:
                with _lock:  # olhar de novo e sair sob o lock de _kick: nada fica órfão
                    if conn.execute(next_sql, (lane,)).fetchone() is None:
                        _workers.pop((db_path, lane), None)
                        return
                continue
            _live[row["id"]] = {"stage": None, "done": 0, "total": 0, "cancel": False, "flushed": 0.0}
            with conn:
                taken = conn.execute(
                    "UPDATE jobs SET status = 'running', started_at = ?, stage = NULL, done = 0, total = 0 "
                    "WHERE id = ? AND status = 'queued'",
                    (_now(), row["id"]),
                ).rowcount
            if not taken:  # cancelada entre a leitura e agora
                _live.pop(row["id"], None)
                continue
            _run(conn, row)
    finally:
        with _lock:
            if _workers.get((db_path, lane)) is threading.current_thread():
                _workers.pop((db_path, lane), None)
        if conn is not None:
            conn.close()


def _content_lang(conn: sqlite3.Connection) -> str:
    """As tarefas da fila "model" escrevem conteúdo do tutor: na língua de apoio."""
    from .learn.support import support_lang  # importação tardia: learn usa a fila

    return support_lang(conn)


def _run(conn: sqlite3.Connection, row: sqlite3.Row) -> None:
    job_id, live = row["id"], _live[row["id"]]

    def flush() -> None:
        live["flushed"] = time.monotonic()
        with conn:
            conn.execute(
                "UPDATE jobs SET stage = ?, done = ?, total = ? WHERE id = ?",
                (live["stage"], live["done"], live["total"], job_id),
            )

    def progress(stage: str, done: int, total: int) -> None:
        if live["cancel"]:
            raise Cancelled()
        live.update(stage=stage, done=done, total=total)
        if time.monotonic() - live["flushed"] >= FLUSH_SECONDS:
            flush()

    t = _TASKS.get(row["kind"])
    result, status, error = None, "done", None
    try:
        if t is None:
            raise LookupError(f"Tarefa desconhecida: {row['kind']}")
        with i18n.using(_content_lang(conn) if t.lane == "model" else None):
            result = t.run(conn, json.loads(row["params"] or "{}"), progress)
    except Cancelled:
        status, error = "cancelled", "Cancelada"
    except Exception as e:  # mostrado na interface
        status, error = "error", f"{type(e).__name__}: {e}"
    if status != "done" and t and t.on_abort:
        try:
            t.on_abort(conn, row, error)
        except Exception:  # noqa: S110 — o registro da tarefa abaixo importa mais
            pass
    with conn:
        conn.execute(
            "UPDATE jobs SET status = ?, stage = ?, done = ?, total = ?, result = ?, error = ?, finished_at = ? "
            "WHERE id = ?",
            (status, live["stage"], live["done"], live["total"],
             json.dumps(result, ensure_ascii=False, default=str) if result is not None else None,
             error, _now(), job_id),
        )  # fmt: skip
    _live.pop(job_id, None)


def wait(conn: sqlite3.Connection, job_id: int, timeout: float = 30.0) -> dict:
    """Espera a tarefa terminar (linha de comando e testes)."""
    t0 = time.monotonic()
    while True:
        j = get(conn, job_id)
        if j is None or not j["running"]:
            return j
        if time.monotonic() - t0 > timeout:
            raise TimeoutError(f"A tarefa {job_id} não terminou")
        time.sleep(0.05)
