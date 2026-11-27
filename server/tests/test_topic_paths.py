"""Percursos a partir de um tema: o plano do modelo conferido nos livros, os passos que viram temas,
o avanço pelo percurso, o planejador e a API; e a migração que refaz a tabela de percursos."""

from __future__ import annotations

import time

import pytest
from fastapi.testclient import TestClient

from atlas import db as atlas_db
from atlas.db import connect
from atlas.learn import paths, planner, prompts, sessions, topic_paths, topics
from tests.test_learn import FakeModel, extracted  # noqa: F401  (fixture)
from tests.test_planner import insert_grammar

STEPS = [
    {"role": "base", "title": "Verbos transitivos", "request": "verbos transitivos e seus argumentos",
     "why": "O ergativo marca o sujeito destes verbos.", "queries": ["transitive verbs", "x"]},
    {"role": "base", "title": "Coisa que os livros não têm", "request": "algo", "why": "", "queries": ["zzzqqq"]},
    {"role": "tema", "title": "Ergatividade", "request": "", "why": "O fenômeno explorado.", "queries": []},
    {"role": "extensão", "title": "Caso ergativo", "request": "de novo o tema", "why": "", "queries": ["ergative"]},
    {"role": "extensao", "title": "O sujeito", "request": "o sujeito da frase", "why": "Quem faz a ação.",
     "queries": ["subject"]},
    {"role": "extensao", "title": "Verbos transitivos", "request": "repetido", "why": "", "queries": ["transitive"]},
    {"role": "?", "title": "Ordem das palavras", "request": "ordem das palavras na frase", "why": "Depois do caso.",
     "queries": ["word order"]},
]  # fmt: skip
PLAN = {"title": "Do verbo ao caso", "summary": "Quem age, como se marca e onde fica.", "steps": STEPS}


class FakePathModel(FakeModel):
    """O modelo dos temas (test_learn) que também planeja percursos."""

    def __init__(self, conn=None, settings=None, plan=PLAN):
        super().__init__()
        self.plan = plan
        self.users: list[str] = []

    def __call__(self, system: str, user: str, schema: dict) -> dict:
        if schema is prompts.PATH_SCHEMA:
            self.calls.append(schema)
            self.users.append(user)
            return self.plan
        return super().__call__(system, user, schema)

    def close(self):
        pass


@pytest.fixture
def origin(extracted):  # noqa: F811
    """Um tema explorado ("Caso ergativo"), um outro tema já montado e uma gramática com sumário."""
    conn = extracted
    tid = topics.create_topic(conn, "nor", "ergatividade")
    topics.build_topic(conn, tid, llm=FakeModel(), model_label="fake")
    other = topics.create_topic(conn, "nor", "ordem das palavras")
    with conn:
        conn.execute("UPDATE topics SET status = 'ready', title = 'Ordem das palavras' WHERE id = ?", (other,))
    insert_grammar(conn, "nor", "Norwegian: A Concise Grammar", ["Chapter 3 Transitive verbs", "Word order", "Index"])
    return conn, tid, other


