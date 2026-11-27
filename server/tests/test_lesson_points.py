"""Pontos da lição (learn/lesson_points.py): as seções de gramática, de uso e de pronúncia de uma
lição, conferidas nas páginas, e o ponto de gramática que vira um tema de exploração."""

from __future__ import annotations

import time

import pytest
from fastapi.testclient import TestClient

from atlas import jobs
from atlas.db import connect
from atlas.learn import lesson_points, lessons, metalang, paths, planner, sessions
from atlas.learn import reading_prompts as rp
from atlas.learn.topics import create_topic, get_topic
from tests.test_paths import DIALOG, READING, FakeLessonModel, insert_course

# lição 1 em 5 páginas: a lista de conteúdos, as seções e um exercício
PAGES = {
    1: "In this lesson you will learn about:\nPersonal pronouns\nThe present tense\nHow to negate sentences\n" + DIALOG,
    2: "Language points\nPersonal pronouns\njeg\nI\ndu\nyou\nhan\nhe\nThe present tense\njeg snakker\nI speak\n"
    "hun snakker\nshe speaks\nPamela and hun are the subjects\n",
    3: READING + "Language in use\nSaying thank you\nTakk.\nMange takk.\n",
    4: "Exercise 3\nSkriv setninger.\n",
    5: "How to make a sentence negative\nJeg snakker ikke.\nHun bor ikke i Oslo.\n",
}

POINTS = {
    "points": [
        {"heading": "Personal pronouns", "kind": "gramática", "title": "Pronomes pessoais", "summary": "Os pronomes sujeito.",
         "examples": [{"text": "jeg", "translation": "eu"}, {"text": "du", "translation": "você"},
                      {"text": "vi", "translation": "nós"}]},  # "vi" não está na página
        {"heading": "The present tense", "kind": "Gramática", "title": "Presente dos verbos", "summary": "-r no infinitivo.",
         "examples": [{"text": "jeg snakker", "translation": "eu falo"}, {"text": "hun snakker", "translation": "ela fala"},
                      {"text": "Pamela and hun are the subjects", "translation": ""}]},  # comentário em inglês
        {"heading": "Saying thank you", "kind": "uso", "title": "Agradecer", "summary": "",
         "examples": [{"text": "Takk.", "translation": "Obrigado."}, {"text": "Mange takk.", "translation": "Muito obrigado."}]},
        # o título está só na lista de conteúdos; a seção diz "How to make a sentence negative", 4 páginas adiante
        {"heading": "How to negate sentences", "kind": "gramática", "title": "Negação", "summary": "ikke depois do verbo.",
         "examples": [{"text": "Jeg snakker ikke.", "translation": "Eu não falo."},
                      {"text": "Hun bor ikke i Oslo.", "translation": "Ela não mora em Oslo."}]},
        {"heading": "Exercise 3", "kind": "gramática", "title": "Exercício", "examples": [{"text": "Skriv setninger."}]},
        {"heading": "Invented heading", "kind": "gramática", "title": "Inventado", "examples": [{"text": "jeg"}]},
        {"heading": "Language points", "kind": "gramática", "title": "Pontos", "examples": [{"text": "jeg"}]},
        {"heading": "Personal pronouns", "kind": "gramática", "title": "De novo", "examples": [{"text": "han"}]},
        {"heading": "Dialog 1", "kind": "gramática", "title": "O diálogo", "examples": [{"text": "Hei!"}]},
        {"heading": "Hei", "kind": "vocabulário", "title": "Hei", "examples": [{"text": "Hei!"}]},
    ]
}


class FakePointsModel(FakeLessonModel):
    """O modelo da preparação, agora também com os pontos da lição."""

    def __call__(self, system: str, user: str, schema: dict) -> dict:
        if schema is rp.POINTS_SCHEMA:
            self.calls.append(schema)
            return POINTS
        return super().__call__(system, user, schema)


@pytest.fixture
def no_english(monkeypatch):
    # sem livros de referência no banco de teste: o filtro de metalíngua é simulado
    monkeypatch.setattr(metalang, "metalanguage_share", lambda conn, lang, text: 1.0 if "subjects" in text else 0.0)


def course(conn) -> tuple[int, int]:
    """Um curso com a lição 1 em 5 páginas (as de PAGES); devolve (path_id, topic_id da lição 1)."""
    mid = insert_course(conn, span=5)
    with conn:
        for p, text in PAGES.items():
            conn.execute("UPDATE pages SET text = ? WHERE material_id = ? AND page = ?", (text, mid, p))
    pid = paths.create_path(conn, mid)
    return pid, paths.lesson_topic(conn, pid, 1, create=True)


