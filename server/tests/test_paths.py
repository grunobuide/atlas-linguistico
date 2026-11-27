"""Percursos (aprendizagem progressiva): lições de um livro de curso, a preparação de uma lição
(textos e vocabulário conferidos nas páginas) e a sessão de leitura."""

from __future__ import annotations

import asyncio
import time
import uuid

import pytest
from fastapi.testclient import TestClient

from atlas.content.text import search_form
from atlas.db import connect
from atlas.learn import closing, exercises, lessons, memory, paths, profile, sessions
from atlas.learn import reading_prompts as rp
from atlas.learn.topics import get_topic, list_topics, list_units

TITLES = ("Pamela og Håkon", "På kafé", "Familien", "I byen")
DIALOG = (
    "Leksjon 1\nDialog 1\nHÅKON: Hei! Jeg heter Håkon. Hva heter du?\n"
    "PAMELA: Jeg heter Pamela.\nJeg kommer fra England.\nHÅKON: Velkommen til Norge!\n"
    "Vocabulary\nhei hello\nheter is called\nkommer fra come from\n"
)
READING = "Lesetekst\nHåkon bor i Oslo. Han er student.\nPamela bor i London. Hun er lærer.\n"

LESSON = {
    "title": "Pamela og Håkon",
    "texts": [
        {"title": "Dialog 1", "kind": "dialogue", "lines": [
            {"speaker": "HÅKON", "text": "Hei! Jeg heter Håkon. Hva heter du?"},
            {"speaker": "PAMELA", "text": "Jeg heter Pamela. Jeg kommer fra England."},  # atravessa a quebra de linha
            {"speaker": "HÅKON", "text": "HÅKON: Velkommen til Norge!"},  # o nome repetido sai
            {"speaker": "PAMELA", "text": "Dette står ikke i boka."},  # não está na página
        ]},
        {"title": "Lesetekst", "kind": "", "lines": [
            {"speaker": "", "text": "Håkon bor i Oslo. Han er student. Pamela bor i London. Hun er lærer."},
        ]},
        {"title": "Inventado", "lines": [{"text": "Ingenting her stemmer."}, {"text": "Heller ikke dette."}]},
        {"title": "Dialog 1 de novo", "lines": [
            {"speaker": "HÅKON", "text": "Hei! Jeg heter Håkon. Hva heter du?"},
            {"speaker": "PAMELA", "text": "Jeg heter Pamela."},
        ]},
    ],
    "vocabulary": [
        {"text": "hei", "translit": "", "translation": "hello", "label": ""},
        {"text": "heter", "translit": "", "translation": "is called", "label": "verbo"},
        {"text": "kommer fra", "translit": "", "translation": "come from", "label": ""},
        {"text": "finnes ikke", "translit": "", "translation": "não existe", "label": ""},
        {"text": "bor", "translit": "", "translation": "", "label": ""},  # sem significado: fica de fora
        {"text": "Håkon", "translit": "", "translation": "Håkon", "label": ""},  # nome próprio: fica de fora
    ],
}
ACTIVITY = {
    "translations": [
        {"text": 1, "line": 1, "translation": "HÅKON: Oi! Eu me chamo Håkon. Como você se chama?"},
        {"text": 1, "line": 9, "translation": "linha que não existe"},
        {"text": 2, "line": 2, "translation": "Ele é estudante."},
    ],
    "questions": [
        {"question": "De onde Pamela vem?", "answer": "Da Inglaterra.", "text": 1, "lines": [2, 7]},
        {"question": "Curta", "answer": "x", "text": 1, "lines": [1]},
        {"question": "Onde Håkon mora?", "answer": "Em Oslo.", "text": 5, "lines": [1]},
    ],
    "writing": {"instruction": "Escreva duas frases sobre você.", "words": ["heter", "kommer fra", "inventada"]},
}


class FakeLessonModel:
    """Modelo de JSON (síncrono) da preparação: responde pelo esquema pedido."""

    label = "fake/json"

    def __init__(self, conn=None, settings=None):
        self.calls = []

    def __call__(self, system: str, user: str, schema: dict) -> dict:
        self.calls.append(schema)
        if schema is rp.LESSON_SCHEMA:
            return LESSON if "Lição 1\n" in user else {"title": "", "texts": [], "vocabulary": []}
        if schema is rp.VOCAB_SCHEMA:
            return {"items": [{"n": 1, "translation": "olá"}, {"n": 2, "translation": "chama-se"}, {"n": 3, "translation": "vem de"}]}
        if schema is rp.ACTIVITY_SCHEMA:
            return ACTIVITY
        if schema is rp.POINTS_SCHEMA:
            return {"points": []}  # os pontos da lição têm testes próprios
        raise AssertionError("esquema inesperado")

    def close(self):
        pass


