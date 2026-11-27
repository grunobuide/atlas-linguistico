"""Extração do texto página a página (PyMuPDF) e gravação no banco.

O MuPDF não é seguro entre threads: a leitura dos documentos roda em processos separados e
só a gravação acontece no processo principal.
"""

from __future__ import annotations

import os
import sqlite3
from concurrent.futures import ProcessPoolExecutor, as_completed
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

from ..catalog.rules import load_languages
from ..catalog.scan import refresh_status
from .text import clean_page_text, script_coverage, search_form

ProgressFn = Callable[[str, int, int], None]
MIN_TEXT = 25  # abaixo disso a página é tratada como imagem (só cabeçalho/número)


@dataclass
class Extraction:
    pages: list[tuple[int, str | None, str]] = field(default_factory=list)  # (nº, rótulo, texto)
    toc: list[tuple[int, str, int | None]] = field(default_factory=list)  # (nível, título, página)
    error: str | None = None


def extract_document(path: str) -> Extraction:
    import pymupdf

    pymupdf.TOOLS.mupdf_display_errors(False)
    flags = pymupdf.TEXT_PRESERVE_WHITESPACE | pymupdf.TEXT_MEDIABOX_CLIP | pymupdf.TEXT_DEHYPHENATE
    try:
        with pymupdf.open(path) as doc:
            out = Extraction()
            for i, page in enumerate(doc):
                try:
                    raw = page.get_text("text", flags=flags)
                except Exception:  # página corrompida não derruba o livro
                    raw = ""
                try:
                    label = page.get_label() or None
                except Exception:
                    label = None
                out.pages.append((i + 1, label, clean_page_text(raw)))
            try:
                for level, title, pno in doc.get_toc(simple=True):
                    title = " ".join(str(title).split())
                    if title:
                        out.toc.append((int(level), title[:300], int(pno) if pno and pno > 0 else None))
            except Exception:
                pass
            return out
    except Exception as e:
        return Extraction(error=f"{type(e).__name__}: {e}")


def _sections(toc: list[tuple[int, str, int | None]], page_count: int) -> list[tuple]:
    rows = []
    for i, (level, title, start) in enumerate(toc):
        end = None
        if start:
            end = page_count
            for lvl2, _, start2 in toc[i + 1 :]:
                if lvl2 <= level and start2:
                    end = max(start, start2 - 1) if start2 > start else start
                    break
        rows.append((i, level, title, start, end))
    return rows


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def store_extraction(
    conn: sqlite3.Connection, material_id: int, fingerprint: str | None, script: str | None,
    ext: Extraction,
) -> dict:  # fmt: skip
    with conn:
        if ext.error:
            conn.execute(
                "UPDATE materials SET extract_error = ?, extracted_fingerprint = NULL WHERE id = ?",
                (ext.error, material_id),
            )
            return {"id": material_id, "error": ext.error}

        # páginas já transcritas por OCR sobrevivem a uma reextração
        ocr = {
            r["page"]: r
            for r in conn.execute(
                "SELECT page, text, search, ocr_model FROM pages WHERE material_id = ? AND source = 'ocr'",
                (material_id,),
            )
        }
        conn.execute("DELETE FROM pages WHERE material_id = ?", (material_id,))
        conn.execute("DELETE FROM sections WHERE material_id = ?", (material_id,))

        rows, texts = [], []
        for pno, label, text in ext.pages:
            if len(text) < MIN_TEXT and pno in ocr:
                o = ocr[pno]
                rows.append((material_id, pno, label, o["text"], o["search"], "ocr", o["ocr_model"]))
                texts.append(o["text"])
                continue
            source = "text" if len(text) >= MIN_TEXT else "none"
            rows.append((material_id, pno, label, text, search_form(text), source, None))
            if source == "text":
                texts.append(text)
        conn.executemany(
            "INSERT INTO pages (material_id, page, label, text, search, source, ocr_model) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            rows,
        )
        conn.executemany(
            "INSERT INTO sections (material_id, ord, level, title, page_start, page_end) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            [(material_id, *s) for s in _sections(ext.toc, len(ext.pages))],
        )
        coverage = script_coverage(texts, script)
        conn.execute(
            """UPDATE materials SET extracted_fingerprint = ?, extracted_at = ?, extract_error = NULL,
                   text_pages = ?, script_coverage = ? WHERE id = ?""",
            (fingerprint, _now(), len(texts), coverage, material_id),
        )
    refresh_status(conn, [material_id])
    return {"id": material_id, "pages": len(rows), "text_pages": len(texts), "coverage": coverage}


def select_materials(
    conn: sqlite3.Connection,
    *,
    material_ids: list[int] | None = None,
    langs: list[str] | None = None,
    force: bool = False,
) -> list[sqlite3.Row]:
    """Documentos completos com camada de texto; escaneados só quando pedidos por id."""
    where = [
        "m.kind = 'document'", "m.download = 'complete'", "m.format IN ('pdf', 'epub')",
        "m.analysis_error IS NULL",
    ]  # fmt: skip
    params: list = []
    if material_ids:
        where.append(f"m.id IN ({','.join('?' * len(material_ids))})")
        params += material_ids
    else:
        where += ["m.duplicate_of IS NULL", "m.text_layer IN ('text', 'mixed')"]
    if langs:
        where.append(f"m.lang IN ({','.join('?' * len(langs))})")
        params += langs
    if not force:
        where.append("(m.extracted_fingerprint IS NULL OR m.extracted_fingerprint != m.fingerprint)")
    return conn.execute(
        f"""SELECT m.id, m.fingerprint, m.lang, f.path FROM materials m
            JOIN files f ON f.material_id = m.id AND f.role = 'primary'
            WHERE {' AND '.join(where)} ORDER BY m.pages""",
        params,
    ).fetchall()


def extract_materials(
    conn: sqlite3.Connection,
    root: Path,
    *,
    material_ids: list[int] | None = None,
    langs: list[str] | None = None,
    force: bool = False,
    workers: int | None = None,
    progress: ProgressFn | None = None,
) -> dict:
    rows = select_materials(conn, material_ids=material_ids, langs=langs, force=force)
    scripts = {code: info.get("script") for code, info in load_languages().items()}
    total, done, pages, errors = len(rows), 0, 0, 0
    if progress:
        progress("extract", 0, total)
    if not rows:
        return {"materials": 0, "pages": 0, "errors": 0}
    workers = workers or max(1, min(6, (os.cpu_count() or 2) - 1))
    by_future = {}
    with ProcessPoolExecutor(max_workers=workers) as pool:
        for r in rows:
            by_future[pool.submit(extract_document, str(root / r["path"]))] = r
        for fut in as_completed(by_future):
            r = by_future[fut]
            try:
                ext = fut.result()
            except Exception as e:  # processo morto (PDF patológico)
                ext = Extraction(error=f"{type(e).__name__}: {e}")
            res = store_extraction(conn, r["id"], r["fingerprint"], scripts.get(r["lang"]), ext)
            errors += bool(res.get("error"))
            pages += res.get("pages", 0)
            done += 1
            if progress:
                progress("extract", done, total)
    return {"materials": total, "pages": pages, "errors": errors}
