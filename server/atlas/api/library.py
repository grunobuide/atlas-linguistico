"""Biblioteca: saúde, catálogo, tarefas em segundo plano, páginas, OCR e áudio."""

from __future__ import annotations

import sqlite3
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from fastapi.responses import FileResponse
from pydantic import BaseModel

from .. import __version__, jobs
from ..ai.errors import ProviderError
from ..catalog import queries
from ..config import get_settings
from ..content import audio, ocr, search, speech
from ..learn import lesson_audio, listening
from .deps import get_conn, latest
from ..i18n import tr

router = APIRouter()


# ---------------------------------------------------------------- saúde

@router.get("/api/health")
def health(conn: sqlite3.Connection = Depends(get_conn)) -> dict:
    s = get_settings()
    return {
        "ok": True,
        "version": __version__,
        "library_root": str(s.library_root),
        "library_reachable": s.library_root.is_dir(),
        "materials": conn.execute("SELECT COUNT(*) FROM materials").fetchone()[0],
    }


# ---------------------------------------------------------------- catálogo

@router.get("/api/catalog/summary")
def catalog_summary(conn: sqlite3.Connection = Depends(get_conn)) -> dict:
    return queries.summary(conn)


@router.get("/api/catalog/materials")
def catalog_materials(
    lang: str | None = None,
    category: str | None = None,
    status: str | None = None,
    kind: str | None = None,
    q: str | None = None,
    include_duplicates: bool = False,
    sort: str = Query("status", pattern="^(status|title)$"),
    limit: int = Query(50, ge=1, le=500),
    offset: int = Query(0, ge=0),
    conn: sqlite3.Connection = Depends(get_conn),
) -> dict:
    return queries.list_materials(
        conn, lang=lang, category=category, status=status, kind=kind, q=q,
        include_duplicates=include_duplicates, sort=sort, limit=limit, offset=offset,
    )  # fmt: skip


@router.get("/api/catalog/materials/{material_id}")
def catalog_material(material_id: int, conn: sqlite3.Connection = Depends(get_conn)) -> dict:
    m = queries.get_material(conn, material_id)
    if not m:
        raise HTTPException(404, tr("Material não encontrado"))
    return m


# ---------------------------------------------------------------- tarefas em segundo plano
# Ficam no banco (atlas/jobs.py; as tarefas estão em atlas/tasks.py). Duas filas, uma tarefa por
# vez em cada: biblioteca (varredura, extração) e modelo (temas, lições, escuta, balanços).


@router.get("/api/jobs")
def jobs_active(conn: sqlite3.Connection = Depends(get_conn)) -> list[dict]:
    return jobs.active(conn)


@router.get("/api/jobs/{job_id}")
def jobs_get(job_id: int, conn: sqlite3.Connection = Depends(get_conn)) -> dict:
    if not (j := jobs.get(conn, job_id)):
        raise HTTPException(404, tr("Tarefa não encontrada"))
    return j


@router.post("/api/jobs/{job_id}/cancel")
def jobs_cancel(job_id: int, conn: sqlite3.Connection = Depends(get_conn)) -> dict:
    """Tira da fila, ou pede para a tarefa parar no próximo passo."""
    if not (j := jobs.cancel(conn, job_id)):
        raise HTTPException(404, tr("Tarefa não encontrada"))
    return j


@router.get("/api/catalog/scan")
def scan_status(conn: sqlite3.Connection = Depends(get_conn)) -> dict:
    return latest(conn, "scan")


@router.post("/api/catalog/scan", status_code=202)
def start_scan(analyze: bool = True, conn: sqlite3.Connection = Depends(get_conn)) -> dict:
    return jobs.enqueue(conn, "scan", {"analyze": analyze})


class ExtractRequest(BaseModel):
    material_ids: list[int] | None = None
    langs: list[str] | None = None
    force: bool = False


@router.get("/api/content/extract")
def extract_status(conn: sqlite3.Connection = Depends(get_conn)) -> dict:
    return latest(conn, "extract")


@router.post("/api/content/extract", status_code=202)
def start_extract(body: ExtractRequest, conn: sqlite3.Connection = Depends(get_conn)) -> dict:
    if not body.material_ids and not body.langs:
        raise HTTPException(400, tr("Informe material_ids ou langs"))
    return jobs.enqueue(conn, "extract", body.model_dump())


# ---------------------------------------------------------------- conteúdo

@router.get("/api/content/search")
def content_search(
    q: str,
    lang: str | None = None,
    material_id: int | None = None,
    limit: int = Query(20, ge=1, le=100),
    offset: int = Query(0, ge=0),
    conn: sqlite3.Connection = Depends(get_conn),
) -> dict:
    return search.search_pages(conn, q, lang=lang, material_id=material_id, limit=limit, offset=offset)


@router.get("/api/catalog/materials/{material_id}/sections")
def material_sections(material_id: int, conn: sqlite3.Connection = Depends(get_conn)) -> list[dict]:
    return search.get_sections(conn, material_id)


