"""Consultas de leitura do catálogo (usadas pela API)."""

from __future__ import annotations

import re
import sqlite3

from ..i18n import N_, tr
from .rules import CATEGORIES, lang_name, load_languages
from .study import study_langs

STATUSES: dict[str, str] = {
    "extracted": N_("Texto extraído"),
    "ready": N_("Texto extraível"),
    "needs_ocr": N_("Precisa de OCR"),
    "pending": N_("Aguardando análise"),
    "needs_tool": N_("Requer conversor"),
    "available": N_("Mídia disponível"),
    "error": N_("Erro ao abrir"),
    "downloading": N_("Baixando"),
}
STATUS_ORDER = list(STATUSES)

KINDS: dict[str, str] = {
    "document": N_("Documento"),
    "audio": N_("Áudio"),
    "video": N_("Vídeo"),
    "images": N_("Imagens"),
    "archive": N_("Arquivo compactado"),
}

MATERIAL_COLUMNS = (
    "id, title, collection, rel_dir, lang, variety, meta_lang, meta_lang_source, category, kind, "
    "format, file_count, size, download, has_audio, pages, text_layer, toc_entries, doc_title, "
    "doc_author, analysis_error, duplicate_of, status, updated_at, text_pages, script_coverage, "
    "extracted_at, extract_error, origin"
)


def _lang_info(code: str | None) -> dict | None:
    if not code:
        return None
    info = load_languages().get(code, {})
    return {
        "code": code,
        "name": lang_name(info, code),
        "endonym": info.get("endonym"),
        "dir": info.get("dir", "ltr"),
    }


def _material(row: sqlite3.Row) -> dict:
    d = dict(row)
    d["has_audio"] = bool(d["has_audio"])
    d["language"] = _lang_info(d["lang"])
    d["meta_language"] = _lang_info(d["meta_lang"])
    return d


def fts_query(q: str) -> str | None:
    tokens = re.findall(r"\w+", q, flags=re.UNICODE)
    return " ".join(f'"{t}"*' for t in tokens) or None


def _filters(
    *,
    lang: str | None,
    category: str | None,
    status: str | None,
    kind: str | None,
    q: str | None,
    include_duplicates: bool,
    skip: str | None = None,
) -> tuple[str, list]:
    where, params = ["1 = 1"], []
    if not include_duplicates:
        where.append("duplicate_of IS NULL")
    if lang and skip != "lang":
        where.append("lang = ?")
        params.append(lang)
    if category and skip != "category":
        where.append("category = ?")
        params.append(category)
    elif skip != "category" and not category:
        where.append("category != 'catalogo'")
    if status and skip != "status":
        where.append("status = ?")
        params.append(status)
    if kind and skip != "kind":
        where.append("kind = ?")
        params.append(kind)
    if q and (match := fts_query(q)):
        where.append("id IN (SELECT rowid FROM materials_fts WHERE materials_fts MATCH ?)")
        params.append(match)
    return " AND ".join(where), params


def list_materials(
    conn: sqlite3.Connection,
    *,
    lang: str | None = None,
    category: str | None = None,
    status: str | None = None,
    kind: str | None = None,
    q: str | None = None,
    include_duplicates: bool = False,
    sort: str = "status",
    limit: int = 50,
    offset: int = 0,
) -> dict:
    args = dict(lang=lang, category=category, status=status, kind=kind, q=q,
                include_duplicates=include_duplicates)  # fmt: skip
    where, params = _filters(**args)
    status_rank = "CASE status " + " ".join(
        f"WHEN '{s}' THEN {i}" for i, s in enumerate(STATUS_ORDER)
    ) + " ELSE 99 END"
    order = (
        f"{status_rank}, title COLLATE NOCASE" if sort == "status" else "title COLLATE NOCASE"
    )
    total = conn.execute(f"SELECT COUNT(*) FROM materials WHERE {where}", params).fetchone()[0]
    rows = conn.execute(
        f"SELECT {MATERIAL_COLUMNS} FROM materials WHERE {where} ORDER BY {order} LIMIT ? OFFSET ?",
        [*params, limit, offset],
    ).fetchall()

    facets = {}
    for col in ("category", "status", "kind"):
        fw, fp = _filters(**args, skip=col)
        facets[col] = {
            r[0]: r[1]
            for r in conn.execute(
                f"SELECT {col}, COUNT(*) FROM materials WHERE {fw} GROUP BY {col}", fp
            )
        }
    return {"total": total, "items": [_material(r) for r in rows], "facets": facets}


