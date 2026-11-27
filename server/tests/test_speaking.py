"""Fala: o que o reconhecedor entendeu comparado ao texto esperado, a leitura em voz alta das linhas
de uma lição (na sessão e no balanço) e as respostas ditas nos exercícios de forma."""

from __future__ import annotations

import asyncio

import pytest
from fastapi.testclient import TestClient

from atlas.db import connect
from atlas.learn import closing, exercises, memory, profile, sessions, speaking
from atlas.learn import reading_prompts as rp
from atlas.learn.topics import list_units
from tests.test_paths import READ_BALANCE, FakeJson, lesson  # noqa: F401  (fixture)


def heard(text: str, prob: float = 0.9) -> list[list]:
    """Palavras como o reconhecedor as devolve: [início, fim, palavra, probabilidade]."""
    return [[i * 0.4, i * 0.4 + 0.3, w, prob] for i, w in enumerate(text.split())]


def status(r: dict) -> list[str]:
    return [t["status"] for t in r["tokens"]]


def test_align():
    r = speaking.align("Jeg er gift med Pamela.", heard("Jeg er gift med Pamela."), "nor")
    assert status(r) == ["ok"] * 5 and r["share"] == 1.0 and r["read"]

    # o que faltou, o que sobrou e as palavras parecidas
    r = speaking.align("Pamela reiser til Oslo hver dag.", heard("Pamela reiser til Oslo"), "nor")
    assert status(r) == ["ok", "ok", "ok", "ok", "missed", "missed"] and r["share"] == 0.67 and not r["read"]
    r = speaking.align("Hun snakker norsk.", heard("hun snakker norske eh"), "nor")
    assert status(r) == ["ok", "ok", "near"] and r["tokens"][2]["heard"] == "norske" and r["extra"] == ["eh"]
    assert speaking.align("Jeg er lærer.", heard("Jeg er lel."), "nor")["tokens"][2]["status"] == "missed"  # curta: só igual
    assert status(speaking.align("Håkon", heard("Hakon"), "nor")) == ["ok"]  # sem diacrítico, a mesma forma
    assert status(speaking.align("Lillestrøm", heard("Lillestrom"), "nor")) == ["near"]  # ø é outra letra

    # um composto ouvido em duas palavras, duas palavras ouvidas como uma; números não contam
    assert status(speaking.align("på et turistkontor", heard("på et turist kontor"), "nor")) == ["ok"] * 3
    assert status(speaking.align("i dag kommer", heard("idag kommer"), "nor")) == ["ok"] * 3
    r = speaking.align("Vi har 2 barn.", heard("Vi har to barn"), "nor")
    assert status(r) == ["ok", "ok", "skip", "ok"] and r["total"] == 3 and r["extra"] == ["to"]

    # árabe: sem vogais curtas e com alef unificado; sem o artigo, parecida
    r = speaking.align("ذَهَبَ الوَلَدُ إِلَى المَدْرَسَةِ", heard("ذهب الولد الى مدرسة"), "ara")
    assert status(r) == ["ok", "ok", "ok", "near"]

    assert speaking.align("Hei!", [], "nor")["share"] == 0 and not speaking.align("…", [], "nor")["read"]


def fake(text: str):
    return lambda data, lang: (heard(text), 2.0)