@pytest.fixture
def lesson(conn, no_english):
    pid, tid = course(conn)
    lessons.build_lesson(conn, tid, llm=FakePointsModel(), model_label="fake/json")
    return conn, pid, tid


def test_points_checked_in_the_pages(lesson):
    conn, pid, tid = lesson
    pts = lesson_points.for_lesson(conn, tid)
    assert [(p["kind"], p["heading"], p["page"]) for p in pts] == [
        ("grammar", "Personal pronouns", 2),  # a seção, não a lista de conteúdos (p. 1)
        ("grammar", "The present tense", 2),
        ("use", "Saying thank you", 3),
        ("grammar", "How to negate sentences", 5),  # ancorado onde estão os exemplos
    ]
    assert [e["text"] for e in pts[0]["examples"]] == ["jeg", "du"]  # "vi" não está na página
    assert [e["text"] for e in pts[1]["examples"]] == ["jeg snakker", "hun snakker"]  # o comentário em inglês saiu
    assert pts[1]["examples"][0] | {} == {"text": "jeg snakker", "translation": "eu falo", "page": 2, "label": "2"}
    assert pts[0]["title"] == "Pronomes pessoais" and pts[0]["summary"] == "Os pronomes sujeito."
    assert pts[2]["kind_label"] == "uso" and all(p["topic"] is None for p in pts)

    checked = lesson_points.checked(conn, tid)
    assert checked["proposed"] == 10 and checked["kept"] == 4
    assert {d["heading"]: d["reason"] for d in checked["dropped"]} == {
        "Exercise 3": "não é um ponto explicado pela lição",
        "Invented heading": "o título não está nas páginas da lição",
        "Language points": "não é um ponto explicado pela lição",
        "Dialog 1": "não é um ponto explicado pela lição",  # o título de um texto da lição
        "Hei": "não é um ponto explicado pela lição",  # tipo desconhecido
    }

    # a leitura, o percurso e o comando trazem os pontos
    s = sessions.start(conn, tid, session_id="r1")
    assert len(s["points"]["items"]) == 4 and s["points"]["checked"]["kept"] == 4 and s["points"]["job"] is None
    assert [p["title"] for p in paths.get_path(conn, pid)["lessons"][0]["points"]] == [
        "Pronomes pessoais", "Presente dos verbos", "Agradecer", "Negação",
    ]


def test_ground_points_rules(conn, no_english):
    pages = [{"page": p, "text": t} for p, t in PAGES.items()]
    raw = [
        {"heading": "“Saying thank you”", "kind": "uso", "title": "", "examples": [{"text": "Takk."}]},  # entre aspas
        {"heading": "Asking 'How are you?'", "kind": "uso", "title": "Perguntar", "examples": [{"text": "Takk."}]},
        {"heading": "The present tense", "kind": "gramática", "title": "Presente", "examples": [{"text": "Hun bor i Oslo."}]},
        "não é um ponto",
    ]
    kept, dropped = lesson_points.ground_points(conn, "nor", raw, pages)
    assert [(k["heading"], k["title"]) for k in kept] == [("Saying thank you", "Saying thank you")]  # título vazio: o do livro
    assert dropped == [
        {"heading": "Asking 'How are you?'", "reason": "o título não está nas páginas da lição"},
        {"heading": "The present tense", "reason": "nenhum exemplo achado nas páginas da seção"},
    ]


def test_point_topics(lesson):
    conn, pid, tid = lesson
    with pytest.raises(LookupError):
        lesson_points.investigate(conn, tid, 99)
    with pytest.raises(ValueError):
        lesson_points.investigate(conn, tid, 2)  # um uso não vira tema
    calls = []
    r = lesson_points.investigate(conn, tid, 0, before_build=lambda: calls.append(1))
    assert r["build"] and r["queries"] == ["Personal pronouns"] and calls == [1]
    t = get_topic(conn, r["topic_id"])
    assert t["request"] == "Pronomes pessoais" and t["kind"] == "phenomenon"
    assert [(x["lesson_id"], x["heading"], x["page"], x["path_id"]) for x in t["in_lessons"]] == [
        (tid, "Personal pronouns", 2, pid)
    ]
    assert lesson_points.investigate(conn, tid, 0)["topic_id"] == r["topic_id"]  # o mesmo tema
    pt = lesson_points.for_lesson(conn, tid)[0]
    assert pt["topic"]["id"] == r["topic_id"] and pt["topic"]["status"] == "new"

    # um tema já existente sobre o ponto é ligado na conferência; procurar de novo mantém as ligações
    neg = create_topic(conn, "nor", "Negação")
    lesson_points.extract(conn, tid, llm=FakePointsModel())
    pts = lesson_points.for_lesson(conn, tid)
    assert pts[0]["topic"]["id"] == r["topic_id"] and pts[3]["topic"]["id"] == neg
    assert pts[2]["topic"] is None  # usos não são ligados a temas


