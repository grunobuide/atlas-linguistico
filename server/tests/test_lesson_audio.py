"""Escuta das lições: o alinhamento dos textos com a transcrição das faixas do curso, a preparação
(faixas candidatas, conflito entre textos, trecho posto de lado) e o ditado na leitura."""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from atlas.content import audio, speech
from atlas.db import connect
from atlas.learn import closing, lesson_audio, memory, paths, profile, sessions
from tests.test_paths import READ_BALANCE, FakeJson, lesson  # noqa: F401  (fixture)


def said(*parts: str, start: float = 0.0) -> list[list]:
    """Palavras reconhecidas, frase a frase, com uma pausa de 2 s depois de cada frase."""
    words, t = [], start
    for part in parts:
        for word in part.split():
            words.append([round(t, 2), round(t + 0.3, 2), word, 0.9])
            t += 0.35
        t += 2.0
    return words


DIALOG = {"title": "Dialog 1", "lines": [
    {"speaker": "HÅKON", "text": "Hei! Jeg heter Håkon. Hva heter du?"},
    {"speaker": "PAMELA", "text": "Jeg heter Pamela. Jeg kommer fra England."},
    {"speaker": "HÅKON", "text": "Velkommen til Norge!"},
]}  # fmt: skip
READING = {"title": "Lesetekst", "lines": [
    {"text": "Håkon bor i Oslo."}, {"text": "Han er student."},
    {"text": "Pamela bor i London."}, {"text": "Hun er lærer."},
]}  # fmt: skip

# a faixa: narração em inglês, o diálogo de uma vez e o texto de leitura em pedaços, cada um dito
# duas vezes (para o estudante repetir), com o que o reconhecedor erra
TRACK_A = said(
    "Lesson one. Listen to the dialogue.",
    "Hei! Jeg heter Håkon. Hva heter du?", "Jeg heter Pamela. Jeg kommer fra England.", "Velkommen til Norge!",
    "Now listen and repeat.",
    "Håkon bor i Oslo.", "Håkon bor i Oslo.", "Han er student.", "Han er student.",
    "Pamela bor i Londen.", "Pamela bor i London.", "Hun er lel.", "Hun er lærer.",
    "Exercise two.",
)  # fmt: skip
TRACK_B = said("Lesson two. Listen to the conversation.", "Hvor bor du? Jeg bor i Bergen.", start=0.0)


def at(words: list[list], text: str) -> float:
    """Início da primeira ocorrência da palavra."""
    return next(w[0] for w in words if w[2] == text)


def test_locate_lines_and_repetitions():
    r = lesson_audio.locate(DIALOG, TRACK_A, "nor")
    assert r["share"] == 1.0 and sorted(r["lines"]) == [0, 1, 2]
    assert r["lines"][0]["start"] == at(TRACK_A, "Hei!") and r["lines"][0]["heard"] == "Hei! Jeg heter Håkon. Hva heter du?"
    assert r["lines"][2]["heard"] == "Velkommen til Norge!"  # sem a narração em volta

    r = lesson_audio.locate(READING, TRACK_A, "nor")
    first = r["lines"][0]
    # a linha dita duas vezes: o trecho tem as duas, e não entra na linha seguinte
    assert first["heard"] == "Håkon bor i Oslo. Håkon bor i Oslo." and r["lines"][1]["heard"] == "Han er student. Han er student."
    assert r["lines"][2]["share"] == 1.0  # "Londen" e depois "London": a ocorrência certa conta
    assert r["lines"][3]["heard"] == "Hun er lel. Hun er lærer."
    assert r["start"] == first["start"] and r["end"] == r["lines"][3]["end"]

    # um texto que não está na gravação; um texto curto demais para ser procurado
    absent = {"title": "x", "lines": [{"text": "Ingenting her stemmer med det vi hører på båndet."}]}
    assert lesson_audio.locate(absent, TRACK_A, "nor") is None
    assert lesson_audio.locate({"title": "x", "lines": [{"text": "Hei du!"}]}, TRACK_A, "nor") is None
    assert lesson_audio.locate(DIALOG, [], "nor") is None

    # o pedaço posto de lado não é usado: sem outra ocorrência, o texto não é achado
    masked = {j for j, w in enumerate(TRACK_A) if w[0] < at(TRACK_A, "Now")}
    assert lesson_audio.locate(DIALOG, TRACK_A, "nor", masked=masked) is None