def test_read_aloud_in_reading_session(lesson):
    conn, pid, tid = lesson
    sessions.start(conn, tid, session_id="r1")
    line = sessions.get_session(conn, "r1")["texts"][0]["lines"][0]["text"]
    assert line == "Hei! Jeg heter Håkon. Hva heter du?"

    # sem fala na gravação: nada registrado
    r = speaking.read_aloud(conn, "r1", 0, 0, b"x", transcriber=lambda d, lang: ([], 1.0))
    assert r["silent"] and r["spoken"] == []

    r = speaking.read_aloud(conn, "r1", 0, 0, b"x", transcriber=fake("Hei jeg heter Hogan hva heter du"))
    assert status(r) == ["ok", "ok", "ok", "missed", "ok", "ok", "ok"] and r["read"]  # 6 de 7
    r = speaking.read_aloud(conn, "r1", 0, 0, b"x", transcriber=fake(line))
    assert r["share"] == 1.0
    speaking.read_aloud(conn, "r1", 0, 1, b"x", transcriber=fake("Jeg heter"))
    spoken = sessions.get_session(conn, "r1")["spoken"]
    assert [(s["line"], s["tries"], s["read"]) for s in spoken] == [(0, 2, True), (1, 1, False)]  # a última de cada linha

    for args in ((0, 99), (9, 0)):
        with pytest.raises(ValueError):
            speaking.read_aloud(conn, "r1", *args, b"x", transcriber=fake("x"))

    # memória: prática com auxílio, nunca domínio; no perfil, a fala
    rows = conn.execute("SELECT exercise, correct, spoken, mode FROM attempts WHERE topic_id = ?", (tid,)).fetchall()
    assert [tuple(r) for r in rows] == [("speaking", 1, 1, "reading"), ("speaking", 1, 1, "reading"), ("speaking", 0, 1, "reading")]
    m = memory.topic_memory(conn, tid)
    assert m["state"] == "aided" and m["sessions"][0]["read_aloud"] == 3 and m["sessions"][0]["hypotheses"] == []
    sp = {x["key"]: x for x in profile.skills(conn, "nor")}["speaking"]
    assert (sp["hypotheses"], sp["recognized"], sp["answers"]) == (3, 2, 0)

    # só leitura em voz alta: a sessão não é descartada, e o balanço recebe as palavras não entendidas
    assert sessions.request_close(conn, "r1") == "closing"
    balance = READ_BALANCE | {"introduced": [{"text": "Texto 1, linha 5", "via": "tutor"},
                                             {"text": "heter quer dizer chama-se.", "via": "glosa"}]}
    llm = FakeJson(balance)
    asyncio.run(closing.summarize(conn, "r1", llm=llm, model_label="fake/json"))
    user = llm.calls[0]["user"]
    assert "Leitura em voz alta" in user and "- texto 1, linha 2: 2 de 7 palavras iguais; não entendeu: Pamela., Jeg, kommer, fra, England." in user
    s = sessions.get_session(conn, "r1")
    assert s["status"] == "closed" and len(s["spoken"]) == 2
    # sem etapas nem glosas consultadas: nada "apresentado" (não houve tutor nem pista); nada formulado
    assert s["summary"]["introduced"] == [] and s["summary"]["demonstrated"] == []


def test_reading_closing_prompt_lists_near_words():
    entry = {"text": 0, "line": 2, "total": 3, "tokens": [
        {"text": "Hun", "status": "ok", "heard": None}, {"text": "snakker", "status": "near", "heard": "snakke"},
        {"text": "norsk.", "status": "missed", "heard": None},
    ]}  # fmt: skip
    user = rp.reading_closing_user(language="Norueguês", lesson_title="L", texts=[], steps=[], lookups=[], spoken=[entry])
    assert "- texto 1, linha 3: 1 de 3 palavras iguais; não entendeu: norsk.; parecidas: snakker (ouviu snakke)" in user


