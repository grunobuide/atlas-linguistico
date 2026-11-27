"""Configuração de sessão: o planejador escolhe o que fazer pela língua (ou surpresa), modo,
duração e tema; a duração dimensiona a prática e a revisão e fica guardada na sessão."""

from __future__ import annotations

import random
import uuid
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient

from atlas.db import connect
from atlas.learn import exercises, lessons, memory, paths, planner, sessions, topics
from tests.test_learn import FakeModel, extracted  # noqa: F401  (fixture)
from tests.test_paths import FakeLessonModel, insert_course

NOW = "2026-01-01T00:00:00+00:00"


@pytest.fixture
def topic(extracted):  # noqa: F811
    conn = extracted
    tid = topics.create_topic(conn, "nor", "ergatividade")
    topics.build_topic(conn, tid, llm=FakeModel(), model_label="fake")
    return conn, tid


def _kinds(p: dict) -> list[str]:
    return [o["kind"] for o in p["options"]]


def insert_grammar(conn, lang: str, title: str, sections: list[str]) -> int:
    with conn:
        mid = conn.execute(
            "INSERT INTO materials (key, title, collection, rel_dir, lang, category, kind, format, file_count, "
            "size, download, status, seen_scan, updated_at, pages, text_pages, extracted_at) "
            "VALUES (?, ?, 'x', 'x', ?, 'gramatica', 'document', 'pdf', 1, 1, 'complete', 'ready', 1, ?, 50, 50, ?)",
            (f"{lang}/{title}", title, lang, NOW, uuid.uuid4().hex),
        ).lastrowid
        for i, s in enumerate(sections):
            conn.execute(
                "INSERT INTO sections (material_id, ord, level, title, page_start) VALUES (?, ?, 1, ?, ?)",
                (mid, i, s, 10 + i * 5),
            )
    return mid


def test_clean_section_and_matches():
    assert planner.clean_section("Chapter 22 Triptotes and diptotes") == "Triptotes and diptotes"
    assert planner.clean_section("2.1.1. Vowels and diphthongs") == "Vowels and diphthongs"
    assert planner.clean_section("2. SEGMENTS: INVENTORY") == "Segments: inventory"
    assert planner.clean_section("Chapter 8 Definite article …… 'al…, word order") == "Definite article 'al…, word order"
    for junk in ("Book Cover", "Copyright", "001", "Image 0373", "Contents", "Index", "Untitled", "12"):
        assert planner.clean_section(junk) is None, junk

    assert planner.matches("dual", "The dual")
    assert not planner.matches("dual", "Individual differences")  # palavra inteira, não pedaço
    assert planner.matches("verbo em segunda posição", "Verbo em Segunda Posição (V2)")
    assert planner.matches("familien", "Lição 5 · Familien")
    assert planner.matches("posicao do verbo", "A posição do verbo")  # sem acentos
    assert not planner.matches("ordem das palavras", "Plural fracto")
    assert not planner.matches("de", "de")  # sem palavras de conteúdo
    assert planner.exercises_for(5) == 8 and planner.exercises_for(10) == 15 and planner.exercises_for(20) == 30


