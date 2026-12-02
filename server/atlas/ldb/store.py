"""Gravar uma fonte no banco (`isogloss ldb build`) e achar o item de um exemplo.

Cada documento vira um material com `origin = 'ldb'` (a varredura da biblioteca não o toca), com
as páginas (o texto e a forma de busca, como na extração dos livros), o sumário e os itens. Montar
de novo uma fonte troca as páginas e os itens dos seus materiais e liga de novo ao item certo os
exemplos dos temas que vieram dessas páginas.
"""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from typing import Callable, Iterable

from ..content.text import search_form
from .model import Doc
from .sources import Source

COLLECTION = "Language-DB-V1"

Progress = Callable[[str, int, int], None]


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _key(text: str) -> str:
    return search_form(text or "").casefold()


def item_for(conn: sqlite3.Connection, material_id: int | None, page: int | None, *forms: str | None) -> int | None:
    """O item da página em que a forma está (a primeira forma achada; None num livro)."""
    if material_id is None or page is None:
        return None
    rows = conn.execute(
        "SELECT i.id, i.span_start, i.span_end, p.text FROM items i "
        "JOIN pages p ON p.material_id = i.material_id AND p.page = i.page "
        "WHERE i.material_id = ? AND i.page = ? ORDER BY i.span_start",
        (material_id, page),
    ).fetchall()
    if not rows:
        return None
    if len(rows) == 1:
        return rows[0]["id"]
    for form in forms:
        if key := _key(form or ""):
            for r in rows:
                if key in _key(r["text"][r["span_start"] : r["span_end"]]):
                    return r["id"]
    return None


def relink(conn: sqlite3.Connection, material_ids: list[int]) -> int:
    """Liga de novo os exemplos dos temas (vindos destes materiais) ao item em que estão. Se a
    paginação mudou (a montagem de uma fonte mudou) e a forma não está mais na página guardada, o
    exemplo vai para a primeira página do material em que ela está."""
    if not material_ids:
        return 0
    units = conn.execute(
        f"SELECT id, material_id, page, text, translit FROM units WHERE material_id IN ({','.join('?' * len(material_ids))})",
        material_ids,
    ).fetchall()
    pages: dict[int, dict[int, str]] = {}

    def find(mid: int, page: int, forms: tuple) -> int:
        if mid not in pages:
            pages[mid] = {r[0]: _key(r[1]) for r in conn.execute("SELECT page, text FROM pages WHERE material_id = ?", (mid,))}
        keys = [k for f in forms if (k := _key(f or ""))]
        if not keys or any(k in pages[mid].get(page, "") for k in keys):
            return page
        return next((n for n, text in sorted(pages[mid].items()) if any(k in text for k in keys)), page)

    with conn:
        for u in units:
            forms = (u["text"], u["translit"])
            page = find(u["material_id"], u["page"], forms)
            conn.execute(
                "UPDATE units SET page = ?, item_id = ? WHERE id = ?",
                (page, item_for(conn, u["material_id"], page, *forms), u["id"]),
            )
    return len(units)


def _upsert_material(conn: sqlite3.Connection, source: Source, doc: Doc, now: str) -> int:
    size = sum(len(p.text.encode("utf-8")) for p in doc.pages)
    values = {
        "title": doc.title, "collection": COLLECTION, "rel_dir": f"{COLLECTION}/{source.id}", "lang": doc.lang,
        "meta_lang": doc.meta_lang, "meta_lang_source": "rule" if doc.meta_lang else None, "category": doc.category,
        "kind": "document", "format": "ldb", "file_count": 0, "size": size, "download": "complete", "has_audio": 0,
        "pages": len(doc.pages), "text_layer": "text", "toc_entries": len(doc.sections), "doc_title": doc.title,
        "doc_author": source.name, "status": "extracted", "seen_scan": 0, "updated_at": now, "origin": "ldb",
        "extracted_at": now, "text_pages": sum(1 for p in doc.pages if p.text), "script_coverage": None,
    }  # fmt: skip
    cols = list(values)
    conn.execute(
        f"INSERT INTO materials (key, {', '.join(cols)}) VALUES (?, {', '.join('?' * len(cols))}) "
        f"ON CONFLICT (key) DO UPDATE SET {', '.join(f'{c} = excluded.{c}' for c in cols)}",
        (doc.key, *values.values()),
    )
    return conn.execute("SELECT id FROM materials WHERE key = ?", (doc.key,)).fetchone()[0]


def write(conn: sqlite3.Connection, source: Source, docs: Iterable[Doc], *, progress: Progress | None = None) -> dict:
    """Grava os documentos da fonte; os materiais dela que não vieram de novo saem."""
    progress = progress or (lambda *_: None)
    now = _now()
    ids: list[int] = []
    counts = {"materials": 0, "pages": 0, "items": 0}
    for doc in docs:
        progress(doc.key, len(ids), 0)
        with conn:
            mid = _upsert_material(conn, source, doc, now)
            conn.execute("DELETE FROM items WHERE material_id = ?", (mid,))
            conn.execute("DELETE FROM pages WHERE material_id = ?", (mid,))
            conn.execute("DELETE FROM sections WHERE material_id = ?", (mid,))
            conn.executemany(
                "INSERT INTO pages (material_id, page, label, text, search, source) VALUES (?, ?, ?, ?, ?, 'text')",
                [(mid, n, p.label, p.text, search_form(p.text)) for n, p in enumerate(doc.pages, 1)],
            )
            conn.executemany(
                "INSERT INTO items (material_id, page, span_start, span_end, source, ref, license, author, url, data) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                [(mid, n, it.start, it.end, source.id, it.ref, it.license, it.author, it.url,
                  json.dumps(it.data, ensure_ascii=False, separators=(",", ":")) if it.data else None)
                 for n, p in enumerate(doc.pages, 1) for it in p.items],
            )  # fmt: skip
            conn.executemany(
                "INSERT INTO sections (material_id, ord, level, title, page_start) VALUES (?, ?, ?, ?, ?)",
                [(mid, i, level, title, page) for i, (level, title, page) in enumerate(doc.sections)],
            )
        ids.append(mid)
        counts["materials"] += 1
        counts["pages"] += len(doc.pages)
        counts["items"] += sum(len(p.items) for p in doc.pages)
    with conn:
        gone = [
            r[0]
            for r in conn.execute(
                "SELECT id FROM materials WHERE origin = 'ldb' AND rel_dir = ?",
                (f"{COLLECTION}/{source.id}",),
            )
            if r[0] not in ids
        ]
        for mid in gone:
            conn.execute("DELETE FROM materials WHERE id = ?", (mid,))
        conn.execute(
            "INSERT INTO ldb_sources (id, name, version, license, license_url, attribution, homepage, built_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT (id) DO UPDATE SET name = excluded.name, "
            "version = excluded.version, license = excluded.license, license_url = excluded.license_url, "
            "attribution = excluded.attribution, homepage = excluded.homepage, built_at = excluded.built_at",
            (source.id, source.name, source.version, source.license, source.license_url, source.attribution,
             source.homepage, now),
        )  # fmt: skip
        conn.execute("INSERT INTO materials_fts(materials_fts) VALUES ('rebuild')")
    counts["relinked"] = relink(conn, ids)
    counts["removed"] = len(gone)
    return counts


def citation(row) -> dict | None:
    """O item de um exemplo, para a interface: {source, ref, license, author, url}."""
    if not row or row["item_id"] is None:
        return None
    return {"source": row["item_source"], "ref": row["item_ref"], "license": row["item_license"],
            "author": row["item_author"], "url": row["item_url"]}  # fmt: skip