def test_plan_checks_each_step_in_the_books(origin):
    conn, tid, other = origin
    pid = topic_paths.create(conn, tid)
    assert topic_paths.create(conn, tid) == pid  # um percurso por tema
    assert paths.get_path(conn, pid)["status"] == "planning"

    llm = FakePathModel()
    r = topic_paths.plan(conn, pid, llm=llm, model_label="fake/json")
    reasons = {d["title"]: d["reason"] for d in r["dropped"]}
    assert reasons == {
        "Coisa que os livros não têm": "os livros quase não tratam disso (0 páginas)",
        "Caso ergativo": "é o próprio tema",
        "Verbos transitivos": "repete outro passo",
    }
    # o pedido ao modelo leva o tema, exemplos, os capítulos limpos e os outros temas
    user = llm.users[0]
    assert '"Caso ergativo"' in user and "Gizonak" in user and "- Transitive verbs" in user and "Index" not in user
    assert "Ordem das palavras" in user

    p = paths.get_path(conn, pid)
    assert (p["kind"], p["status"], p["title"], p["model"]) == ("topic", "ready", "Do verbo ao caso", "fake/json")
    assert p["origin"] == {"id": tid, "title": "Caso ergativo"}
    steps = p["steps"]
    assert [(s["n"], s["role"], s["title"]) for s in steps] == [
        (1, "base", "Verbos transitivos"),
        (2, "tema", "Caso ergativo"),
        (3, "extensao", "O sujeito"),
        (4, "extensao", "Ordem das palavras"),  # papel desconhecido depois do tema: extensão
    ]
    s1, s2, s3, s4 = steps
    assert s1["queries"] == ["transitive verbs"] and s1["pages"] == 8 and s1["books"] == 1 and s1["topic_id"] is None
    assert s1["chapter"]["title"] == "Transitive verbs" and s1["chapter"]["book"] == "Norwegian: A Concise Grammar"
    assert s2["origin"] and s2["topic_id"] == tid and s2["why"] == "O fenômeno explorado." and s2["status"] == "ready"
    assert s3["chapter"] is None and s3["status"] is None
    assert s4["topic_id"] == other  # tema que já existia na língua
    assert p["current"] == 1 and p["read"] == 0

    # na lista de percursos e na página do tema
    entry = paths.list_paths(conn, lang="nor")[0]
    assert (entry["kind"], entry["lessons"], entry["lesson"]["n"]) == ("topic", 4, 1)
    t = topics.get_topic(conn, tid)
    assert t["in_paths"] == [{"id": pid, "title": "Do verbo ao caso", "topic_id": tid, "status": "ready", "n": 2,
                              "total": 4, "origin": True}]  # fmt: skip
    assert [x["origin"] for x in topics.get_topic(conn, other)["in_paths"]] == [False]


def test_plan_without_material_and_failed_replan(origin):
    conn, tid, _ = origin
    pid = topic_paths.create(conn, tid)
    poor = {"title": "x", "summary": "", "steps": [{"role": "base", "title": "Nada", "request": "", "why": "", "queries": ["zzzqqq"]}]}
    llm = FakePathModel(plan=poor)
    with pytest.raises(topic_paths.PathError, match="não têm material"):
        topic_paths.plan(conn, pid, llm=llm, model_label="fake")
    assert len(llm.users) == topic_paths.TRIES  # pediu de novo, dizendo o que não passou
    assert "não passou na conferência" in llm.users[1] and "- Nada: os livros quase não tratam disso" in llm.users[1]
    p = paths.get_path(conn, pid)
    assert p["status"] == "error" and "1 passo conferido" in p["error"] and p["steps"] == []

    # a segunda proposta passa: ela vale
    class Second(FakePathModel):
        def __call__(self, system, user, schema):
            self.plan = poor if not self.users else PLAN
            return super().__call__(system, user, schema)

    topic_paths.replan(conn, pid)
    llm = Second()
    assert topic_paths.plan(conn, pid, llm=llm, model_label="fake")["steps"] == 4 and len(llm.users) == 2

    # com passos já planejados, um plano novo que falha mantém os antigos
    topic_paths.replan(conn, pid)
    with pytest.raises(topic_paths.PathError):
        topic_paths.plan(conn, pid, llm=FakePathModel(plan=poor), model_label="fake")
    p = paths.get_path(conn, pid)
    assert p["status"] == "ready" and len(p["steps"]) == 4 and "não têm material" in p["error"]

    # lição não é tema de exploração; percurso de tema não tem lições
    with pytest.raises(LookupError):
        paths.lesson_topic(conn, pid, 1)
    with pytest.raises(LookupError):
        topic_paths.create(conn, 999)