def test_find_texts_keeps_the_best_text_for_a_passage():
    # o exercício repete falas do diálogo: o mesmo pedaço da gravação fica com o diálogo
    drill = {"title": "Øvelse", "lines": [
        {"text": "Jeg heter Pamela."}, {"text": "Jeg kommer fra England."}, {"text": "Velkommen til Norge!"},
        {"text": "Hva heter du?"},
    ]}  # fmt: skip
    texts = [t | {"key": lesson_audio.text_key(t, False)} for t in (drill, DIALOG, READING)]
    found = lesson_audio.find_texts(texts, [{"key": "A", "words": TRACK_A}, {"key": "B", "words": TRACK_B}], "nor")
    assert sorted(found) == [1, 2] and found[1]["transcript"] == "A"

    # pedaço posto de lado para o diálogo (a escolha do estudante): o exercício pode ficar com ele
    rejected = {texts[1]["key"]: [("A", found[1]["start"], found[1]["end"])]}
    again = lesson_audio.find_texts(texts, [{"key": "A", "words": TRACK_A}], "nor", rejected=rejected)
    assert 1 not in again and 0 in again


@pytest.fixture
def course_audio(lesson, monkeypatch, tmp_path):
    """A lição 1 do fixture `lesson`, com duas faixas (sem ligação com as lições) e um reconhecedor falso."""
    conn, pid, tid = lesson
    mid = conn.execute("SELECT material_id FROM paths WHERE id = ?", (pid,)).fetchone()[0]
    with conn:
        for n, name in ((1, "CD 1.mp3"), (2, "CD 2.mp3")):
            fid = conn.execute(
                "INSERT INTO files (path, dir, name, ext, kind, size, mtime_ns, download, material_id, role, seen_scan) "
                "VALUES (?, 'nor', ?, '.mp3', 'audio', 100, 1, 'complete', ?, 'track', 1)",
                (f"nor/{name}", name, mid),
            ).lastrowid
            conn.execute(
                "INSERT INTO tracks (material_id, file_id, entry, ord, title, num, ext, size) "
                "VALUES (?, ?, NULL, ?, ?, ?, '.mp3', 100)",
                (mid, fid, n, f"Norwegian Step by Step {n}", n),
            )
    by_track = {"CD 1.mp3": TRACK_A, "CD 2.mp3": TRACK_B}
    calls: list[str] = []

    def fake_transcribe(path, lang):
        calls.append(path.name)
        return by_track[path.name], 60.0

    monkeypatch.setattr(speech, "available", lambda: (True, None))
    monkeypatch.setattr(speech, "transcribe_file", fake_transcribe)
    monkeypatch.setattr(speech, "load_model", lambda: None)
    monkeypatch.setattr(speech, "release_model", lambda: None)
    monkeypatch.setattr(speech, "model_name", lambda: "fake")
    monkeypatch.setattr(audio, "index_material", lambda conn, root, mid, force=False: 2)
    monkeypatch.setattr(audio, "page_audio", lambda conn, root, mid, page: None)
    monkeypatch.setattr(
        audio, "track_file",
        lambda conn, root, track_id: Path(conn.execute(
            "SELECT f.name FROM tracks t JOIN files f ON f.id = t.file_id WHERE t.id = ?", (track_id,)
        ).fetchone()[0]),
    )  # fmt: skip
    return conn, pid, tid, tmp_path, calls