def insert_course(conn, *, title="Norwegian Step by Step", n_lessons=4, span=3) -> int:
    """Um livro de curso com `n_lessons` lições de `span` páginas (pelo sumário)."""
    now, pages = "2026-01-01T00:00:00+00:00", n_lessons * span
    with conn:
        mid = conn.execute(
            "INSERT INTO materials (key, title, collection, rel_dir, lang, category, kind, format, file_count, "
            "size, download, status, seen_scan, updated_at, pages, text_pages, extracted_at) "
            "VALUES (?, ?, 'Norwegian', 'nor', 'nor', 'curso', 'document', 'pdf', 1, 1, 'complete', 'ready', 1, "
            "?, ?, ?, ?)",
            (f"nor/{title}", title, now, pages, pages, uuid.uuid4().hex),  # o mapa de lições é guardado por extração
        ).lastrowid
        for n in range(1, n_lessons + 1):
            conn.execute(
                "INSERT INTO sections (material_id, ord, level, title, page_start) VALUES (?, ?, 1, ?, ?)",
                (mid, n, f"{n} {TITLES[(n - 1) % len(TITLES)]}", (n - 1) * span + 1),
            )
        for p in range(1, pages + 1):
            text = {1: DIALOG, 3: READING}.get(p, f"Leksjon {(p - 1) // span + 1}\nØvelse {p}. Skriv setninger.")
            conn.execute(
                "INSERT INTO pages (material_id, page, label, text, search, source) VALUES (?, ?, ?, ?, ?, 'text')",
                (mid, p, str(p), text, search_form(text)),
            )
    return mid


@pytest.fixture
def lesson(conn):
    """Percurso do livro com a lição 1 preparada: (conn, path_id, topic_id)."""
    pid = paths.create_path(conn, insert_course(conn))
    tid = paths.lesson_topic(conn, pid, 1, create=True)
    lessons.build_lesson(conn, tid, llm=FakeLessonModel(), model_label="fake/json")
    return conn, pid, tid


def test_lesson_map_candidates_and_paths(conn):
    mid = insert_course(conn)
    short = insert_course(conn, title="Answer key", n_lessons=6, span=1)  # lições de 1 página: chave de respostas
    lm = paths.lesson_map(conn, mid)
    assert lm == {1: [1, 2, 3], 2: [4, 5, 6], 3: [7, 8, 9], 4: [10, 11, 12]}
    assert paths.followable(lm) and not paths.followable(paths.lesson_map(conn, short))
    assert paths.section_titles(conn, mid, lm)[1] == "Pamela og Håkon"

    c = paths.candidates(conn, "nor")
    assert [(x["material_id"], x["lessons"], x["path_id"]) for x in c] == [(mid, 4, None)]
    assert paths.candidates(conn, "ara") == []

    pid = paths.create_path(conn, mid)
    assert paths.create_path(conn, mid) == pid  # o mesmo livro, o mesmo percurso
    assert paths.candidates(conn, "nor")[0]["path_id"] == pid
    with pytest.raises(ValueError):
        paths.create_path(conn, short)
    with pytest.raises(LookupError):
        paths.create_path(conn, 999)

    p = paths.get_path(conn, pid)
    assert p["title"] == "Norwegian Step by Step" and p["current"] == 1 and p["read"] == 0
    first = p["lessons"][0]
    assert (first["title"], first["pages"], first["status"], first["topic_id"]) == ("Lição 1 · Pamela og Håkon", [1, 3], None, None)
    assert paths.lesson_topic(conn, pid, 2) is None
    with pytest.raises(LookupError):
        paths.lesson_topic(conn, pid, 9, create=True)
    assert paths.list_paths(conn, lang="nor")[0]["lesson"]["n"] == 1