def get_material(conn: sqlite3.Connection, material_id: int) -> dict | None:
    row = conn.execute(
        f"SELECT {MATERIAL_COLUMNS} FROM materials WHERE id = ?", (material_id,)
    ).fetchone()
    if not row:
        return None
    m = _material(row)
    m["files"] = [
        dict(r)
        for r in conn.execute(
            "SELECT path, name, ext, kind, size, download, role FROM files "
            "WHERE material_id = ? ORDER BY role != 'primary', name",
            (material_id,),
        )
    ]
    m["duplicates"] = [
        dict(r)
        for r in conn.execute(
            "SELECT id, title, collection FROM materials WHERE duplicate_of = ? OR id = ?",
            (material_id, m["duplicate_of"] or -1),
        )
    ]
    m["sections_count"] = conn.execute(
        "SELECT COUNT(*) FROM sections WHERE material_id = ?", (material_id,)
    ).fetchone()[0]
    m["ocr_pages"] = conn.execute(
        "SELECT COUNT(*) FROM pages WHERE material_id = ? AND source = 'ocr'", (material_id,)
    ).fetchone()[0]
    return m


def summary(conn: sqlite3.Connection) -> dict:
    langs = load_languages()
    chosen = set(study_langs(conn))  # as do assistente; sem escolha, as piloto de languages.toml
    rows = conn.execute(
        """SELECT lang, status, COUNT(*) AS n FROM materials
           WHERE duplicate_of IS NULL AND category != 'catalogo'
           GROUP BY lang, status"""
    ).fetchall()
    per_lang: dict[str | None, dict[str, int]] = {}
    for r in rows:
        per_lang.setdefault(r["lang"], {})[r["status"]] = r["n"]
    text_pages = {
        r[0]: r[1]
        for r in conn.execute(
            "SELECT lang, SUM(text_pages) FROM materials WHERE text_pages > 0 GROUP BY lang"
        )
    }

    languages = []
    for code, counts in per_lang.items():
        info = _lang_info(code) or {"code": None, "name": tr("Não identificada"), "dir": "ltr"}
        total = sum(counts.values())
        languages.append(
            {
                **info,
                "pilot": (code in chosen) if chosen else bool(langs.get(code or "", {}).get("pilot")),
                "total": total,
                "downloaded": total - counts.get("downloading", 0),
                "statuses": counts,
                "text_pages": text_pages.get(code, 0),
            }
        )
    languages.sort(key=lambda x: (not x["pilot"], x["code"] is None, -x["total"]))

    row = conn.execute(
        """SELECT
             COUNT(*) FILTER (WHERE duplicate_of IS NULL AND category != 'catalogo') AS materials,
             COUNT(*) FILTER (WHERE duplicate_of IS NOT NULL) AS duplicates,
             COALESCE(SUM(size) FILTER (WHERE duplicate_of IS NULL), 0) AS bytes_total,
             COALESCE(SUM(size) FILTER (WHERE duplicate_of IS NULL AND download = 'complete'), 0)
               AS bytes_complete
           FROM materials"""
    ).fetchone()
    totals = dict(row)
    totals["text_pages"] = sum(text_pages.values())
    totals["statuses"] = {
        r[0]: r[1]
        for r in conn.execute(
            "SELECT status, COUNT(*) FROM materials WHERE duplicate_of IS NULL "
            "AND category != 'catalogo' GROUP BY status"
        )
    }
    last = conn.execute(
        "SELECT id, root, started_at, finished_at, files_seen, materials, analyzed, error "
        "FROM scans ORDER BY id DESC LIMIT 1"
    ).fetchone()
    return {
        "totals": totals,
        "languages": languages,
        "last_scan": dict(last) if last else None,
        "labels": {
            name: {k: tr(v) for k, v in table.items()}
            for name, table in (("categories", CATEGORIES), ("statuses", STATUSES), ("kinds", KINDS))
        },
    }