def test_planner_suggests_a_point_of_a_read_lesson(lesson):
    conn, pid, tid = lesson
    assert not any(o["action"]["type"] == "point" for o in planner.plan(conn, lang="nor", model=True)["options"])
    sessions.start(conn, tid, session_id="r1")
    with conn:
        conn.execute("UPDATE sessions SET status = 'closed', ended_at = '2026-11-25T10:00:00+00:00' WHERE id = 'r1'")
    opts = [o for o in planner.plan(conn, lang="nor", minutes=20, model=True)["options"] if o["action"]["type"] == "point"]
    assert len(opts) == 1
    o = opts[0]
    assert o["verb"] == "Montar e investigar" and o["title"] == "Pronomes pessoais" and o["needs_model"]
    assert o["action"] == {"type": "point", "topic_id": tid, "n": 0} and "“Personal pronouns”, p. 2" in o["why"]

    # o tema do ponto montado e investigado: a sugestão passa ao ponto seguinte
    first = lesson_points.investigate(conn, tid, 0)["topic_id"]
    with conn:
        conn.execute("UPDATE topics SET status = 'ready' WHERE id = ?", (first,))
        conn.execute(
            "INSERT INTO sessions (id, topic_id, mode, status, started_at, updated_at, ended_at) "
            "VALUES ('d1', ?, 'discovery', 'closed', '2026-11-25T11:00:00+00:00', '2026-11-25T11:20:00+00:00', "
            "'2026-11-25T11:20:00+00:00')",
            (first,),
        )
    o = next(o for o in planner.plan(conn, lang="nor", minutes=20, model=True)["options"] if o["action"]["type"] == "point")
    assert o["title"] == "Presente dos verbos" and o["action"]["n"] == 1


def _wait_job(client, job_id: int, timeout: float = 30) -> dict:
    t0 = time.monotonic()
    while time.monotonic() - t0 < timeout:
        j = client.get(f"/api/jobs/{job_id}").json()
        if not j["running"]:
            return j
        time.sleep(0.1)
    raise AssertionError("a tarefa não terminou")


def test_api_lesson_points(api_env, monkeypatch, no_english):
    from atlas.ai import providers
    from atlas.api import app

    conn = connect(api_env.db_path)
    pid, tid = course(conn)
    lessons.build_lesson(conn, tid, llm=FakeLessonModel(), model_label="fake/json")  # preparada antes dos pontos
    t2 = paths.lesson_topic(conn, pid, 2, create=True)
    other = create_topic(conn, "nor", "Ordem das palavras")
    conn.close()
    client = TestClient(app)

    assert client.post("/api/topics/999/points").status_code == 404
    assert client.post(f"/api/topics/{other}/points").status_code == 400  # não é uma lição
    assert client.post(f"/api/topics/{t2}/points").status_code == 400  # ainda não preparada
    r = client.post(f"/api/topics/{tid}/points")
    assert r.status_code == 400 and "mock" in r.json()["detail"]
    monkeypatch.setattr(providers, "JsonModel", FakePointsModel)
    r = client.post(f"/api/topics/{tid}/points")
    assert r.status_code == 202 and r.json()["kind"] == "lesson_points"
    job = _wait_job(client, r.json()["id"])
    assert job["error"] is None and job["result"] == {"proposed": 10, "points": 4, "dropped": 5}

    s = client.post(f"/api/topics/{tid}/sessions").json()
    assert [p["title"] for p in s["points"]["items"]][:2] == ["Pronomes pessoais", "Presente dos verbos"]

    assert client.post(f"/api/topics/{tid}/points/99").status_code == 404
    assert client.post(f"/api/topics/{tid}/points/2").status_code == 400  # um uso
    r = client.post(f"/api/topics/{tid}/points/1")
    assert r.status_code == 202 and r.json()["job"]["kind"] == "topic"
    point_topic = r.json()["topic_id"]
    jobs_conn = connect(api_env.db_path)
    j = jobs.latest(jobs_conn, "topic", topic_id=point_topic)
    if j["running"]:
        jobs.cancel(jobs_conn, j["id"])  # montar o tema exigiria o modelo de temas
    jobs_conn.close()
    t = client.get(f"/api/topics/{point_topic}").json()
    assert t["request"] == "Presente dos verbos" and t["in_lessons"][0]["heading"] == "The present tense"
