"""Busca no texto das páginas, leitura de páginas e sumário."""

from __future__ import annotations

import re
import sqlite3
from pathlib import Path

from ..catalog.queries import _lang_info
from .text import make_snippet, search_form
from ..i18n import tr

MIN_TERM = 3  # o índice trigram precisa de 3 caracteres por termo
_TERM = re.compile(r'"([^"]+)"|(\S+)')
_EDGE_PUNCT = ".,;:!?()[]{}«»“”‘’'\"…"


def parse_query(q: str) -> list[str]:
    terms = []
    for m in _TERM.finditer(q or ""):
        t = search_form(m.group(1) if m.group(1) is not None else m.group(2).strip(_EDGE_PUNCT))
        t = " ".join(t.split())
        if t:
            terms.append(t)
    return terms


def search_pages(
    conn: sqlite3.Connection,
    q: str,
    *,
    lang: str | None = None,
    material_id: int | None = None,
    limit: int = 20,
    offset: int = 0,
) -> dict:
    terms = parse_query(q)
    usable = [t for t in terms if len(t) >= MIN_TERM]
    empty = {"total": 0, "items": [], "materials": [], "terms": terms}
    if not usable:
        return {**empty, "error": tr("Use termos com pelo menos {n} letras.", n=MIN_TERM)} if terms else empty

    match = " AND ".join('"' + t.replace('"', '""') + '"' for t in usable)
    where, params = ["pages_fts MATCH ?"], [match]
    if lang:
        where.append("m.lang = ?")
        params.append(lang)
    if material_id:
        where.append("p.material_id = ?")
        params.append(material_id)
    base = (
        "FROM pages_fts JOIN pages p ON p.id = pages_fts.rowid "
        "JOIN materials m ON m.id = p.material_id WHERE " + " AND ".join(where)
    )
    try:
        total = conn.execute(f"SELECT COUNT(*) {base}", params).fetchone()[0]
        rows = conn.execute(
            f"""SELECT p.material_id, p.page, p.label, p.search, p.source, m.title, m.lang
                {base} ORDER BY bm25(pages_fts) LIMIT ? OFFSET ?""",
            [*params, limit, offset],
        ).fetchall()
        by_material = conn.execute(
            f"""SELECT m.id, m.title, m.lang, COUNT(*) AS hits {base}
                GROUP BY m.id ORDER BY hits DESC, m.title LIMIT 30""",
            params,
        ).fetchall()
    except sqlite3.OperationalError as e:
        return {**empty, "error": tr("Consulta inválida: {error}", error=e)}

    items = [
        {
            "material_id": r["material_id"],
            "title": r["title"],
            "language": _lang_info(r["lang"]),
            "page": r["page"],
            "label": r["label"],
            "source": r["source"],
            "snippet": make_snippet(r["search"], usable),
        }
        for r in rows
    ]
    return {
        "total": total,
        "items": items,
        "materials": [dict(r) for r in by_material],
        "terms": usable,
    }


def get_sections(conn: sqlite3.Connection, material_id: int) -> list[dict]:
    return [
        dict(r)
        for r in conn.execute(
            "SELECT ord, level, title, page_start, page_end FROM sections "
            "WHERE material_id = ? ORDER BY ord",
            (material_id,),
        )
    ]


def get_page(conn: sqlite3.Connection, material_id: int, page: int) -> dict | None:
    m = conn.execute(
        "SELECT id, title, lang, pages, status, text_layer, origin FROM materials WHERE id = ?",
        (material_id,),
    ).fetchone()
    if not m:
        return None
    row = conn.execute(
        "SELECT page, label, text, source, ocr_model FROM pages WHERE material_id = ? AND page = ?",
        (material_id, page),
    ).fetchone()
    section = conn.execute(
        """SELECT title FROM sections WHERE material_id = ? AND page_start IS NOT NULL
           AND page_start <= ? ORDER BY page_start DESC, level DESC, ord DESC LIMIT 1""",
        (material_id, page),
    ).fetchone()
    count = m["pages"] or 0
    items = [
        dict(r) | {"text": row["text"][r["span_start"] : r["span_end"]] if row else ""}
        for r in conn.execute(
            """SELECT i.id, i.span_start, i.span_end, s.name AS source, i.ref, i.license, i.author, i.url
               FROM items i LEFT JOIN ldb_sources s ON s.id = i.source
               WHERE i.material_id = ? AND i.page = ? ORDER BY i.span_start""",
            (material_id, page),
        )
    ] if m["origin"] == "ldb" else []  # fmt: skip
    return {
        "material": {
            "id": m["id"], "title": m["title"], "language": _lang_info(m["lang"]),
            "pages": count, "status": m["status"], "origin": m["origin"],
        },  # fmt: skip
        "items": items,  # Language-DB-V1: o que a página cita, com a licença de cada item
        "page": page,
        "label": row["label"] if row else None,
        "text": row["text"] if row and row["source"] != "none" else None,
        "source": row["source"] if row else "none",
        "ocr_model": row["ocr_model"] if row else None,
        "section": section["title"] if section else None,
        "prev": page - 1 if page > 1 else None,
        "next": page + 1 if page < count else None,
    }


def primary_path(conn: sqlite3.Connection, root: Path, material_id: int) -> Path | None:
    row = conn.execute(
        "SELECT path FROM files WHERE material_id = ? AND role = 'primary'", (material_id,)
    ).fetchone()
    return root / row["path"] if row else None