def test_prepare_session_audio_and_rejection(course_audio, monkeypatch):
    conn, pid, tid, root, calls = course_audio
    st = lesson_audio.status(conn, root, tid)
    assert (st["available"], st["tracks"], st["prepared"]) == (True, 2, None)

    r = lesson_audio.prepare(conn, root, tid)
    # a lição 1 de 4 deve estar na primeira faixa; achados os dois textos, a segunda nem é transcrita
    assert calls == ["CD 1.mp3"]
    assert (r["texts"], r["found"], r["lines"], r["with_audio"], r["transcribed"], r["linked"]) == (2, 2, 7, 7, 1, False)
    assert lesson_audio.status(conn, root, tid)["prepared"]["with_audio"] == 7

    sessions.start(conn, tid, session_id="d1")
    s = sessions.get_session(conn, "d1")
    a = s["audio"]
    assert sorted(a["lines"]) == ["0:0", "0:1", "0:2", "1:0", "1:1", "1:2", "1:3"]
    assert a["texts"][0]["track"] == "Norwegian Step by Step 1" and a["texts"][0]["start"] == at(TRACK_A, "Hei!")
    assert a["status"]["prepared"] and a["job"] is None and s["dictation"] == []

    # o texto inteiro: do trecho da primeira linha ao fim do da última, na mesma gravação
    monkeypatch.setattr(speech, "segment_file", lambda conn, root, key, start, end: (key, start, end))
    key, start, end = lesson_audio.segment(conn, root, a["texts"][1]["from"], a["texts"][1]["to"])
    assert (start, end) == (a["texts"][1]["start"], a["texts"][1]["end"])
    with pytest.raises(LookupError):
        lesson_audio.segment(conn, root, a["texts"][1]["to"], a["texts"][1]["from"])  # ao contrário
    with pytest.raises(LookupError):
        lesson_audio.segment(conn, root, 99999)

    # "o áudio não é deste texto": some da sessão; a busca seguinte evita aquele pedaço e, sem
    # outro lugar para o diálogo, transcreve a faixa vizinha antes de desistir
    assert lesson_audio.reject_text(conn, a["texts"][0]["from"]) == 3
    assert sorted(sessions.get_session(conn, "d1")["audio"]["lines"]) == ["1:0", "1:1", "1:2", "1:3"]
    r = lesson_audio.prepare(conn, root, tid)
    assert calls == ["CD 1.mp3", "CD 2.mp3"] and (r["found"], r["with_audio"]) == (1, 4)
    assert conn.execute("SELECT COUNT(*) FROM line_clips WHERE topic_id = ? AND rejected = 1", (tid,)).fetchone()[0] == 3
    with pytest.raises(LookupError):
        lesson_audio.reject_text(conn, 99999)

    # outra lição do mesmo percurso, preparada depois: o áudio vem junto
    other = paths.lesson_topic(conn, pid, 2, create=True)
    assert lesson_audio.follows(conn, other) and lesson_audio.follows(conn, tid)
    monkeypatch.setattr(speech, "available", lambda: (False, "sem modelo"))
    assert not lesson_audio.follows(conn, other)