def test_steps_become_topics_and_the_path_advances(origin):
    conn, tid, other = origin
    pid = topic_paths.create(conn, tid)
    topic_paths.plan(conn, pid, llm=FakePathModel(), model_label="fake")

    # montar o passo 1: um tema novo, montado com os termos conferidos do passo
    step = topic_paths.prepare_step(conn, pid, 1)
    assert step["build"] and step["queries"] == ["transitive verbs"]
    assert topic_paths.prepare_step(conn, pid, 1)["topic_id"] == step["topic_id"]  # o mesmo tema
    topics.build_topic(conn, step["topic_id"], llm=FakeModel(), model_label="fake", extra_queries=step["queries"])
    t = topics.get_topic(conn, step["topic_id"])
    assert t["queries"] == ["ergative suffix", "transitive verbs"] and t["status"] == "ready"
    assert not topic_paths.prepare_step(conn, pid, 1)["build"]
    with pytest.raises(LookupError):
        topic_paths.prepare_step(conn, pid, 9)

    # investigar o passo 1: a sessão aparece no passo; encerrada, o passo conta como feito
    s = sessions.start(conn, step["topic_id"])
    p = paths.get_path(conn, pid)
    assert p["current"] == 1 and p["steps"][0]["session"]["id"] == s["id"]
    with conn:
        conn.execute("UPDATE sessions SET status = 'closed' WHERE id = ?", (s["id"],))
    p = paths.get_path(conn, pid)
    assert p["steps"][0]["done"] and p["steps"][0]["investigated"] == 1 and p["read"] == 1 and p["current"] == 2

    # o passo seguinte ao tema de origem ainda não tem tema
    assert topic_paths.next_steps(conn, tid) == [(pid, 3)]
    assert topic_paths.next_steps(conn, other) == []  # o último passo

    # apagar o tema de um passo devolve o passo a "não montado"; apagar o percurso não apaga temas
    topics.delete_topic(conn, step["topic_id"])
    assert paths.get_path(conn, pid)["steps"][0]["status"] is None
    assert paths.delete_path(conn, pid)
    assert {t["id"] for t in topics.list_topics(conn, "nor")} == {tid, other}
    assert conn.execute("SELECT COUNT(*) FROM path_steps").fetchone()[0] == 0


def test_planner_suggests_steps_and_new_paths(origin):
    conn, tid, _ = origin
    kinds = lambda: [(o["kind"], o["action"]["type"]) for o in planner.plan(conn, lang="nor", mode="progressive", seed=1)["options"]]  # noqa: E731
    assert ("new_path", "topic_path") not in kinds()  # nada investigado ainda

    s = sessions.start(conn, tid)
    with conn:
        conn.execute("UPDATE sessions SET status = 'closed', ended_at = '2026-01-02T00:00:00+00:00' WHERE id = ?", (s["id"],))
    opts = planner.plan(conn, lang="nor", mode="progressive", seed=1)["options"]
    o = next(o for o in opts if o["action"]["type"] == "topic_path")
    assert o["title"] == "Caso ergativo" and o["needs_model"]

    pid = topic_paths.create(conn, tid)
    topic_paths.plan(conn, pid, llm=FakePathModel(), model_label="fake")
    opts = planner.plan(conn, lang="nor", mode="progressive", seed=1)["options"]
    assert not any(o["action"]["type"] == "topic_path" for o in opts)  # já há um percurso de tema
    step = next(o for o in opts if o["action"]["type"] == "step")
    assert step["action"] == {"type": "step", "path_id": pid, "step": 1} and step["kind"] == "prepare"
    assert "passo 1 de 4" in step["context"] and "8 páginas" in step["why"]

    # o passo pronto vira "investigar", sem repetir a mesma opção da exploração
    sid = topic_paths.prepare_step(conn, pid, 1)["topic_id"]
    topics.build_topic(conn, sid, llm=FakeModel(), model_label="fake")
    opts = planner.plan(conn, lang="nor", seed=1)["options"]
    same = [o for o in opts if o["action"] == {"type": "session", "topic_id": sid}]
    assert len(same) == 1 and same[0]["mode"] == "progressive" and same[0]["kind"] == "investigate"


def _wait_job(conn, kind: str, topic_id: int, timeout: float = 30) -> dict:
    from atlas import jobs

    t0 = time.monotonic()
    while time.monotonic() - t0 < timeout:
        j = jobs.latest(conn, kind, topic_id=topic_id)
        if j and not j["running"]:
            return j
        time.sleep(0.1)
    raise AssertionError(f"{kind} não terminou")


