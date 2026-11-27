from pathlib import Path

from atlas.catalog import queries
from atlas.catalog.scan import scan_library

from .conftest import make_pdf


def _by_title(conn, title: str) -> list[dict]:
    return [dict(r) for r in conn.execute("SELECT * FROM materials WHERE title = ?", (title,))]


def _one(conn, title: str) -> dict:
    rows = _by_title(conn, title)
    assert len(rows) == 1, rows
    return rows[0]


def test_scan_builds_materials(conn, library: Path):
    result = scan_library(conn, library, workers=1)
    assert result["files"] == 13  # o .BUP fica de fora

    egyptian = _one(conn, "Egyptian Arabic Course")
    assert egyptian["lang"] == "ara" and egyptian["variety"] == "Egípcio"
    assert egyptian["status"] == "ready" and egyptian["text_layer"] == "text"
    assert egyptian["pages"] == 8 and egyptian["toc_entries"] == 2
    assert egyptian["doc_title"] == "Test Book"
    assert egyptian["has_audio"] == 1 and egyptian["file_count"] == 2

    grammar = _one(conn, "A Reference Grammar")
    assert grammar["status"] == "needs_ocr" and grammar["category"] == "gramatica"

    lexicon = _one(conn, "Arabic Lexicon")
    assert lexicon["status"] == "downloading" and lexicon["download"] == "empty"

    norwegian = _by_title(conn, "Norwegian Step by Step")
    assert len(norwegian) == 2
    original = next(m for m in norwegian if m["duplicate_of"] is None)
    copy = next(m for m in norwegian if m["duplicate_of"] is not None)
    assert copy["duplicate_of"] == original["id"]
    assert original["file_count"] == 3 and original["has_audio"] == 1  # pdf + CD 1 + CD 2

    folge = _one(conn, "Folge 01")
    assert folge["kind"] == "audio" and folge["download"] == "partial"
    assert folge["status"] == "downloading" and folge["lang"] == "deu"
    assert folge["category"] == "leitura"

    serbian = _one(conn, "Српски за почетнике 1 Serbian for Beginners")
    files = queries.get_material(conn, serbian["id"])["files"]
    assert [(f["ext"], f["role"]) for f in files] == [(".pdf", "primary"), (".djvu", "alternate")]

    # a capa avulsa é registrada, mas não vira material
    cover = conn.execute("SELECT material_id FROM files WHERE name = 'cover-01.jpg'").fetchone()
    assert cover["material_id"] is None


def test_rescan_is_incremental_and_ids_are_stable(conn, library: Path):
    scan_library(conn, library, workers=1)
    ids = {r["key"]: r["id"] for r in conn.execute("SELECT key, id FROM materials")}

    again = scan_library(conn, library, workers=1)
    assert again["probed"] == 0 and again["analyzed"] == 0
    assert {r["key"]: r["id"] for r in conn.execute("SELECT key, id FROM materials")} == ids

    # o download do dicionário terminou
    make_pdf(library / "Arabic Collection" / "Dictionaries" / "Arabic Lexicon.pdf")
    third = scan_library(conn, library, workers=1)
    assert third["probed"] == 1 and third["analyzed"] == 1
    lexicon = _one(conn, "Arabic Lexicon")
    assert lexicon["status"] == "ready" and lexicon["id"] == ids[lexicon["key"]]

    # arquivo removido → material some
    (library / "Arabic Collection" / "Grammar" / "A Reference Grammar.pdf").unlink()
    scan_library(conn, library, workers=1)
    assert _by_title(conn, "A Reference Grammar") == []


def test_queries(conn, library: Path):
    scan_library(conn, library, workers=1)

    s = queries.summary(conn)
    assert [lang["code"] for lang in s["languages"][:2]] == ["ara", "nor"]  # piloto primeiro
    assert s["totals"]["duplicates"] == 1

    ara = queries.list_materials(conn, lang="ara")
    assert ara["total"] == 3
    assert [m["status"] for m in ara["items"]] == ["ready", "needs_ocr", "downloading"]
    assert ara["facets"]["category"] == {"curso": 1, "gramatica": 1, "dicionario": 1}
    assert ara["items"][0]["language"]["dir"] == "rtl"

    assert queries.list_materials(conn, q="egyptian")["total"] == 1
    assert queries.list_materials(conn, q="norwegian")["total"] == 1
    assert queries.list_materials(conn, q="norwegian", include_duplicates=True)["total"] == 2
    assert queries.list_materials(conn, status="needs_ocr")["total"] == 1
    assert queries.get_material(conn, 99999) is None
