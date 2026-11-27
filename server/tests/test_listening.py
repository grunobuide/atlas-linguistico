from __future__ import annotations

import json
import shutil
import subprocess
import time

import pytest

from atlas.content import audio, speech
from atlas.learn import exercises, listening

from .test_audio import course  # noqa: F401  (fixture: livro norueguês com faixas num .zip)


def w(start, word, prob=0.9, dur=0.4):
    return [start, round(start + dur, 2), word, prob]


def test_find_form_arabic_is_strict_for_short_forms():
    words = [w(0.0, "هذه"), w(0.5, "الكتب", 0.8), w(1.0, "جديدة"), w(3.0, "كتاب"), w(4.0, "كُتُب", 0.2)]
    hits = speech.find_form(words, "كُتُب", "ara")
    # com artigo (al-kutub) conta; o singular kitāb não (uma letra a mais em forma curta);
    # e a ocorrência com confiança baixa fica de fora
    assert [(h["start"], h["heard"]) for h in hits] == [(0.5, "الكتب")]
    assert speech.find_form(words, "كتاب", "ara")[0]["start"] == 3.0
    assert speech.match_key("مَدْرَسَةٌ", "ara") == speech.match_key("مدرسه", "ara")
    two = speech.find_form([w(0.0, "نسوان"), w(2.0, "نساء")], "نسوان، نساء", "ara")  # duas formas no livro
    assert sorted(h["heard"] for h in two) == ["نساء", "نسوان"]


def test_find_form_phrase_across_words_and_tolerance():
    words = [w(0.0, "Hei,"), w(0.5, "god"), w(0.9, "morgen!"), w(2.0, "Takk"), w(5.0, "God"), w(5.4, "morgon")]
    hits = speech.find_form(words, "God morgen", "nor")
    assert [h["start"] for h in hits] == [0.5, 5.0]  # a exata primeiro; "morgon": 1 letra em 9
    assert hits[0]["end"] == 1.3 and hits[0]["heard"] == "god morgen!" and hits[0]["score"] == 1.0
    assert speech.find_form(words, "tusen takk", "nor") == []
    assert speech.find_form(words, "x", "nor") == []


SPOKEN = {  # conteúdo falso de cada faixa do .zip → palavras "reconhecidas"
    b"\x01": [w(0.2, "Velkommen"), w(1.0, "til"), w(1.4, "kurset.")],
    b"\x02": [w(0.5, "God"), w(0.9, "morgen!"), w(2.0, "Hvordan"), w(2.5, "går"), w(2.8, "det?")],
    b"\x03": [w(0.3, "En,"), w(1.0, "to,"), w(1.8, "tre.")],
    b"\x05": [w(0.5, "Fire"), w(1.2, "fine"), w(2.0, "jenter")],  # outro material (música folclórica)
    b"\x06": [],
}


def _fake_transcribe(calls):
    def run(path, lang):
        calls.append(lang)
        return SPOKEN[path.read_bytes()[3:4]], 4.0

    return run


def _topic(conn, book):
    rows = [  # (página, forma): p. 3 cita a faixa 2; p. 6 é da lição 2; p. 7 (lição 3) não tem faixa
        (3, "God morgen!"), (6, "tre"), (7, "velkommen"), (6, "fire"),
    ]  # fmt: skip
    with conn:
        tid = conn.execute(
            "INSERT INTO topics (lang, request, title, status, created_at, updated_at) "
            "VALUES ('nor', 'hilsener', 'Hilsener', 'ready', '', '')"
        ).lastrowid
        ids = [
            conn.execute(
                "INSERT INTO units (topic_id, material_id, page, text, translit, label, related, gloss, "
                "translation, note, features, evidence, hidden, created_at) "
                "VALUES (?, ?, ?, ?, '', 'forma', NULL, '', ?, '', '{}', 'text', 0, '')",
                (tid, book, page, text, f"tradução {i}"),
            ).lastrowid
            for i, (page, text) in enumerate(rows)
        ]
    return tid, ids


@pytest.fixture
def listening_env(course, tmp_path, monkeypatch):  # noqa: F811
    conn, root, book, folk = course
    if not audio.bsdtar():
        pytest.skip("sem bsdtar para ler .zip")
    monkeypatch.setattr(audio, "cache_dir", lambda: tmp_path / "cache")
    monkeypatch.setattr(speech, "available", lambda: (True, None))
    calls: list[str] = []
    monkeypatch.setattr(speech, "transcribe_file", _fake_transcribe(calls))
    monkeypatch.setattr(speech, "model_name", lambda: "fake")
    monkeypatch.setattr(speech, "load_model", lambda: None)
    tid, ids = _topic(conn, book)
    return conn, root, tid, ids, calls