def test_dictation_in_reading_session(course_audio):
    conn, pid, tid, root, calls = course_audio
    lesson_audio.prepare(conn, root, tid)
    sessions.start(conn, tid, session_id="d2")

    out = lesson_audio.dictate(conn, "d2", 0, 0, "hei jeg heter Hakon hva du")
    r = out["result"]
    # acento esquecido: quase; palavra que faltou: faltou; a caixa e a pontuação não contam
    assert [t["status"] for t in r["tokens"]] == ["ok", "ok", "ok", "near", "ok", "missed", "ok"]
    assert r["tokens"][3]["heard"] == "Hakon" and not r["right"] and (r["ok"], r["near"], r["total"]) == (5, 1, 7)
    r = lesson_audio.dictate(conn, "d2", 0, 0, "Hei, jeg heter Håkon. Hva heter du")["result"]
    assert r["right"] and r["tries"] == 2
    lesson_audio.dictate(conn, "d2", 1, 3, "Hun er lerer")
    done = sessions.get_session(conn, "d2")["dictation"]
    assert [(d["text"], d["line"], d["tries"], d["right"]) for d in done] == [(0, 0, 2, True), (1, 3, 1, False)]

    for args in ((0, 99, "x"), (5, 0, "x"), (0, 0, "  ")):
        with pytest.raises(ValueError):
            lesson_audio.dictate(conn, "d2", *args)

    # memória: prática de escuta com auxílio, nunca domínio; no perfil, a escuta
    rows = conn.execute("SELECT exercise, correct, mode FROM attempts WHERE topic_id = ? ORDER BY id", (tid,)).fetchall()
    assert [tuple(x) for x in rows] == [("dictation", 0, "reading"), ("dictation", 1, "reading"), ("dictation", 0, "reading")]
    m = memory.topic_memory(conn, tid)
    assert m["state"] == "aided" and m["sessions"][0]["dictated"] == 3 and m["sessions"][0]["hypotheses"] == []
    sk = {x["key"]: x for x in profile.skills(conn, "nor")}["listening"]
    assert (sk["hypotheses"], sk["recognized"], sk["answers"]) == (3, 1, 0)

    # só ditado: a sessão não é descartada, e o balanço recebe as palavras que escaparam
    assert sessions.request_close(conn, "d2") == "closing"
    llm = FakeJson(READ_BALANCE | {"introduced": []})
    asyncio.run(closing.summarize(conn, "d2", llm=llm, model_label="fake/json"))
    user = llm.calls[0]["user"]
    assert "Ditado (o estudante ouviu" in user
    assert "- texto 2, linha 4: 2 de 3 palavras certas; quase: lærer. (escreveu lerer)" in user
    assert "- texto 1, linha 1: 7 de 7 palavras certas (2 tentativas)" in user
    s = sessions.get_session(conn, "d2")
    assert s["status"] == "closed" and len(s["dictation"]) == 2
    with pytest.raises(sessions.NotActive):
        lesson_audio.dictate(conn, "d2", 0, 0, "Hei")


def test_dictation_needs_a_clip(course_audio):
    conn, pid, tid, root, calls = course_audio
    sessions.start(conn, tid, session_id="d3")  # áudio ainda não preparado
    with pytest.raises(ValueError, match="trecho"):
        lesson_audio.dictate(conn, "d3", 0, 0, "Hei")
    assert sessions.request_close(conn, "d3") == "discarded"


def test_api_lesson_audio(api_env, monkeypatch):
    from atlas.api import app
    from atlas.learn import lessons
    from tests.test_paths import FakeLessonModel, insert_course

    conn = connect(api_env.db_path)
    pid = paths.create_path(conn, insert_course(conn))
    tid = paths.lesson_topic(conn, pid, 1, create=True)
    sid = None
    raw = conn.execute(
        "INSERT INTO topics (lang, request, title, status, created_at, updated_at) VALUES ('nor', 'x', 'X', 'ready', '', '')"
    )
    plain = raw.lastrowid
    conn.commit()
    client = TestClient(app)

    monkeypatch.setattr(speech, "available", lambda: (False, "sem faster-whisper"))
    assert client.post(f"/api/topics/{tid}/lesson-audio").status_code == 503
    monkeypatch.setattr(speech, "available", lambda: (True, None))
    assert client.post(f"/api/topics/{tid}/lesson-audio").status_code == 400  # lição ainda não preparada
    assert client.post(f"/api/topics/{plain}/lesson-audio").status_code == 400  # não é lição
    assert client.post("/api/topics/99999/lesson-audio").status_code == 404

    lessons.build_lesson(conn, tid, llm=FakeLessonModel(), model_label="fake/json")
    sid = sessions.start(conn, tid)["id"]
    conn.close()
    s = client.get(f"/api/sessions/{sid}").json()
    assert s["audio"]["lines"] == {} and s["audio"]["status"]["tracks"] == 0 and s["dictation"] == []
    r = client.post(f"/api/sessions/{sid}/dictation", json={"text": 0, "line": 0, "answer": "Hei"})
    assert r.status_code == 400 and "trecho" in r.json()["detail"]
    assert client.post("/api/sessions/nada/dictation", json={"answer": "Hei"}).status_code == 404
    assert client.get("/api/line-clips/99999").status_code == 404
    assert client.post("/api/line-clips/99999/reject").status_code == 404
