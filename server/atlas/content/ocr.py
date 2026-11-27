"""Imagem de página e OCR com modelo de visão local (Ollama, API nativa).

A API roda o MuPDF em threads do servidor: toda renderização passa pelo mesmo lock.
"""

from __future__ import annotations

import base64
import re
import sqlite3
import threading
from pathlib import Path

import httpx

from ..ai.errors import ProviderError
from ..catalog.rules import load_languages
from ..catalog.scan import refresh_status
from .text import clean_page_text, script_coverage, search_form
from ..i18n import tr

_mupdf_lock = threading.Lock()

OCR_PROMPT = (
    "Transcribe all text on this page exactly as printed, in reading order. Keep every script as "
    "written (Arabic and other non-Latin letters with their vowel marks, Latin transliteration with "
    "its diacritics, IPA symbols). Preserve line breaks. Write tables as rows with cells separated "
    "by ' | '. Do not translate, summarize or comment. Output only the transcription."
)
_FENCE = re.compile(r"^```[a-z]*\n?|\n?```$")


def render_page(path: Path, page: int, *, long_side: int = 1400, gray: bool = False) -> tuple[bytes, str | None]:
    """PNG da página (1-based) com o lado maior perto de `long_side` px, e o rótulo impresso."""
    import pymupdf

    with _mupdf_lock:
        pymupdf.TOOLS.mupdf_display_errors(False)
        with pymupdf.open(path) as doc:
            if not 1 <= page <= doc.page_count:
                raise IndexError(tr("Página {page} fora do intervalo 1–{last}", page=page, last=doc.page_count))
            p = doc[page - 1]
            zoom = min(3.0, long_side / max(p.rect.width, p.rect.height, 1))
            cs = pymupdf.csGRAY if gray else pymupdf.csRGB
            pix = p.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), colorspace=cs, alpha=False)
            try:
                label = p.get_label() or None
            except Exception:
                label = None
            return pix.tobytes("png"), label


def transcribe(png: bytes, *, ollama_url: str, model: str, timeout: float = 600) -> str:
    body = {
        "model": model,
        "stream": False,
        "options": {"num_ctx": 8192, "temperature": 0},
        "messages": [
            {"role": "user", "content": OCR_PROMPT, "images": [base64.b64encode(png).decode()]}
        ],
    }
    last = ""
    for _ in range(2):  # o Ollama às vezes falha na primeira chamada enquanto carrega o modelo
        try:
            r = httpx.post(f"{ollama_url.rstrip('/')}/api/chat", json=body, timeout=timeout)
        except httpx.HTTPError as e:
            raise ProviderError(tr("Sem conexão com o Ollama em {url} ({error}).", url=ollama_url, error=type(e).__name__)) from e
        data = r.json() if r.headers.get("content-type", "").startswith("application/json") else {}
        content = (data.get("message") or {}).get("content")
        if r.status_code < 400 and content is not None:
            return content
        last = data.get("error") or r.text[:200]
    raise ProviderError(tr("OCR falhou no modelo {model}: {error}", model=model, error=last))


def ocr_page(
    conn: sqlite3.Connection, path: Path, material_id: int, page: int, *, ollama_url: str, model: str
) -> dict:
    png, label = render_page(path, page, gray=True)
    raw = transcribe(png, ollama_url=ollama_url, model=model)
    text = clean_page_text(_FENCE.sub("", raw.strip()))
    with conn:
        conn.execute(
            """INSERT INTO pages (material_id, page, label, text, search, source, ocr_model)
               VALUES (?, ?, ?, ?, ?, 'ocr', ?)
               ON CONFLICT(material_id, page) DO UPDATE SET
                 text = excluded.text, search = excluded.search, source = 'ocr',
                 ocr_model = excluded.ocr_model, label = COALESCE(pages.label, excluded.label)""",
            (material_id, page, label, text, search_form(text), model),
        )
        _update_text_stats(conn, material_id)
    refresh_status(conn, [material_id])
    return {"page": page, "chars": len(text)}


def _update_text_stats(conn: sqlite3.Connection, material_id: int) -> None:
    lang = conn.execute("SELECT lang FROM materials WHERE id = ?", (material_id,)).fetchone()["lang"]
    script = load_languages().get(lang or "", {}).get("script")
    texts = [
        r["text"]
        for r in conn.execute(
            "SELECT text FROM pages WHERE material_id = ? AND source IN ('text', 'ocr')", (material_id,)
        )
    ]
    conn.execute(
        "UPDATE materials SET text_pages = ?, script_coverage = ? WHERE id = ?",
        (len(texts), script_coverage(texts, script), material_id),
    )
