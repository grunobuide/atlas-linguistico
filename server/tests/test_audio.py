from __future__ import annotations

import zipfile
from pathlib import Path

import pymupdf
import pytest

from atlas.catalog.scan import scan_library
from atlas.content import audio
from atlas.content.extract import extract_materials

PAGES = [
    "Contents\nUnit 1 Greetings 3\nUnit 2 Numbers 9\nUnit 3 Family 12",  # sumário: não conta
    "Unit 1\nGreetings. Hilsener og høflighet.",
    "Dialogue. Listen: CD 1, Track 2. God morgen!",
    "Unit 7 0\nCabeçalho lido errado pelo OCR: a sequência mantém a unidade 1.",
    "Unit 2\nNumbers. En, to, tre.",
    "Unit 2\nMore numbers.",
    "Unit 3\nFamily. Mor og far.",
    "Unit 3\nFamily words.",
]


def _pdf(path: Path, texts: list[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    doc = pymupdf.open()
    for t in texts:
        doc.new_page().insert_textbox(pymupdf.Rect(50, 50, 550, 800), t)
    doc.save(path)
    doc.close()


@pytest.fixture
def course(tmp_path: Path, conn):
    root = tmp_path / "Isogloss"
    d = root / "Norwegian Collection" / "Audio Courses"
    _pdf(d / "05 Teach Course.pdf", PAGES)
    with zipfile.ZipFile(d / "05 Teach Course Audio.zip", "w") as z:
        z.writestr("Teach Course Audio/CD1/01 Introduction.mp3", b"ID3" + b"\x01" * 4000)
        z.writestr("Teach Course Audio/CD1/02 Unit 1 Dialogue.mp3", b"ID3" + b"\x02" * 4000)
        z.writestr("Teach Course Audio/CD1/03 Unit 2 Numbers.mp3", b"ID3" + b"\x03" * 4000)
        z.writestr("Teach Course Audio/CD1/cover.jpg", b"\xff\xd8" * 10)
    k = root / "Norwegian Collection" / "Folk Music"
    k.mkdir(parents=True)
    (k / "01 Vise.mp3").write_bytes(b"ID3" + b"\x05" * 3000)
    (k / "02 Slått.mp3").write_bytes(b"ID3" + b"\x06" * 3000)
    scan_library(conn, root, workers=1)
    extract_materials(conn, root, langs=["nor"], workers=1)
    book = conn.execute("SELECT id FROM materials WHERE title LIKE '%Teach Course%'").fetchone()[0]
    folk = conn.execute("SELECT id FROM materials WHERE kind = 'audio'").fetchone()[0]
    return conn, root, book, folk


def test_parse_track_names():
    p = audio.parse_entry
    assert p("CD1/02-1-letters.mp3") == {"disc": 1, "num": 2, "lesson": 1, "title": "letters", "ext": ".mp3"}
    assert p("001_L1_Matrix_Dial.mp3")["lesson"] == 1
    assert p("02_Lesson01Vocabulary.mp3")["num"] == 2 and p("02_Lesson01Vocabulary.mp3")["lesson"] == 1
    assert p("Lesson01Listen1.mp3")["num"] is None  # o número é da lição
    assert p("Unit 4 What time is it.mp3")["lesson"] == 4
    v = p("Arabic Vocabulary CD2/Arabic Vocabulary CD2-07.mp3")
    assert (v["disc"], v["num"]) == (2, 7)
    assert p("Elev-CD (ape)/Track01.ape")["ext"] == ".ape" and p("Elev-CD (ape)/Track01.ape")["disc"] is None


def test_finish_tracks_numbers_and_titles():
    def t(entry):
        return {"entry": entry, "path": "x.rar", **audio.parse_entry(entry)}

    tracks = audio.finish_tracks([
        t("Disc 1/Food 2-Jane Doe & John Roe.mp3"),
        t("Disc 1/Basic Requests 1-Jane Doe & John Roe.mp3"),
        t("Disc 1/Basic Requests 2-Jane Doe & John Roe.mp3"),
    ])  # fmt: skip
    assert [x["title"] for x in tracks] == ["Basic Requests 1", "Basic Requests 2", "Food 2"]
    assert [x["num"] for x in tracks] == [1, 2, 3]  # sem número no nome: a posição no disco


def test_lesson_numbers_from_headings():
    assert audio._lesson_number("ONE: HEADS OF STATE") == 1
    assert audio._lesson_number("O N E") == 1
    assert audio._lesson_number("twenty-one") == 21
    assert audio._heading_candidates("7 0") == [70, 10, 7, 1]  # "Unit 7 0" do OCR = Unit 10
    assert audio._heading_candidates("3 45") == [345, 3]


def test_index_and_link_pages(course):
    conn, root, book, folk = course
    tracks = audio.material_tracks(conn, root, book)
    if not audio.bsdtar():
        pytest.skip("sem bsdtar para ler .zip")
    assert [t["title"] for t in tracks] == ["Introduction", "Unit 1 Dialogue", "Unit 2 Numbers"]
    assert [(t["disc"], t["num"], t["lesson"]) for t in tracks] == [(1, 1, None), (1, 2, 1), (1, 3, 2)]

    lessons = audio.page_lessons(conn, book)
    assert lessons.get(1) is None and lessons[2] == 1 and lessons[4] == 1 and lessons[5] == 2

    a = audio.page_audio(conn, root, book, 3)  # a página cita a faixa
    assert a["basis"] == "page" and a["ref"] == "CD 1, faixa 2" and [t["title"] for t in a["tracks"]] == ["Unit 1 Dialogue"]
    a = audio.page_audio(conn, root, book, 6)  # pela lição
    assert a["basis"] == "lesson" and a["lesson"] == 2 and [t["title"] for t in a["tracks"]] == ["Unit 2 Numbers"]
    a = audio.page_audio(conn, root, book, 7)  # lição 3 sem faixa
    assert a == {"basis": "book", "tracks": [], "total": 3}

    # índice guardado: não relista se nada mudou
    assert audio.index_material(conn, root, book) == 3
    assert tuple(conn.execute("SELECT tracks, error FROM audio_sources").fetchone()) == (3, None)

    items = [{"source": {"material_id": book, "page": 6}}, {"source": {"material_id": book, "page": 7}}]
    audio.attach(conn, root, items)
    assert items[0]["audio"]["lesson"] == 2 and "audio" not in items[1]

    assert [t["title"] for t in audio.material_tracks(conn, root, folk)] == ["Vise", "Slått"]


def test_track_file_extracts_once(course, tmp_path, monkeypatch):
    conn, root, book, folk = course
    if not audio.bsdtar():
        pytest.skip("sem bsdtar para ler .zip")
    monkeypatch.setattr(audio, "cache_dir", lambda: tmp_path / "cache")
    [t1] = [t for t in audio.material_tracks(conn, root, book) if t["lesson"] == 1]
    path = audio.track_file(conn, root, t1["id"])
    assert path.parent == tmp_path / "cache" and path.read_bytes() == b"ID3" + b"\x02" * 4000
    assert audio.track_file(conn, root, t1["id"]) == path  # do cache
    loose = audio.material_tracks(conn, root, folk)[0]
    assert audio.track_file(conn, root, loose["id"]).parent == root / "Norwegian Collection" / "Folk Music"
    with pytest.raises(LookupError):
        audio.track_file(conn, root, 99999)


def test_audio_api(course, tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from atlas import config
    from atlas.api import app

    conn, root, book, folk = course
    if not audio.bsdtar():
        pytest.skip("sem bsdtar para ler .zip")
    db_path = conn.execute("PRAGMA database_list").fetchone()[2]
    monkeypatch.setenv("ATLAS_LIBRARY_ROOT", str(root))
    monkeypatch.setenv("ATLAS_DB_PATH", db_path)
    config.get_settings.cache_clear()
    try:
        c = TestClient(app)
        a = c.get(f"/api/catalog/materials/{book}/audio").json()
        assert len(a["tracks"]) == 3 and a["lessons"] == 2 and a["errors"] == []
        page = c.get(f"/api/catalog/materials/{book}/pages/3").json()
        assert page["audio"]["basis"] == "page"
        tid = page["audio"]["tracks"][0]["id"]
        r = c.get(f"/api/audio/{tid}", headers={"Range": "bytes=0-2"})
        assert r.status_code == 206 and r.content == b"ID3" and r.headers["content-type"] == "audio/mpeg"
        assert c.get("/api/audio/99999").status_code == 404
    finally:
        config.get_settings.cache_clear()