def test_prepare_finds_clips_and_listen_exercise(listening_env):
    conn, root, tid, (morgen, tre, velkommen, fire), calls = listening_env
    st = listening.status(conn, root, tid)
    assert (st["units"], st["with_audio"], st["tracks"], st["transcribed"], st["searched"]) == (4, 4, 3, 0, False)

    r = listening.prepare(conn, root, tid)
    assert r == {"transcribed": 3, "errors": 0, "units": 4, "with_clip": 3}
    assert calls == ["nor"] * 3
    assert listening.prepare(conn, root, tid)["transcribed"] == 0  # já transcritas: não repete
    st = listening.status(conn, root, tid)
    assert (st["transcribed"], st["with_clip"], st["searched"], st["new_units"]) == (3, 3, True, 0)

    clips = listening.best_clips(conn, [morgen, tre, velkommen, fire])
    assert clips[morgen]["linked"] and clips[morgen]["track"] == "Unit 1 Dialogue" and clips[morgen]["start"] == 0.5
    assert clips[tre]["linked"] and clips[tre]["track"] == "Unit 2 Numbers"
    assert not clips[velkommen]["linked"] and clips[velkommen]["track"] == "Introduction"
    assert fire not in clips

    # sobrevive à reindexação das faixas (ids novos, mesmo arquivo)
    book = conn.execute("SELECT material_id FROM units WHERE id = ?", (morgen,)).fetchone()[0]
    audio.index_material(conn, root, book, force=True)
    assert listening.best_clips(conn, [morgen])[morgen]["start"] == 0.5

    items = exercises.build_practice(conn, tid, n=12, seed=1)
    listen = [e for e in items if e["kind"] == "listen"]
    assert {e["unit_id"] for e in listen} == {morgen, tre, velkommen}
    assert listen[0]["shown"]["text"] is None and listen[0]["clip"]["id"]

    res = exercises.check_answer(conn, tid, unit_id=morgen, exercise="listen", key=None, answer="god morgon", try_n=1)
    assert not res["correct"] and not res["reveal"] and res["hint"]  # primeiro erro: pista
    res = exercises.check_answer(conn, tid, unit_id=morgen, exercise="listen", key=None, answer="God morgen", try_n=2)
    assert res["correct"] and res["expected"]["text"] == "God morgen!"
    grades = [r[0] for r in conn.execute("SELECT grade FROM attempts WHERE exercise = 'listen' ORDER BY id")]
    assert grades == [None, 2]  # acerto com pista = difícil (Hard)

    # "o trecho não tem essa forma": some da prática; prepare de novo não o traz de volta
    out = listening.set_rejected(conn, clips[tre]["id"], True)
    assert out["rejected"] and out["next"] is None
    listening.prepare(conn, root, tid)
    assert tre not in listening.best_clips(conn, [tre])
    assert listening.set_rejected(conn, 99999, True) is None

    # sem trecho no livro: vale a gravação de outro material da mesma língua, já transcrita
    folk = conn.execute("SELECT id, title FROM materials WHERE kind = 'audio'").fetchone()
    audio.index_material(conn, root, folk["id"])
    for r in audio.track_rows(conn, "t.material_id = ?", (folk["id"],)):
        speech.transcribe_track(conn, root, r, "nor")
    listening.prepare(conn, root, tid)
    c = listening.best_clips(conn, [fire])[fire]
    assert not c["linked"] and c["book"] == folk["title"] and c["heard"] == "Fire"


def test_listen_accepts_arabic_article(conn):
    with conn:
        tid = conn.execute(
            "INSERT INTO topics (lang, request, title, status, created_at, updated_at) "
            "VALUES ('ara', 'plural', 'Plural', 'ready', '', '')"
        ).lastrowid
        uid = conn.execute(
            "INSERT INTO units (topic_id, material_id, page, text, translit, label, related, gloss, "
            "translation, note, features, evidence, hidden, created_at) "
            "VALUES (?, NULL, 1, 'كُتُب', 'kutub', 'plural', ?, '', 'livros', '', '{}', 'text', 0, '')",
            (tid, json.dumps({"label": "singular", "text": "كتاب", "translit": "kitāb"})),
        ).lastrowid
    for answer in ("الكتب", "al-kutub", "kutub", "هذه الكتب الجديدة"):
        r = exercises.check_answer(conn, tid, unit_id=uid, exercise="listen", key=None, answer=answer)
        assert r["correct"], answer
    r = exercises.check_answer(conn, tid, unit_id=uid, exercise="transform", key=None, answer="الكتب")
    assert not r["correct"]  # no transform, o artigo não é a forma pedida
    two = {"text": "نسوان، نساء", "translit": "niswān, nisāʾ"}
    assert exercises.form_matches("نساء", two, "ara") and exercises.form_matches("niswan", two, "ara")
    assert not exercises.form_matches("نسوان نساء x", two, "ara")