def test_ground_texts_rules():
    pages = [{"page": 1, "text": DIALOG}, {"page": 3, "text": READING}]
    texts = lessons.ground_texts(LESSON["texts"], pages, non_latin=False)
    assert [t["title"] for t in texts] == ["Dialog 1", "Lesetekst"]  # inventado e repetido saem
    dialog, reading = texts
    assert dialog["kind"] == "diálogo" and reading["kind"] == "leitura"
    assert [ln["text"] for ln in dialog["lines"]] == [
        "Hei! Jeg heter Håkon. Hva heter du?", "Jeg heter Pamela. Jeg kommer fra England.", "Velkommen til Norge!"
    ]
    assert [ln["speaker"] for ln in dialog["lines"]] == ["HÅKON", "PAMELA", "HÅKON"]
    # um parágrafo vira uma linha por frase
    assert [ln["text"] for ln in reading["lines"]] == ["Håkon bor i Oslo.", "Han er student.", "Pamela bor i London.", "Hun er lærer."]
    assert {ln["page"] for ln in reading["lines"]} == {3}
    # menos de 60% das linhas achadas: o texto sai
    half = [{"title": "x", "lines": [{"text": "Hei! Jeg heter Håkon."}, {"text": "Han er student."}, {"text": "Nei."},
                                       {"text": "Ikke her."}, {"text": "Heller ikke."}]}]  # fmt: skip
    assert lessons.ground_texts(half, pages, non_latin=False) == []
    assert lessons.sentences("Hei. Han er her! «Ja.» 3. mai.") == ["Hei.", "Han er her!", "«Ja.» 3. mai."]


def test_build_lesson(lesson):
    conn, pid, tid = lesson
    content = lessons.reading(conn, tid)
    assert [len(t["lines"]) for t in content["texts"]] == [3, 4]
    d, r = content["texts"]
    assert d["lines"][0]["translation"] == "Oi! Eu me chamo Håkon. Como você se chama?"  # sem o nome de quem fala
    assert r["lines"][1]["translation"] == "Ele é estudante." and "translation" not in r["lines"][0]
    assert content["questions"] == [
        {"question": "De onde Pamela vem?", "answer": "Da Inglaterra.", "text": 0, "lines": [1]},
        {"question": "Onde Håkon mora?", "answer": "Em Oslo.", "text": 0, "lines": [0]},
    ]
    assert content["writing"] == {"instruction": "Escreva duas frases sobre você.", "words": ["heter", "kommer fra"]}

    # vocabulário: só o que está nas páginas, em português, com a glosa do livro na nota
    units = list_units(conn, tid)
    assert [(u["text"], u["translation"], u["note"], u["source"]["page"]) for u in units] == [
        ("hei", "olá", "No livro: hello", 1), ("heter", "chama-se", "No livro: is called", 1),
        ("kommer fra", "vem de", "No livro: come from", 1),
    ]

    t = get_topic(conn, tid)
    assert t["kind"] == "lesson" and t["status"] == "ready" and t["title"] == "Lição 1 · Pamela og Håkon"
    assert t["path"]["id"] == pid and t["path"]["lesson"] == 1 and t["reading"]
    assert tid not in {x["id"] for x in list_topics(conn)} and tid in {x["id"] for x in list_topics(conn, lessons=True)}
    first = paths.get_path(conn, pid)["lessons"][0]
    assert (first["status"], first["reading"], first["units"], first["topic_id"]) == ("ready", True, 3, tid)

    # lição sem texto nem vocabulário nas páginas: erro registrado
    t2 = paths.lesson_topic(conn, pid, 2, create=True)
    with pytest.raises(Exception, match="texto de leitura"):
        lessons.build_lesson(conn, t2, llm=FakeLessonModel(), model_label="fake/json")
    assert get_topic(conn, t2)["status"] == "error"

    # recall: do significado em português à forma (só nas lições)
    ex = exercises.build_practice(conn, tid, n=30, seed=1)
    recall = [e for e in ex if e["kind"] == "recall"]
    assert recall and recall[0]["shown"]["text"] in {"olá", "chama-se", "vem de"}
    assert "recall" in memory.WRITTEN


READ_BALANCE = {
    "discoveries": ["Apresentações: nome e origem."],
    "demonstrated": [{"text": "Você entendeu de onde Pamela vem.", "step": 2, "quote": "da Inglaterra"}],
    "introduced": [{"text": "heter quer dizer chama-se.", "via": "glosa"}],
    "difficulties": [],
}


class FakeJson:
    def __init__(self, data):
        self.data, self.calls = data, []

    async def __call__(self, system, user, schema):
        self.calls.append({"system": system, "user": user})
        return self.data