def test_plan_explore_by_state_and_duration(topic, monkeypatch):
    conn, tid = topic
    assert planner.ready_languages(conn) == ["nor"]

    # tema montado e não investigado: em 20 minutos, investigar; em 5, a prática (que cabe)
    p = planner.plan(conn, lang="nor", minutes=20, seed=1, model=False)
    assert p["minutes"] == 20 and p["options"][0]["kind"] == "investigate"
    assert p["options"][0]["action"] == {"type": "session", "topic_id": tid}
    p5 = planner.plan(conn, lang="nor", minutes=5, seed=1, model=False)
    first = p5["options"][0]
    assert first["kind"] == "practice" and first["action"]["n"] == min(8, 4 * 2) and first["minutes"] <= 6
    assert planner.plan(conn, lang="nor", minutes=7, model=False)["minutes"] == 5  # a duração mais próxima

    # surpresa: a língua é sorteada entre as que têm livros lidos
    s = planner.plan(conn, seed=3, model=False)
    assert s["surprise"] and {o["language"]["code"] for o in s["options"]} == {"nor"}

    # modo progressivo sem percurso nem livro de curso: nada de exploração
    assert all(o["mode"] == "progressive" for o in planner.plan(conn, lang="nor", mode="progressive", model=False)["options"])

    # uma investigação em andamento vem primeiro, com a duração guardada na sessão
    s1 = sessions.start(conn, tid, minutes=10)
    assert s1["minutes"] == 10
    p = planner.plan(conn, lang="nor", minutes=10, model=False)
    assert p["options"][0]["kind"] == "resume" and "investigate" not in _kinds(p)
    assert sessions.start(conn, tid, minutes=5)["minutes"] == 5  # retomar com outra duração
    assert sessions.start(conn, tid)["minutes"] == 5

    # revisão vencida: dimensionada pela duração, só dos temas de exploração no modo exploração
    units = topics.list_units(conn, tid)
    for u in units:
        exercises.check_answer(conn, tid, unit_id=u["id"], exercise="meaning", key=None, answer=u["translation"], session="x")
    later = memory.now_utc() + timedelta(days=40)
    monkeypatch.setattr(memory, "now_utc", lambda: later)
    due = len(memory.due_cards(conn, lang="nor"))
    assert due == len(units)
    p = planner.plan(conn, lang="nor", mode="explore", minutes=5, model=False)
    review = next(o for o in p["options"] if o["kind"] == "review")
    assert review["action"] == {"type": "review", "lang": "nor", "kind": "phenomenon", "n": min(due, 8)}
    assert memory.due_cards(conn, lang="nor", kind="lesson") == []
    assert len(exercises.build_review(conn, lang="nor", kind="phenomenon", n=2)) == 2


def test_plan_request(topic):
    conn, tid = topic
    title = topics.get_topic(conn, tid)["title"]

    # o tema pedido já existe: as opções dele, e um tema novo como alternativa
    p = planner.plan(conn, lang="nor", request=title, minutes=20, model=False)
    assert p["options"][0]["action"].get("topic_id") == tid
    assert p["options"][-1]["kind"] == "new_topic" and p["options"][-1]["blocked"]  # sem modelo: bloqueado

    # nada corresponde: montar o tema novo (com modelo, liberado)
    p = planner.plan(conn, lang="nor", request="ordem das palavras", model=True)
    assert _kinds(p) == ["new_topic"] and not p["options"][0]["blocked"]
    assert p["options"][0]["action"] == {"type": "topic", "lang": "nor", "request": "ordem das palavras"}

    # surpresa com tema: a língua cuja gramática trata do assunto no sumário
    insert_grammar(conn, "ara", "Arabic: A Concise Grammar", ["Chapter 1 Introduction", "Chapter 11 The dual", "Index"])
    p = planner.plan(conn, request="dual", seed=1, model=True)
    o = p["options"][0]
    assert o["language"]["code"] == "ara" and o["kind"] == "new_topic" and "sumário" in o["why"]
    assert o["context"] == "Arabic: A Concise Grammar, p. 15"