def test_clip_file_cuts_once(listening_env, tmp_path, monkeypatch):
    conn, root, tid, (morgen, *_), calls = listening_env
    tool = audio.ffmpeg()
    if not tool:
        pytest.skip("sem ffmpeg")
    listening.prepare(conn, root, tid)
    tone = tmp_path / "tone.wav"
    subprocess.run([tool, "-y", "-v", "error", "-f", "lavfi", "-i", "sine=frequency=440:duration=4", str(tone)],
                   check=True)  # fmt: skip
    monkeypatch.setattr(audio, "track_file", lambda c, r, track_id: tone)
    clip = listening.best_clips(conn, [morgen])[morgen]
    samples = speech.decode(tone)  # mono 16 kHz para o modelo
    assert abs(len(samples) / speech.SAMPLE_RATE - 4.0) < 0.05 and 0.1 < abs(samples).max() <= 1.0
    with pytest.raises(speech.DecodeError):
        speech.decode(tmp_path / "nada.wav")
    out = speech.clip_file(conn, root, clip["id"])
    assert out.parent == tmp_path / "cache" / "clips" and out.stat().st_size > 1000
    mtime = out.stat().st_mtime_ns
    assert speech.clip_file(conn, root, clip["id"]).stat().st_mtime_ns == mtime  # do cache
    with pytest.raises(LookupError):
        speech.clip_file(conn, root, 99999)


def test_listening_api(listening_env, monkeypatch):
    from fastapi.testclient import TestClient

    from atlas import config
    from atlas.api import app

    conn, root, tid, (morgen, *_), calls = listening_env
    monkeypatch.setenv("ATLAS_LIBRARY_ROOT", str(root))
    monkeypatch.setenv("ATLAS_DB_PATH", conn.execute("PRAGMA database_list").fetchone()[2])
    config.get_settings.cache_clear()
    try:
        c = TestClient(app)
        st = c.get(f"/api/topics/{tid}/listening").json()
        assert st["available"] and st["tracks"] == 3 and st["job"] is None
        assert c.post(f"/api/topics/{tid}/listening").status_code == 202
        t0 = time.monotonic()
        while (st := c.get(f"/api/topics/{tid}/listening").json())["job"]["running"]:
            assert time.monotonic() - t0 < 30
            time.sleep(0.05)
        assert st["job"]["result"]["with_clip"] == 3 and st["with_clip"] == 3
        units = {u["id"]: u for u in c.get(f"/api/topics/{tid}").json()["units"]}
        clip = units[morgen]["clip"]
        assert clip["heard"] == "God morgen!"
        r = c.patch(f"/api/clips/{clip['id']}", json={"rejected": True}).json()
        assert r["rejected"] and r["next"] is None
        assert "clip" not in {u["id"]: u for u in c.get(f"/api/topics/{tid}").json()["units"]}[morgen]
        assert c.patch("/api/clips/99999", json={"rejected": True}).status_code == 404
        assert c.get("/api/clips/99999").status_code == 404
    finally:
        config.get_settings.cache_clear()


@pytest.mark.skipif(shutil.which("nvidia-smi") is None, reason="sem GPU")
def test_cuda_libraries_are_found():
    assert speech._cuda_dirs(), "pacotes nvidia-cublas-cu12/nvidia-cudnn-cu12 ausentes"


def test_speech_regions_split_on_pauses():
    import numpy as np

    sr = speech.SAMPLE_RATE
    t = np.arange(int(sr * 0.6)) / sr
    word = 0.3 * np.sin(2 * np.pi * 220 * t).astype(np.float32)
    rnd = np.random.default_rng(0)
    gap = lambda s: (0.0005 * rnd.standard_normal(int(sr * s))).astype(np.float32)  # noqa: E731
    # fala · pausa curta (mesma fala) · pausa longa · fala · estalo curto demais
    x = np.concatenate([gap(1.0), word, gap(0.2), word, gap(1.5), word, gap(1.0), word[:800], gap(1.0)])
    regions = speech.speech_regions(x)
    assert len(regions) == 2
    (a0, a1), (b0, b1) = regions
    assert abs(a0 - 0.85) < 0.05 and abs(a1 - 2.6) < 0.05 and abs(b0 - 3.75) < 0.05 and abs(b1 - 4.7) < 0.05
    assert speech.speech_regions(gap(2.0)) == []  # só ruído de fundo
    assert speech._HALLUCINATION.search(" ترجمة نانسي قنقر") and not speech._HALLUCINATION.search("قلم أقلام")