def test_reading_session(lesson):
    conn, pid, tid = lesson
    s = sessions.start(conn, tid, session_id="r1")
    assert s["mode"] == "reading" and s["step_count"] == 4 and s["tracks"] == [] and s["book"]["title"] == "Norwegian Step by Step"
    assert [st["kind"] for st in s["activity"]] == ["read", "question", "question", "write"]
    assert s["activity"][1]["hints"] == ["Releia “Dialog 1”, linha 2."]
    assert s["activity"][3]["words"] == ["heter", "kommer fra"] and s["activity"][3]["hints"] == []
    assert len(s["texts"]) == 2 and sessions.list_active(conn)[0]["mode"] == "reading"
    assert s["book"]["labels"] == {1: "1", 3: "3"}  # número impresso das páginas dos textos

    # glosas: do vocabulário do livro; fora dele, do tutor (guardada); a consulta entra uma vez
    ctx = sessions.lookup_context(conn, "r1", 0, 0, "heter?")
    g = ctx["found"]
    assert (g["source"], g["form"], g["translation"], g["page"], g["note"]) == ("book", "heter", "chama-se", 1, "verbo · No livro: is called")
    assert sessions.lookup_context(conn, "r1", 0, 1, "kommer")["found"]["form"] == "kommer fra"  # parte de uma expressão
    ctx = sessions.lookup_context(conn, "r1", 0, 0, "Håkon")
    assert ctx["found"] is None and ctx["line"].startswith("Hei!")
    system, user, schema = lessons.gloss_prompt(ctx)
    assert "Palavra: Håkon" in user and "Tradução da frase: Oi!" in user
    saved = lessons.save_gloss(conn, ctx, {"lemma": "Håkon", "translation": "nome próprio", "note": ""}, "fake")
    assert sessions.lookup_context(conn, "r1", 1, 0, "håkon")["found"]["source"] == "tutor"
    for gl in (g, g, saved):
        sessions.add_lookup(conn, "r1", gl)
    assert [x["word"] for x in sessions.get_session(conn, "r1")["lookups"]] == ["heter", "Håkon"]
    for args in ((5, 0, "x"), (0, 99, "x"), (0, 0, "!!")):
        with pytest.raises(ValueError):
            sessions.lookup_context(conn, "r1", *args)

    # respostas: o tutor recebe o texto, a pergunta e a resposta esperada
    turn = sessions.record_answer(conn, "r1", 0, "Duas pessoas se apresentam.")
    assert "Etapa 1 de 4" in turn.user and [x["page"] for x in turn.sources] == [1, 3]
    turn = sessions.record_answer(conn, "r1", 1, "Ela vem da Inglaterra.")
    assert "Resposta esperada (não a revele inteira): Da Inglaterra." in turn.user and [x["page"] for x in turn.sources] == [1]
    sessions.set_tutor(conn, "r1", 1, text="Isso, linha 2.", sources=turn.sources)
    sessions.record_answer(conn, "r1", 2, "Em Oslo.")
    turn = sessions.record_answer(conn, "r1", 3, "Jeg heter Ana. Jeg kommer fra Brasil.")
    assert "Palavras pedidas: heter, kommer fra" in turn.user
    with pytest.raises(ValueError):
        sessions.record_answer(conn, "r1", 4, "não há etapa 5")
    kinds = [r[0] for r in conn.execute("SELECT exercise FROM attempts WHERE topic_id = ? ORDER BY id", (tid,))]
    assert kinds == ["reading", "reading", "reading", "writing"]
    assert memory.topic_memory(conn, tid)["state"] != "demonstrated"  # respostas abertas não são domínio
    skills = {x["key"]: x for x in profile.skills(conn, "nor")}
    assert skills["reading"]["hypotheses"] == 3 and skills["writing"]["hypotheses"] == 1
    assert profile.profile(conn, "nor")["resume"][0]["mode"] == "reading"

    # balanço: o prompt da leitura, com as glosas consultadas
    assert sessions.request_close(conn, "r1") == "closing"
    llm = FakeJson(READ_BALANCE)
    asyncio.run(closing.summarize(conn, "r1", llm=llm, model_label="fake/json"))
    assert llm.calls[0]["system"] == rp.READING_CLOSING_SYSTEM
    assert "Glosas consultadas durante a leitura: heter 'chama-se'; Håkon 'nome próprio'" in llm.calls[0]["user"]
    assert "Palavras pedidas: heter, kommer fra." in llm.calls[0]["user"]
    s = sessions.get_session(conn, "r1")
    assert s["status"] == "closed" and s["summary"]["introduced"][0]["via"] == "glosa"
    assert s["summary"]["demonstrated"][0]["quote"] == "da Inglaterra"
    nxt = s["next"]
    assert nxt["kind"] == "practice" and nxt["lesson"]["n"] == 2 and nxt["lesson"]["status"] is None
    p = paths.get_path(conn, pid)
    assert p["read"] == 1 and p["current"] == 2 and p["lessons"][0]["read"] == 1
    assert {t["topic_id"] for lg in memory.overview(conn)["languages"] for t in lg["topics"]} == {tid}