@router.get("/api/catalog/materials/{material_id}/pages/{page}")
def material_page(material_id: int, page: int, conn: sqlite3.Connection = Depends(get_conn)) -> dict:
    p = search.get_page(conn, material_id, page)
    if not p:
        raise HTTPException(404, tr("Material não encontrado"))
    p["audio"] = audio.page_audio(conn, get_settings().library_root, material_id, page)
    return p


def _document_path(conn: sqlite3.Connection, material_id: int) -> Path:
    path = search.primary_path(conn, get_settings().library_root, material_id)
    if not path or path.suffix.lower() not in (".pdf", ".epub") or not path.is_file():
        raise HTTPException(404, tr("Documento indisponível para leitura"))
    return path


@router.get("/api/catalog/materials/{material_id}/pages/{page}/image")
def material_page_image(
    material_id: int, page: int, conn: sqlite3.Connection = Depends(get_conn)
) -> Response:
    try:
        png, _ = ocr.render_page(_document_path(conn, material_id), page)
    except IndexError as e:
        raise HTTPException(404, str(e)) from e
    return Response(png, media_type="image/png", headers={"Cache-Control": "max-age=86400"})


@router.post("/api/catalog/materials/{material_id}/pages/{page}/ocr")
def material_page_ocr(
    material_id: int, page: int, conn: sqlite3.Connection = Depends(get_conn)
) -> dict:
    s = get_settings()
    path = _document_path(conn, material_id)
    try:
        ocr.ocr_page(conn, path, material_id, page, ollama_url=s.ollama_url, model=s.ocr_model)
    except IndexError as e:
        raise HTTPException(404, str(e)) from e
    except ProviderError as e:
        raise HTTPException(502, str(e)) from e
    return search.get_page(conn, material_id, page)


# ---------------------------------------------------------------- áudio

@router.get("/api/catalog/materials/{material_id}/audio")
def material_audio(material_id: int, conn: sqlite3.Connection = Depends(get_conn)) -> dict:
    if not queries.get_material(conn, material_id):
        raise HTTPException(404, tr("Material não encontrado"))
    return audio.material_audio(conn, get_settings().library_root, material_id)


@router.get("/api/audio/{track_id}")
def audio_track(track_id: int, conn: sqlite3.Connection = Depends(get_conn)) -> FileResponse:
    """Arquivo tocável da faixa (com Range, para avançar e voltar)."""
    try:
        path = audio.track_file(conn, get_settings().library_root, track_id)
    except LookupError as e:
        raise HTTPException(404, str(e)) from e
    except (RuntimeError, OSError) as e:
        raise HTTPException(502, tr("Não foi possível abrir a faixa: {error}", error=e)) from e
    return FileResponse(path, headers={"Cache-Control": "max-age=86400"})


@router.get("/api/clips/{clip_id}")
def audio_clip(clip_id: int, conn: sqlite3.Connection = Depends(get_conn)) -> FileResponse:
    """Trecho da gravação em que um exemplo é dito (recortado na primeira vez)."""
    try:
        path = speech.clip_file(conn, get_settings().library_root, clip_id)
    except LookupError as e:
        raise HTTPException(404, str(e)) from e
    except (RuntimeError, OSError) as e:
        raise HTTPException(502, tr("Não foi possível recortar o trecho: {error}", error=e)) from e
    return FileResponse(path, media_type="audio/mp4", headers={"Cache-Control": "max-age=86400"})


@router.get("/api/line-clips/{clip_id}")
def audio_line_clip(
    clip_id: int, to: int | None = Query(None, description="até o fim deste trecho (o texto inteiro)"),
    conn: sqlite3.Connection = Depends(get_conn),
) -> FileResponse:  # fmt: skip
    """Trecho da gravação em que uma linha de uma lição é dita, ou o texto inteiro (`to`)."""
    try:
        path = lesson_audio.segment(conn, get_settings().library_root, clip_id, to)
    except LookupError as e:
        raise HTTPException(404, str(e)) from e
    except (RuntimeError, OSError) as e:
        raise HTTPException(502, tr("Não foi possível recortar o trecho: {error}", error=e)) from e
    return FileResponse(path, media_type="audio/mp4", headers={"Cache-Control": "max-age=86400"})


@router.post("/api/line-clips/{clip_id}/reject")
def audio_line_clip_reject(clip_id: int, conn: sqlite3.Connection = Depends(get_conn)) -> dict:
    """"O áudio não é deste texto": os trechos do texto naquela gravação ficam de lado, e a
    próxima preparação do áudio da lição evita aquele pedaço."""
    try:
        return {"rejected": lesson_audio.reject_text(conn, clip_id)}
    except LookupError as e:
        raise HTTPException(404, str(e)) from e


class ClipUpdate(BaseModel):
    rejected: bool


@router.patch("/api/clips/{clip_id}")
def audio_clip_update(clip_id: int, body: ClipUpdate, conn: sqlite3.Connection = Depends(get_conn)) -> dict:
    """O estudante marca que o trecho não tem a forma (ou desfaz); devolve o próximo trecho."""
    r = listening.set_rejected(conn, clip_id, body.rejected)
    if r is None:
        raise HTTPException(404, tr("Trecho não encontrado"))
    return r