def test_spoken_answer(lesson):
    conn, pid, tid = lesson
    units = {u["text"]: u for u in list_units(conn, tid)}
    heter = units["heter"]
    ask = dict(unit_id=heter["id"], exercise="recall", data=b"x", session="p1")

    r = speaking.spoken_answer(conn, tid, **ask, transcriber=fake("hun heter"))  # a forma no meio da fala
    assert r["correct"] and r["reveal"] and r["heard"] == "hun heter" and r["expected"]["text"] == "heter"

    # erro: pista e nova tentativa; sem fala: não conta como tentativa
    r = speaking.spoken_answer(conn, tid, **ask, transcriber=fake("hetta"))
    assert not r["correct"] and not r["reveal"] and r["hint"] and r["heard"] == "hetta"
    r = speaking.spoken_answer(conn, tid, **ask, try_n=2, transcriber=lambda d, lang: ([], 0.5))
    assert r["retry"] and r["hint"] == exercises.SILENT
    r = speaking.spoken_answer(conn, tid, **ask, try_n=2, transcriber=fake("kommer"))
    assert not r["correct"] and r["reveal"]
    # forma longa: o reconhecedor pode errar uma letra
    km = units["kommer fra"]
    assert speaking.spoken_answer(conn, tid, unit_id=km["id"], exercise="recall", data=b"x", transcriber=fake("komer fra"))["correct"]

    with pytest.raises(ValueError):
        speaking.spoken_answer(conn, tid, unit_id=heter["id"], exercise="meaning", data=b"x", transcriber=fake("x"))
    assert speaking.spoken_answer(conn, 999, **ask, transcriber=fake("x")) is None

    rows = conn.execute("SELECT grade, spoken FROM attempts WHERE topic_id = ? ORDER BY id", (tid,)).fetchall()
    assert [tuple(r) for r in rows] == [(3, 1), (None, 1), (1, 1), (3, 1)]
    skills = {x["key"]: x for x in profile.skills(conn, "nor")}
    assert (skills["speaking"]["answers"], skills["speaking"]["first"]) == (3, 2)
    assert skills["forms"]["answers"] == 0  # dita, não escrita
    assert memory.topic_memory(conn, tid)["sessions"][0]["items"][0]["spoken"]


def test_api_speech(api_env, monkeypatch):
    from atlas.api import app
    from tests.test_paths import FakeLessonModel, insert_course
    from atlas.learn import lessons, paths

    conn = connect(api_env.db_path)
    pid = paths.create_path(conn, insert_course(conn))
    tid = paths.lesson_topic(conn, pid, 1, create=True)
    lessons.build_lesson(conn, tid, llm=FakeLessonModel(), model_label="fake/json")
    sid = sessions.start(conn, tid)["id"]
    heter = next(u for u in list_units(conn, tid) if u["text"] == "heter")
    conn.close()
    monkeypatch.setattr(speaking, "transcribe", fake("Hei jeg heter Håkon"))
    client = TestClient(app)

    assert set(client.get("/api/speech").json()) >= {"available", "reason", "model", "max_seconds"}
    url = f"/api/sessions/{sid}/read-aloud"
    r = client.post(url, params={"text": 0, "line": 0}, content=b"webm", headers={"Content-Type": "audio/webm"})
    assert r.status_code == 200 and r.json()["ok"] == 4 and len(r.json()["spoken"]) == 1
    assert client.post(url, params={"line": 99}, content=b"webm").status_code == 400
    assert client.post(url, content=b"").status_code == 400
    big = client.post(url, content=b"x" * (speaking.MAX_BYTES + 1))
    assert big.status_code == 413
    assert client.post("/api/sessions/nada/read-aloud", content=b"webm").status_code == 404

    url = f"/api/topics/{tid}/attempts/spoken"
    r = client.post(url, params={"exercise": "recall", "unit_id": heter["id"]}, content=b"webm")
    assert r.status_code == 200 and r.json()["correct"] and r.json()["heard"] == "Hei jeg heter Håkon"
    assert client.post(url, params={"exercise": "meaning", "unit_id": heter["id"]}, content=b"webm").status_code == 400
    assert client.post(url, params={"exercise": "recall", "unit_id": 99999}, content=b"webm").status_code == 404

    def broken(data, lang):
        raise speaking.SpeechError("Fala indisponível: sem ffmpeg.")

    monkeypatch.setattr(speaking, "transcribe", broken)
    r = client.post(url, params={"exercise": "recall", "unit_id": heter["id"]}, content=b"webm")
    assert r.status_code == 400 and "indisponível" in r.json()["detail"]

    # encerrada, a sessão não aceita mais leitura
    client.post(f"/api/sessions/{sid}/close", json={})
    assert client.post(f"/api/sessions/{sid}/read-aloud", content=b"webm").status_code == 409