def _wait(client, url: str, timeout: float = 30) -> dict:
    t0 = time.monotonic()
    while time.monotonic() - t0 < timeout:
        state = client.get(url).json()
        if not state["running"]:
            return state
        time.sleep(0.1)
    raise AssertionError(f"{url} não terminou")


def test_api_paths_flow(api_env, monkeypatch):
    from atlas.ai import providers
    from atlas.api import app

    conn = connect(api_env.db_path)
    mid = insert_course(conn)
    conn.close()
    client = TestClient(app)

    assert client.get("/api/paths/candidates", params={"lang": "nor"}).json()[0]["material_id"] == mid
    assert client.post("/api/paths", json={"material_id": 999}).status_code == 404
    r = client.post("/api/paths", json={"material_id": mid})
    assert r.status_code == 201
    pid = r.json()["id"]
    assert client.get("/api/paths").json()[0]["id"] == pid
    assert client.get("/api/paths/999").status_code == 404

    # preparar exige um modelo (o modo mock não lê páginas)
    r = client.post(f"/api/paths/{pid}/lessons/1")
    assert r.status_code == 400 and "mock" in r.json()["detail"]
    monkeypatch.setattr(providers, "JsonModel", FakeLessonModel)
    assert client.post(f"/api/paths/{pid}/lessons/9").status_code == 404
    r = client.post(f"/api/paths/{pid}/lessons/1")
    assert r.status_code == 202 and r.json()["job"]
    tid = r.json()["topic_id"]
    job = _wait(client, f"/api/topics/job?topic_id={tid}")
    assert job["error"] is None and job["result"]["texts"] == 2
    assert client.post(f"/api/paths/{pid}/lessons/1").json() == {"topic_id": tid, "job": None}  # já pronta
    assert client.post(f"/api/topics/{tid}/build", json={"max_pages": 2}).status_code == 400

    # a leitura começa; a lição seguinte entra na fila para ficar pronta
    s = client.post(f"/api/topics/{tid}/sessions").json()
    assert s["mode"] == "reading"
    t2 = client.get(f"/api/paths/{pid}").json()["lessons"][1]["topic_id"]
    assert t2 is not None
    _wait(client, f"/api/topics/job?topic_id={t2}")

    sid = s["id"]
    g = client.post(f"/api/sessions/{sid}/lookups", json={"word": "heter", "text": 0, "line": 0}).json()
    assert g["source"] == "book" and g["translation"] == "chama-se"
    g = client.post(f"/api/sessions/{sid}/lookups", json={"word": "Håkon", "text": 0, "line": 0}).json()
    assert g["source"] == "none"  # modo mock: sem glosa do tutor
    assert client.post(f"/api/sessions/{sid}/lookups", json={"word": "x", "text": 9, "line": 0}).status_code == 400
    s = client.post(f"/api/sessions/{sid}/answers", json={"step": 0, "answer": "Apresentações."}).json()
    assert s["answers"][0]["tutor"] == lessons.MOCK_REPLY and s["answers"][0]["sources"][0]["page"] == 1
    assert len(s["lookups"]) == 2

    r = client.post(f"/api/sessions/{sid}/close").json()
    assert r["status"] in ("closing", "closed")
    t0 = time.monotonic()
    while client.get(f"/api/sessions/{sid}").json()["status"] == "closing" and time.monotonic() - t0 < 30:
        time.sleep(0.1)
    assert client.get(f"/api/sessions/{sid}").json()["status"] == "closed"
    assert client.get(f"/api/paths/{pid}").json()["read"] == 1

    assert client.delete(f"/api/paths/{pid}").status_code == 204
    assert client.get(f"/api/topics/{tid}").status_code == 404
    assert client.delete(f"/api/paths/{pid}").status_code == 404