def test_api_topic_path(api_env, monkeypatch):
    from atlas.ai import providers
    from atlas.api import app
    from atlas.catalog.scan import scan_library
    from atlas.content.extract import extract_materials

    conn = connect(api_env.db_path)
    scan_library(conn, api_env.library_root, workers=1)
    extract_materials(conn, api_env.library_root, langs=["nor"], workers=1)
    tid = topics.create_topic(conn, "nor", "ergatividade")
    topics.build_topic(conn, tid, llm=FakeModel(), model_label="fake")
    client = TestClient(app)

    # o modo mock não planeja
    r = client.post("/api/paths", json={"topic_id": tid})
    assert r.status_code == 400 and "mock" in r.json()["detail"]
    assert client.post("/api/paths", json={}).status_code == 400
    assert client.post("/api/paths", json={"topic_id": tid, "material_id": 1}).status_code == 400

    monkeypatch.setattr(providers, "JsonModel", FakePathModel)
    r = client.post("/api/paths", json={"topic_id": tid})
    assert r.status_code == 201 and r.json()["status"] == "planning"
    pid = r.json()["id"]
    job = _wait_job(conn, "path", tid)
    assert job["error"] is None and job["result"]["steps"] == 3
    p = client.get(f"/api/paths/{pid}").json()
    assert p["status"] == "ready" and [s["title"] for s in p["steps"]] == ["Verbos transitivos", "Caso ergativo", "O sujeito"]
    assert client.post("/api/paths", json={"topic_id": tid}).json()["id"] == pid
    assert client.post(f"/api/paths/{pid}/lessons/1").status_code == 404
    assert client.get("/api/paths").json()[0]["kind"] == "topic"

    # montar o passo 1 (na fila, com os termos do passo); depois ele fica pronto
    r = client.post(f"/api/paths/{pid}/steps/1")
    assert r.status_code == 202 and r.json()["job"]
    sid = r.json()["topic_id"]
    job = _wait_job(conn, "topic", sid)
    assert job["error"] is None and "transitive verbs" in topics.get_topic(conn, sid)["queries"]
    assert client.post(f"/api/paths/{pid}/steps/1").json() == {"topic_id": sid, "job": None}
    assert client.post(f"/api/paths/{pid}/steps/9").status_code == 404

    # investigar o passo 1 põe o tema do passo seguinte na fila (o passo 2 é o tema de origem: o 3)
    client.post(f"/api/topics/{sid}/sessions", json={})
    assert client.post(f"/api/topics/{tid}/sessions", json={}).status_code == 201
    step3 = client.get(f"/api/paths/{pid}").json()["steps"][2]
    assert step3["topic_id"]
    _wait_job(conn, "topic", step3["topic_id"])

    # refazer o plano e excluir: os temas ficam
    assert client.post(f"/api/paths/{pid}/plan").status_code == 202
    _wait_job(conn, "path", tid)
    assert client.get(f"/api/paths/{pid}").json()["steps"][0]["topic_id"] == sid  # o mesmo tema volta ao passo
    assert client.delete(f"/api/paths/{pid}").status_code == 204
    assert client.get(f"/api/topics/{sid}").status_code == 200
    conn.close()


def test_migration_rebuilds_paths_keeping_lessons(tmp_path, monkeypatch):
    """A migração 12 refaz a tabela de percursos sem apagar as lições em cascata."""
    from tests.test_paths import insert_course

    path = tmp_path / "old.db"
    monkeypatch.setattr(atlas_db, "MIGRATIONS", atlas_db.MIGRATIONS[:11])
    old = connect(path)
    mid = insert_course(old)
    now = "2026-01-01T00:00:00+00:00"
    with old:  # o esquema da versão 11: material_id obrigatório, sem kind
        pid = old.execute(
            "INSERT INTO paths (lang, material_id, title, created_at, updated_at) VALUES ('nor', ?, 'C', ?, ?)",
            (mid, now, now),
        ).lastrowid
        old.execute(
            "INSERT INTO topics (lang, request, title, status, kind, path_id, lesson, created_at, updated_at) "
            "VALUES ('nor', 'L1', 'Lição 1', 'new', 'lesson', ?, 1, ?, ?)",
            (pid, now, now),
        )
    assert old.execute("PRAGMA user_version").fetchone()[0] == 11
    old.close()

    monkeypatch.undo()
    conn = connect(path)
    assert conn.execute("PRAGMA user_version").fetchone()[0] == len(atlas_db.MIGRATIONS)
    assert conn.execute("PRAGMA foreign_keys").fetchone()[0] == 1
    row = conn.execute("SELECT kind, material_id, status FROM paths WHERE id = ?", (pid,)).fetchone()
    assert tuple(row) == ("course", mid, "ready")
    assert conn.execute("SELECT COUNT(*) FROM topics WHERE path_id = ?", (pid,)).fetchone()[0] == 1
    assert paths.get_path(conn, pid)["kind"] == "course"
    assert paths.delete_path(conn, pid)  # a cascata continua valendo na tabela nova
    assert conn.execute("SELECT COUNT(*) FROM topics").fetchone()[0] == 0
    conn.close()
