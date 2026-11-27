from __future__ import annotations

import time
from pathlib import Path

import pymupdf
import pytest
from fastapi.testclient import TestClient

from atlas.catalog.scan import scan_library
from atlas.content import ocr
from atlas.content.extract import extract_materials
from atlas.content.search import get_page, get_sections, parse_query, search_pages
from atlas.content.text import clean_page_text, make_snippet, script_coverage, search_form

# ---------------------------------------------------------------- texto


def test_clean_fixes_presentation_forms_and_mark_order():
    # PDF que emite a vogal antes da letra, em formas de apresentação: َﻗْﺪ َﻧْﻜُﺘُﺐ
    text = clean_page_text("َﻗْﺪ َﻧْﻜُﺘُﺐ")
    assert text == "قَدْ نَكْتُبُ"


def test_clean_keeps_logical_order_and_ipa():
    assert clean_page_text("قَدْ نَكْتُبُ") == "قَدْ نَكْتُبُ"
    assert clean_page_text("[pʰa] ﬁnal\x01\n\n\n\nnext  \nline") == "[pʰa] final\n\nnext\nline"


def test_search_form_strips_vowels_and_unifies_alef():
    assert search_form("إِلَيْهِمْ  أَخْ\nـبار") == "اليهم اخ بار"


def test_script_coverage():
    assert script_coverage(["abc كتب"], "Arab") == 0.5
    assert script_coverage(["abc"], "Latn") is None


def test_snippet_marks_hits_ignoring_case_and_diacritics():
    seg = make_snippet("Det er en Café på hjørnet.", ["cafe", "pa"])
    hits = [s["text"] for s in seg if s["hit"]]
    assert hits == ["Café", "på"]
    assert "".join(s["text"] for s in seg) == "Det er en Café på hjørnet."


def test_snippet_window_and_ellipsis():
    text = "x " * 300 + "alvo" + " y" * 300
    seg = make_snippet(text, ["alvo"], width=80)
    assert seg[0]["text"] == "…" and seg[-1]["text"] == "…"
    assert any(s["hit"] and s["text"] == "alvo" for s in seg)


def test_parse_query():
    assert parse_query('ergative "broken  plural" (كَتَبَ),') == ["ergative", "broken plural", "كتب"]


# ---------------------------------------------------------------- extração e busca


@pytest.fixture
def extracted(conn, library: Path):
    scan_library(conn, library, workers=1)
    result = extract_materials(conn, library, langs=["ara", "nor"], workers=1)
    return result


def _material(conn, title_part: str) -> int:
    return conn.execute(
        "SELECT id FROM materials WHERE title LIKE ? AND duplicate_of IS NULL", (f"%{title_part}%",)
    ).fetchone()[0]


def test_extract_pilot_materials(conn, library, extracted):
    # Egyptian Arabic + Norwegian Step by Step (a cópia é duplicata; o escaneado não entra)
    assert extracted == {"materials": 2, "pages": 16, "errors": 0}
    mid = _material(conn, "Egyptian Arabic")
    m = conn.execute("SELECT status, text_pages, script_coverage FROM materials WHERE id = ?", (mid,)).fetchone()
    assert m["status"] == "extracted" and m["text_pages"] == 8
    assert m["script_coverage"] == 0  # o PDF de teste não tem escrita árabe
    assert [s["title"] for s in get_sections(conn, mid)] == ["Lesson 1", "Lesson 2"]
    assert get_sections(conn, mid)[0]["page_end"] == 2
    # segunda rodada não refaz nada
    assert extract_materials(conn, library, langs=["ara", "nor"], workers=1)["materials"] == 0


def test_search_pages_and_page_view(conn, extracted):
    r = search_pages(conn, "ergative suffix", lang="nor")
    assert r["total"] == 8
    assert {m["title"] for m in r["materials"]} == {"Norwegian Step by Step"}
    assert any(s["hit"] for s in r["items"][0]["snippet"])
    assert search_pages(conn, "ab")["error"]

    mid = _material(conn, "Egyptian Arabic")
    p = get_page(conn, mid, 3)
    assert p["text"].startswith("Page 3.") and p["section"] == "Lesson 2"
    assert p["prev"] == 2 and p["next"] == 4


