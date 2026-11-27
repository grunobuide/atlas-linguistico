"""Language-DB-V1 (Fase 16): as fontes abertas montadas no banco, com a licença e a atribuição.

A coleção pública fica à parte da biblioteca pessoal: os materiais dela têm `origin = 'ldb'` e
cada item (a frase, o artigo) traz a fonte, o número, a licença e o endereço (ver atlas/ldb).
"""

from __future__ import annotations

import sqlite3

from fastapi import APIRouter, Depends

from ..i18n import tr
from ..ldb.sources import SOURCES
from ..ldb.store import COLLECTION
from .deps import get_conn

router = APIRouter()


def describe(conn: sqlite3.Connection) -> dict:
    built = {r["id"]: dict(r) for r in conn.execute("SELECT * FROM ldb_sources")}
    materials: dict[str, list[dict]] = {}
    for r in conn.execute(
        """SELECT m.id, m.title, m.lang, m.category, m.pages, substr(m.rel_dir, ?) AS source,
                  (SELECT count(*) FROM items i WHERE i.material_id = m.id) AS items
           FROM materials m WHERE m.origin = 'ldb' ORDER BY m.lang, m.title""",
        (len(COLLECTION) + 2,),
    ):
        materials.setdefault(r["source"], []).append(dict(r))
    sources = []
    for sid, s in SOURCES.items():
        row = built.get(sid)
        mats = materials.get(sid, [])
        sources.append({
            "id": sid, "name": s.name, "license": s.license, "license_url": s.license_url,
            "attribution": tr(s.attribution), "homepage": s.homepage,
            "version": row["version"] if row else s.version, "built_at": row["built_at"] if row else None,
            "materials": mats, "pages": sum(m["pages"] or 0 for m in mats),
            "items": sum(m["items"] for m in mats),
        })  # fmt: skip
    return {"collection": COLLECTION, "sources": sources}


@router.get("/api/ldb")
def ldb(conn: sqlite3.Connection = Depends(get_conn)) -> dict:
    return describe(conn)
