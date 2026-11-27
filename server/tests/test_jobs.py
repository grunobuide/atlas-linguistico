from __future__ import annotations

import threading
import time

import pytest

from atlas import jobs
from atlas.db import connect

GATES: dict[str, threading.Event] = {}
LOG: list = []
ABORTED: list = []


def _gate(key: str) -> threading.Event:
    return GATES.setdefault(key, threading.Event())


@jobs.task("t_block", lane="t1", label="uma espera", on_abort=lambda c, row, err: ABORTED.append((row["id"], err)))
def _block(conn, p, progress):
    i = 0
    while not _gate(p["key"]).is_set():
        progress("waiting", i, 0)
        i += 1
        time.sleep(0.01)
    return {"key": p["key"]}


@jobs.task("t_quick", lane="t1", label="uma tarefa rápida", by_params=True)
def _quick(conn, p, progress):
    LOG.append(p["n"])
    return {"n": p["n"]}


@jobs.task("t_other", lane="t2", label="outra fila")
def _other(conn, p, progress):
    return {"lane": "t2"}


@jobs.task("t_fail", lane="t2", label="uma falha", on_abort=lambda c, row, err: ABORTED.append((row["id"], err)))
def _fail(conn, p, progress):
    raise RuntimeError("quebrou")


@jobs.task("t_again", lane="t2", label="refazível", resumable=True)
def _again(conn, p, progress):
    return {"again": True}


@pytest.fixture
def jconn(tmp_path):
    LOG.clear()
    ABORTED.clear()
    c = connect(tmp_path / "jobs.db")
    yield c
    for g in GATES.values():
        g.set()  # nenhum executor fica preso depois do teste
    c.close()


def _until(cond, timeout: float = 10.0):
    t0 = time.monotonic()
    while not cond():
        assert time.monotonic() - t0 < timeout, "condição não alcançada"
        time.sleep(0.02)


def test_queue_order_lanes_and_progress(jconn):
    a = jobs.enqueue(jconn, "t_block", {"key": "order"})
    _until(lambda: jobs.get(jconn, a["id"])["status"] == "running")
    q1 = jobs.enqueue(jconn, "t_quick", {"n": 1})
    q2 = jobs.enqueue(jconn, "t_quick", {"n": 2})
    # na fila, atrás da espera; a mesma tarefa com os mesmos parâmetros não entra de novo
    assert q1["queued"] and q1["running"] and q1["stage"] == "queued" and q1["waiting_for"] == "uma espera"
    assert jobs.get(jconn, q2["id"])["ahead"] == 2
    assert jobs.enqueue(jconn, "t_quick", {"n": 1})["id"] == q1["id"]
    assert jobs.enqueue(jconn, "t_block", {"key": "outra"})["id"] == a["id"]  # sem by_params: uma por vez

    # o progresso de quem roda vem da memória do executor
    _until(lambda: (jobs.get(jconn, a["id"])["done"] or 0) > 2)
    assert jobs.get(jconn, a["id"])["stage"] == "waiting"
    assert jobs.latest(jconn, "t_block")["id"] == a["id"]
    assert [j["id"] for j in jobs.active(jconn)] == [a["id"], q1["id"], q2["id"]]

    # a outra fila não espera a primeira
    other = jobs.wait(jconn, jobs.enqueue(jconn, "t_other")["id"])
    assert other["status"] == "done" and other["result"] == {"lane": "t2"}
    assert jobs.get(jconn, q1["id"])["status"] == "queued"

    _gate("order").set()
    assert jobs.wait(jconn, q2["id"])["status"] == "done"
    assert LOG == [1, 2]
    done = jobs.get(jconn, a["id"])
    assert done["status"] == "done" and done["result"] == {"key": "order"} and not done["running"]
    assert done["finished_at"] and done["error"] is None


def test_cancel_and_failure(jconn):
    a = jobs.enqueue(jconn, "t_block", {"key": "cancel"})
    _until(lambda: jobs.get(jconn, a["id"])["status"] == "running")
    q = jobs.enqueue(jconn, "t_quick", {"n": 3})
    # da fila: sai na hora (e o tipo é avisado); rodando: para no próximo passo
    assert jobs.cancel(jconn, q["id"])["status"] == "cancelled"
    assert jobs.cancel(jconn, a["id"])["status"] == "running"
    a = jobs.wait(jconn, a["id"])
    assert a["status"] == "cancelled" and a["error"] == "Cancelada"
    assert {e for _, e in ABORTED} == {"Cancelada"} and len(ABORTED) == 1  # t_quick não tem on_abort
    assert LOG == [] and jobs.cancel(jconn, 9999) is None

    f = jobs.wait(jconn, jobs.enqueue(jconn, "t_fail")["id"])
    assert f["status"] == "error" and f["error"] == "RuntimeError: quebrou"
    assert ABORTED[-1] == (f["id"], "RuntimeError: quebrou")


def test_recover_after_crash(jconn):
    now = "2026-11-18T10:00:00+00:00"
    with jconn:
        for kind, lane in (("t_again", "t2"), ("t_block", "t1"), ("t_quick", "t1")):
            jconn.execute(
                "INSERT INTO jobs (kind, lane, status, params, created_at, started_at) VALUES (?, ?, ?, ?, ?, ?)",
                (kind, lane, "running" if kind != "t_quick" else "queued",
                 '{"key": "x"}' if kind == "t_block" else '{"n": 9}' if kind == "t_quick" else "{}", now, now),
            )  # fmt: skip
    again, block, quick = (r[0] for r in jconn.execute("SELECT id FROM jobs ORDER BY id"))
    assert jobs.recover(jconn) == 2
    # a refazível volta para a fila e roda; a outra fica interrompida; a que estava na fila roda
    assert jobs.wait(jconn, again)["status"] == "done"
    b = jobs.get(jconn, block)
    assert b["status"] == "interrupted" and b["error"] == jobs.INTERRUPTED and ABORTED == [(block, jobs.INTERRUPTED)]
    assert jobs.wait(jconn, quick)["status"] == "done" and LOG == [9]