def test_toc_suggestion_for_exploration(conn):
    mid = insert_grammar(
        conn, "ara", "Arabic: A Concise Grammar",
        ["Book Cover", "Preface", "Chapter 10 Gender", "Chapter 22 Triptotes and diptotes", "Image 0373"],
    )  # fmt: skip
    insert_grammar(conn, "ara", "Arabic Sociolinguistics", ["Diglossia and dialect groups"])
    with conn:
        conn.execute(
            "INSERT INTO pages (material_id, page, label, text, search, source) VALUES (?, 20, '7', 'x', 'x', 'text')",
            (mid,),
        )
    seen = set()
    for seed in range(12):
        s = planner.toc_suggestion(conn, "ara", random.Random(seed), taken=[])
        seen.add((s["request"], s["page"]))
        assert s["book"] == "Arabic: A Concise Grammar"  # a gramática antes da sociolinguística
    assert seen == {("Gender", "7"), ("Triptotes and diptotes", 25)}  # o número impresso, quando há
    left = planner.toc_suggestion(conn, "ara", random.Random(0), taken=["gênero gender"])
    assert left["request"] == "Triptotes and diptotes"  # um capítulo que já é tema não volta

    # sem nenhum tema na língua, o capítulo é a proposta da exploração (bloqueada sem modelo)
    p = planner.plan(conn, lang="ara", mode="explore", seed=2, model=True)
    assert p["options"][0]["kind"] == "new_topic" and p["options"][0]["action"]["type"] == "topic"
    assert planner.plan(conn, lang="ara", mode="explore", seed=2, model=False)["options"][0]["blocked"]


def test_plan_progressive(conn):
    mid = insert_course(conn)
    # sem percurso: começar um com o livro de curso
    p = planner.plan(conn, lang="nor", mode="progressive", model=True)
    assert p["options"][0]["kind"] == "new_path" and p["options"][0]["action"] == {"type": "path", "material_id": mid}

    pid = paths.create_path(conn, mid)
    p = planner.plan(conn, lang="nor", mode="progressive", model=False)
    assert _kinds(p) == ["prepare"] and p["options"][0]["blocked"]
    assert p["options"][0]["action"] == {"type": "lesson", "path_id": pid, "lesson": 1}

    tid = paths.lesson_topic(conn, pid, 1, create=True)
    lessons.build_lesson(conn, tid, llm=FakeLessonModel(), model_label="fake/json")
    p = planner.plan(conn, lang="nor", mode="progressive", minutes=20, model=False)
    assert p["options"][0]["kind"] == "read" and p["options"][0]["action"] == {"type": "session", "topic_id": tid}
    assert p["options"][0]["context"] == "Norwegian Step by Step"

    # lida a lição 1: a próxima a preparar, e o vocabulário da lida para praticar
    s = sessions.start(conn, tid)
    with conn:
        conn.execute("UPDATE sessions SET status = 'closed' WHERE id = ?", (s["id"],))
    p = planner.plan(conn, lang="nor", mode="progressive", minutes=10, model=True)
    assert set(_kinds(p)) == {"prepare", "practice"}
    prep = next(o for o in p["options"] if o["kind"] == "prepare")
    assert prep["action"]["lesson"] == 2 and not prep["blocked"]
    practice = next(o for o in p["options"] if o["kind"] == "practice")
    assert practice["verb"] == "Praticar o vocabulário" and practice["mode"] == "progressive"

    # o assunto de uma lição adiante: essa lição
    p = planner.plan(conn, lang="nor", request="familien", model=True)
    assert p["options"][0]["kind"] == "prepare" and p["options"][0]["action"]["lesson"] == 3

    # no modo exploração, nada dos percursos
    assert "prepare" not in _kinds(planner.plan(conn, lang="nor", mode="explore", model=True))


def test_api_plan_and_session_minutes(api_env):
    from atlas.api import app

    conn = connect(api_env.db_path)
    mid = insert_course(conn)
    conn.close()
    client = TestClient(app)

    r = client.get("/api/plan", params={"lang": "nor", "mode": "progressive", "minutes": 20})
    assert r.status_code == 200
    plan = r.json()
    assert plan["minutes"] == 20 and plan["languages"] == ["nor"]
    o = plan["options"][0]
    assert o["kind"] == "new_path" and o["action"]["material_id"] == mid
    assert o["blocked"]  # provedor mock: preparar lições exige um modelo real
    assert client.get("/api/plan", params={"minutes": 0}).status_code == 422
    assert client.get("/api/review", params={"kind": "outro"}).status_code == 422
    assert client.get("/api/review", params={"kind": "lesson", "lang": "nor"}).json()["items"] == []