def test_rescan_with_changed_file_drops_extracted_pages(conn, library, extracted):
    mid = _material(conn, "Egyptian Arabic")
    from tests.conftest import make_pdf

    make_pdf(library / "Arabic Collection" / "Egyptian Dialect" / "Egyptian Arabic Course.pdf", pages=5)
    scan_library(conn, library, workers=1)
    m = conn.execute("SELECT status, extracted_fingerprint FROM materials WHERE id = ?", (mid,)).fetchone()
    assert m["status"] == "ready" and m["extracted_fingerprint"] is None
    assert conn.execute("SELECT COUNT(*) FROM pages WHERE material_id = ?", (mid,)).fetchone()[0] == 0


# ---------------------------------------------------------------- OCR


def test_ocr_page_stores_text_and_survives_reextraction(conn, library, extracted, monkeypatch):
    monkeypatch.setattr(ocr, "transcribe", lambda png, **kw: "```\nهَذَا كِتَابٌ\nThis is a book.\n```")
    scanned = _material(conn, "Reference Grammar")
    path = library / conn.execute(
        "SELECT path FROM files WHERE material_id = ? AND role = 'primary'", (scanned,)
    ).fetchone()[0]

    ocr.ocr_page(conn, path, scanned, 2, ollama_url="http://x", model="vision")
    p = get_page(conn, scanned, 2)
    assert p["text"] == "هَذَا كِتَابٌ\nThis is a book." and p["source"] == "ocr"
    assert search_pages(conn, "كتاب")["items"][0]["material_id"] == scanned
    m = conn.execute("SELECT status, text_pages, script_coverage FROM materials WHERE id = ?", (scanned,)).fetchone()
    assert m["status"] == "needs_ocr" and m["text_pages"] == 1 and m["script_coverage"] > 0

    # extrair o escaneado (sumário/rótulos) mantém a página transcrita
    extract_materials(conn, library, material_ids=[scanned], workers=1)
    assert get_page(conn, scanned, 2)["source"] == "ocr"
    assert get_page(conn, scanned, 1)["source"] == "none"


def test_render_page_png(library):
    path = library / "Norwegian Collection" / "03 Norwegian Step by Step.pdf"
    png, label = ocr.render_page(path, 1, long_side=400)
    assert png[:8] == b"\x89PNG\r\n\x1a\n"
    pix = pymupdf.Pixmap(png)
    assert max(pix.width, pix.height) == pytest.approx(400, abs=2)
    with pytest.raises(IndexError):
        ocr.render_page(path, 99)


# ---------------------------------------------------------------- API


def test_api_extract_search_and_pages(api_env, monkeypatch):
    from atlas.api import app

    client = TestClient(app)
    assert client.post("/api/catalog/scan").status_code == 202
    _wait(client, "/api/catalog/scan")
    assert client.post("/api/content/extract", json={}).status_code == 400
    assert client.post("/api/content/extract", json={"langs": ["nor"]}).status_code == 202
    state = _wait(client, "/api/content/extract")
    assert state["result"]["materials"] == 1 and state["error"] is None

    r = client.get("/api/content/search", params={"q": "katua ikusi"}).json()
    assert r["total"] == 8
    mid = r["items"][0]["material_id"]
    detail = client.get(f"/api/catalog/materials/{mid}").json()
    assert detail["status"] == "extracted" and detail["sections_count"] == 2

    assert client.get(f"/api/catalog/materials/{mid}/sections").json()[1]["title"] == "Lesson 2"
    page = client.get(f"/api/catalog/materials/{mid}/pages/1").json()
    assert page["text"].startswith("Page 1.") and page["material"]["pages"] == 8
    img = client.get(f"/api/catalog/materials/{mid}/pages/1/image")
    assert img.status_code == 200 and img.headers["content-type"] == "image/png"
    assert client.get(f"/api/catalog/materials/{mid}/pages/99/image").status_code == 404

    monkeypatch.setattr(ocr, "transcribe", lambda png, **kw: "Transcrição de teste da página.")
    after = client.post(f"/api/catalog/materials/{mid}/pages/2/ocr").json()
    assert after["source"] == "ocr" and after["text"] == "Transcrição de teste da página."


def _wait(client, url: str, timeout: float = 30) -> dict:
    t0 = time.monotonic()
    while time.monotonic() - t0 < timeout:
        state = client.get(url).json()
        if not state["running"]:
            return state
        time.sleep(0.1)
    raise AssertionError(f"{url} não terminou")
