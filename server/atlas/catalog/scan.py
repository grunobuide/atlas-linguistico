"""Varredura da biblioteca: arquivos → materiais.

Etapas:
  1. percorre a raiz e sonda cada arquivo (download completo? impressão digital);
     arquivos com mesmo tamanho e mtime da varredura anterior reaproveitam a sondagem;
  2. agrupa arquivos de cada pasta em materiais (um livro + formatos alternativos + áudio
     que o acompanha; ou uma pasta de faixas; ou uma pasta de imagens escaneadas);
  3. classifica (língua, variedade, língua de instrução, categoria);
  4. analisa PDFs/EPUBs completos (páginas, sumário, camada de texto);
  5. marca duplicatas e deriva o estado de cada material.

As chaves dos materiais são estáveis entre varreduras, então os ids no banco
também são — as próximas fases (extração, unidades) podem apontar para eles.
"""

from __future__ import annotations

import hashlib
import os
import re
import sqlite3
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor, as_completed
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

from .analyze import DocAnalysis, analyze_document
from .probe import probe_file
from .rules import classify
from ..i18n import tr

DOC_PREFERENCE = [".pdf", ".epub", ".djvu", ".djv", ".docx", ".doc", ".txt", ".rtf", ".chm"]
AUDIO_EXT = {".mp3", ".flac", ".wav", ".wma", ".ogg", ".m4a", ".aac"}
VIDEO_EXT = {".mp4", ".avi", ".mkv", ".flv", ".rmvb", ".vob", ".webm", ".mov", ".wmv", ".mpg", ".mpeg"}
IMAGE_EXT = {".jpg", ".jpeg", ".png", ".gif", ".tif", ".tiff", ".bmp"}
ARCHIVE_EXT = {".rar", ".zip", ".7z", ".iso"}
ANALYZABLE = {"pdf", "epub"}
IMAGE_GROUP_MIN = 5
_JUNK = re.compile(r"torrent downloaded from", re.IGNORECASE)  # propaganda de tracker
_AUDIO_HINT = re.compile(r"\b(audio|mp3|cds?)\b", re.IGNORECASE)

ProgressFn = Callable[[str, int, int], None]


def kind_of(ext: str) -> str | None:
    if ext in DOC_PREFERENCE:
        return "document"
    if ext in AUDIO_EXT:
        return "audio"
    if ext in VIDEO_EXT:
        return "video"
    if ext in IMAGE_EXT:
        return "image"
    if ext in ARCHIVE_EXT:
        return "archive"
    return None  # .bup, .ifo, .torrent, .exe… ficam fora do catálogo


# ---------------------------------------------------------------- nomes e títulos

_COMPANION_TAIL = re.compile(
    r"[\s\-_.,(\[]*\b(audio|mp3|cds?|discs?|disks?|cd ?\d+|disc ?\d+|\d+ ?cds?)\b[\s)\].]*$"
)
_LEADING_NUM = re.compile(r"^\s*\d{1,2}\s*(?:[.)]\s*|\s+-\s+|\s+)(?=\S)")
_GENERIC = re.compile(
    r"^(cd|disc|disk|mp3|mp4|audio|video|pdf|book|part|vol\.?|volume|track|text|textbook)?"
    r"[\s\d\-–.]*(end)?$",
    re.IGNORECASE,
)


def norm_stem(stem: str) -> str:
    s = re.sub(r"\s+", " ", stem.replace("_", " ").lower())
    return s.strip(" .-,")


def companion_stem(norm: str) -> str:
    """Remove sufixos como 'Audio', 'MP3', 'CD 2', '- 8 CDs' do radical normalizado."""
    prev, s = None, norm
    while s != prev:
        prev, s = s, _COMPANION_TAIL.sub("", s).strip(" .-,")
    return s


def clean_title(stem: str) -> str:
    t = re.sub(r"\s+", " ", stem.replace("_", " ")).strip()
    stripped = _LEADING_NUM.sub("", t).strip()
    return stripped if len(stripped) >= 3 else t


def is_generic(title: str) -> bool:
    return bool(_GENERIC.match(title)) or len(re.sub(r"\W", "", title)) < 3


def dir_label(rel_dir: str) -> str:
    parts = [p for p in rel_dir.split("/") if p]
    label: list[str] = []
    for p in reversed(parts):
        label.insert(0, clean_title(p))
        if not is_generic(clean_title(p)):
            break
    return " / ".join(label) if label else "(raiz)"


def display_title(stem: str, rel_dir: str) -> str:
    t = clean_title(stem)
    if is_generic(t):
        ctx = dir_label(rel_dir)
        return f"{ctx} — {t}" if t else ctx
    return t


# ---------------------------------------------------------------- arquivos

@dataclass
class FileEntry:
    path: str  # relativo, com '/'
    dir: str
    name: str
    stem: str
    ext: str
    kind: str
    size: int
    mtime_ns: int
    download: str = "empty"
    fingerprint: str | None = None

    @property
    def norm(self) -> str:
        return norm_stem(self.stem)

    @property
    def comp(self) -> str:
        return companion_stem(self.norm)


def _list_files(root: Path) -> list[FileEntry]:
    out: list[FileEntry] = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames.sort()
        for fn in sorted(filenames):
            stem, ext = os.path.splitext(fn)
            kind = kind_of(ext.lower())
            if kind is None or _JUNK.search(stem):
                continue
            full = os.path.join(dirpath, fn)
            try:
                st = os.stat(full)
            except OSError:
                continue
            rel = os.path.relpath(full, root).replace(os.sep, "/")
            out.append(
                FileEntry(
                    path=rel,
                    dir=rel.rpartition("/")[0],
                    name=fn,
                    stem=stem,
                    ext=ext.lower(),
                    kind=kind,
                    size=st.st_size,
                    mtime_ns=st.st_mtime_ns,
                )
            )
    return out


def _probe_all(
    conn: sqlite3.Connection, root: Path, entries: list[FileEntry], progress: ProgressFn | None
) -> int:
    previous = {
        r["path"]: r
        for r in conn.execute("SELECT path, size, mtime_ns, download, fingerprint FROM files")
    }
    probed = 0
    for i, e in enumerate(entries, 1):
        prev = previous.get(e.path)
        if prev and prev["size"] == e.size and prev["mtime_ns"] == e.mtime_ns:
            e.download, e.fingerprint = prev["download"], prev["fingerprint"]
        else:
            try:
                r = probe_file(root / e.path, e.size)
                e.download, e.fingerprint = r.download, r.fingerprint
            except OSError:
                e.download, e.fingerprint = "empty", None
            probed += 1
        if progress and (i % 250 == 0 or i == len(entries)):
            progress("probe", i, len(entries))
    return probed


# ---------------------------------------------------------------- agrupamento

@dataclass
class Draft:
    key: str
    rel_dir: str
    kind: str  # document | archive | audio | video | images
    files: list[tuple[FileEntry, str]] = field(default_factory=list)

    def add(self, f: FileEntry, role: str) -> None:
        self.files.append((f, role))

    @property
    def primary(self) -> FileEntry:
        return next(f for f, r in self.files if r == "primary")


def _doc_rank(f: FileEntry) -> tuple:
    return (f.download != "complete", DOC_PREFERENCE.index(f.ext), f.name)


def _match_companion(stem: str, groups: dict[str, Draft]) -> Draft | None:
    if stem in groups:
        return groups[stem]
    if not stem:  # arquivo chamado só "Audio", "CD 1"… → único material da pasta
        return next(iter(groups.values())) if len(groups) == 1 else None
    if len(stem) >= 8:  # "X Audio" acompanha "X Vol. 1", "X Vol. 2" → o primeiro
        cands = sorted(k for k in groups if k.startswith(stem + " ") or k.startswith(stem + ","))
        if cands:
            return groups[cands[0]]
    if re.fullmatch(r"\d{1,3}", stem):  # "05 CD 1.rar" ↔ único "05 …" da pasta
        cands = [k for k in groups if k.startswith(stem + " ")]
        if len(cands) == 1:
            return groups[cands[0]]
    return None


def _group_dir(rel_dir: str, files: list[FileEntry]) -> list[Draft]:
    docs = [f for f in files if f.kind == "document"]
    archives = [f for f in files if f.kind == "archive"]
    media = [f for f in files if f.kind in ("audio", "video")]
    images = [f for f in files if f.kind == "image"]

    groups: dict[str, Draft] = {}
    for f in docs:
        groups.setdefault(f.norm, Draft(f"{rel_dir}::{f.norm}", rel_dir, "document")).add(f, "doc")

    # .rar sem sufixo de áudio: acompanha o livro de mesmo nome, ou é material próprio
    for a in (a for a in archives if a.comp == a.norm):
        if a.norm in groups:
            groups[a.norm].add(a, "companion")
        else:
            groups.setdefault(a.norm, Draft(f"{rel_dir}::{a.norm}", rel_dir, "archive")).add(a, "part")

    leftover: list[FileEntry] = []
    companions = [a for a in archives if a.comp != a.norm] + media
    companions.sort(key=lambda f: (f.comp == "", f.name))  # nomes vazios por último
    for f in companions:
        target = _match_companion(f.comp, groups)
        if target is not None:
            target.add(f, "companion")
        elif f.kind == "archive":
            k = f.comp or "audio"
            groups.setdefault(k, Draft(f"{rel_dir}::{k}", rel_dir, "archive")).add(f, "part")
        else:
            leftover.append(f)

    drafts = list(groups.values())
    if leftover:
        counts = Counter(f.kind for f in leftover)
        kind = "audio" if counts["audio"] >= counts["video"] else "video"
        d = Draft(f"{rel_dir}::media", rel_dir, kind)
        for f in leftover:
            d.add(f, "track")
        drafts.append(d)
    if len(images) >= IMAGE_GROUP_MIN and not docs and not media:
        d = Draft(f"{rel_dir}::images", rel_dir, "images")
        for f in images:
            d.add(f, "page")
        drafts.append(d)

    for d in drafts:
        _assign_primary(d)
    return drafts


def _assign_primary(d: Draft) -> None:
    if d.kind == "document":
        best = min((f for f, _ in d.files if f.kind == "document"), key=_doc_rank)
        d.files = [
            (f, "primary" if f is best else ("alternate" if r == "doc" else r)) for f, r in d.files
        ]
    else:
        ordered = sorted(d.files, key=lambda fr: (fr[0].download != "complete", fr[0].name))
        best = ordered[0][0]
        d.files = [(f, "primary" if f is best else r) for f, r in d.files]


def build_drafts(entries: list[FileEntry]) -> list[Draft]:
    by_dir: dict[str, list[FileEntry]] = defaultdict(list)
    for e in entries:
        by_dir[e.dir].append(e)
    drafts: list[Draft] = []
    for rel_dir in sorted(by_dir):
        drafts.extend(_group_dir(rel_dir, by_dir[rel_dir]))
    return drafts


# ---------------------------------------------------------------- campos do material

def _aggregate_download(d: Draft) -> str:
    if d.kind == "document":
        if d.primary.download == "complete":
            return "complete"
        states = {f.download for f, _ in d.files if f.kind == "document"}
    else:
        states = {f.download for f, _ in d.files}
        if states == {"complete"}:
            return "complete"
    return "empty" if states == {"empty"} else "partial"


def _fingerprint(d: Draft, download: str) -> str | None:
    if download != "complete":
        return None
    if d.kind == "document":
        return d.primary.fingerprint
    h = hashlib.sha1()
    for fp in sorted(f.fingerprint or "" for f, _ in d.files):
        h.update(fp.encode())
    return h.hexdigest()


def _has_audio(d: Draft) -> bool:
    if d.kind in ("audio", "video"):
        return True
    for f, role in d.files:
        if f.kind in ("audio", "video"):
            return True
        if f.kind == "archive" and (role == "companion" or _AUDIO_HINT.search(f.stem)):
            return True
    return False


def material_fields(d: Draft) -> dict:
    primary = d.primary
    if d.kind in ("audio", "video", "images"):
        title = dir_label(d.rel_dir)
        fmt = Counter(f.ext for f, _ in d.files).most_common(1)[0][0].lstrip(".")
    else:
        title = display_title(primary.stem, d.rel_dir)
        fmt = primary.ext.lstrip(".")
    collection = d.rel_dir.split("/")[0] if d.rel_dir else clean_title(primary.stem)
    c = classify(d.rel_dir, title if d.kind in ("audio", "video", "images") else primary.stem)
    download = _aggregate_download(d)
    return {
        "key": d.key,
        "title": title,
        "collection": collection,
        "rel_dir": d.rel_dir,
        "lang": c.lang,
        "variety": c.variety,
        "meta_lang": c.meta_lang,
        "meta_lang_source": c.meta_lang_source,
        "category": c.category,
        "kind": d.kind,
        "format": fmt,
        "file_count": len(d.files),
        "size": sum(f.size for f, _ in d.files),
        "download": download,
        "fingerprint": _fingerprint(d, download),
        "has_audio": int(_has_audio(d)),
    }


def derive_status(
    kind: str,
    fmt: str,
    download: str,
    text_layer: str | None,
    error: str | None,
    extracted: bool = False,
) -> str:
    if download != "complete":
        return "downloading"
    if kind == "document":
        if fmt in ANALYZABLE:
            if error:
                return "error"
            if text_layer is None:
                return "pending"
            if text_layer == "scan":
                return "needs_ocr"
            return "extracted" if extracted else "ready"
        return "ready" if fmt == "txt" else "needs_tool"
    if kind == "archive":
        return "needs_tool"
    return "available"


# ---------------------------------------------------------------- banco

_ANALYSIS_RESET = (
    "pages = NULL, text_layer = NULL, toc_entries = NULL, doc_title = NULL, doc_author = NULL, "
    "analyzed_fingerprint = NULL, analysis_error = NULL, extracted_fingerprint = NULL, "
    "extracted_at = NULL, extract_error = NULL, text_pages = NULL, script_coverage = NULL"
)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _upsert(conn: sqlite3.Connection, scan_id: int, drafts: list[Draft]) -> None:
    now = _now()
    cols = [
        "title", "collection", "rel_dir", "lang", "variety", "meta_lang", "meta_lang_source",
        "category", "kind", "format", "file_count", "size", "download", "fingerprint", "has_audio",
    ]  # fmt: skip
    with conn:
        for d in drafts:
            m = material_fields(d)
            row = conn.execute(
                "SELECT id, fingerprint FROM materials WHERE key = ?", (m["key"],)
            ).fetchone()
            if row:
                mid = row["id"]
                reset = ""
                if row["fingerprint"] != m["fingerprint"]:
                    # arquivo mudou: análise e conteúdo extraído deixam de valer
                    reset = f", {_ANALYSIS_RESET}"
                    conn.execute("DELETE FROM pages WHERE material_id = ?", (row["id"],))
                    conn.execute("DELETE FROM sections WHERE material_id = ?", (row["id"],))
                conn.execute(
                    f"UPDATE materials SET {', '.join(f'{c} = ?' for c in cols)}, "
                    f"seen_scan = ?, updated_at = ?{reset} WHERE id = ?",
                    [m[c] for c in cols] + [scan_id, now, mid],
                )
            else:
                mid = conn.execute(
                    f"INSERT INTO materials (key, {', '.join(cols)}, status, seen_scan, updated_at) "
                    f"VALUES ({', '.join('?' * (len(cols) + 4))})",
                    [m["key"]] + [m[c] for c in cols] + ["pending", scan_id, now],
                ).lastrowid
            for f, role in d.files:
                conn.execute(
                    """INSERT INTO files
                       (path, dir, name, ext, kind, size, mtime_ns, download, fingerprint,
                        material_id, role, seen_scan)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                       ON CONFLICT(path) DO UPDATE SET
                         dir = excluded.dir, name = excluded.name, ext = excluded.ext,
                         kind = excluded.kind, size = excluded.size, mtime_ns = excluded.mtime_ns,
                         download = excluded.download, fingerprint = excluded.fingerprint,
                         material_id = excluded.material_id, role = excluded.role,
                         seen_scan = excluded.seen_scan""",
                    (f.path, f.dir, f.name, f.ext, f.kind, f.size, f.mtime_ns, f.download,
                     f.fingerprint, mid, role, scan_id),
                )  # fmt: skip


def _record_unassigned(conn: sqlite3.Connection, scan_id: int, entries: list[FileEntry]) -> None:
    """Arquivos que não viraram material (capas avulsas etc.) — guardados para a próxima sondagem."""
    with conn:
        for f in entries:
            conn.execute(
                """INSERT INTO files
                   (path, dir, name, ext, kind, size, mtime_ns, download, fingerprint,
                    material_id, role, seen_scan)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, NULL, NULL, ?)
                   ON CONFLICT(path) DO UPDATE SET
                     size = excluded.size, mtime_ns = excluded.mtime_ns,
                     download = excluded.download, fingerprint = excluded.fingerprint,
                     material_id = NULL, role = NULL, seen_scan = excluded.seen_scan""",
                (f.path, f.dir, f.name, f.ext, f.kind, f.size, f.mtime_ns, f.download,
                 f.fingerprint, scan_id),
            )  # fmt: skip


def _analyze_pending(
    conn: sqlite3.Connection, root: Path, workers: int | None, progress: ProgressFn | None
) -> int:
    rows = conn.execute(
        """SELECT m.id, m.fingerprint, f.path FROM materials m
           JOIN files f ON f.material_id = m.id AND f.role = 'primary'
           WHERE m.kind = 'document' AND m.download = 'complete'
             AND m.format IN ('pdf', 'epub')
             AND (m.analyzed_fingerprint IS NULL OR m.analyzed_fingerprint != m.fingerprint)"""
    ).fetchall()
    if not rows:
        return 0
    workers = workers or max(1, min(6, (os.cpu_count() or 2) - 1))
    done = 0
    with ProcessPoolExecutor(max_workers=workers) as pool:
        futures = {pool.submit(analyze_document, str(root / r["path"])): r for r in rows}
        for fut in as_completed(futures):
            r = futures[fut]
            try:
                a: DocAnalysis = fut.result()
            except Exception as e:  # processo caiu (PDF patológico)
                a = DocAnalysis(error=f"{type(e).__name__}: {e}"[:300])
            with conn:
                conn.execute(
                    """UPDATE materials SET pages = ?, text_layer = ?, toc_entries = ?,
                       doc_title = ?, doc_author = ?, analysis_error = ?, analyzed_fingerprint = ?
                       WHERE id = ?""",
                    (a.pages, a.text_layer, a.toc_entries, a.title, a.author, a.error,
                     r["fingerprint"], r["id"]),
                )  # fmt: skip
            done += 1
            if progress:
                progress("analyze", done, len(rows))
    return done


def _mark_duplicates(conn: sqlite3.Connection) -> None:
    with conn:
        conn.execute("UPDATE materials SET duplicate_of = NULL")
        conn.execute(
            """UPDATE materials SET duplicate_of = (
                   SELECT MIN(m2.id) FROM materials m2 WHERE m2.fingerprint = materials.fingerprint)
               WHERE fingerprint IS NOT NULL
                 AND id > (SELECT MIN(m2.id) FROM materials m2
                           WHERE m2.fingerprint = materials.fingerprint)"""
        )


def refresh_status(conn: sqlite3.Connection, ids: list[int] | None = None) -> None:
    sql = (
        "SELECT id, kind, format, download, text_layer, analysis_error, status, "
        "extracted_fingerprint IS NOT NULL AND extracted_fingerprint = fingerprint AS extracted "
        "FROM materials WHERE origin = 'library'"  # o Language-DB-V1 não tem arquivos
    )
    params: list = []
    if ids is not None:
        sql += f" AND id IN ({','.join('?' * len(ids))})"
        params = list(ids)
    rows = conn.execute(sql, params).fetchall()
    with conn:
        for r in rows:
            s = derive_status(
                r["kind"], r["format"], r["download"], r["text_layer"], r["analysis_error"],
                bool(r["extracted"]),
            )  # fmt: skip
            if s != r["status"]:
                conn.execute("UPDATE materials SET status = ? WHERE id = ?", (s, r["id"]))


def scan_library(
    conn: sqlite3.Connection,
    root: Path,
    *,
    analyze: bool = True,
    workers: int | None = None,
    progress: ProgressFn | None = None,
) -> dict:
    if not root.is_dir():
        raise FileNotFoundError(tr("Biblioteca não encontrada: {root}", root=root))
    with conn:
        scan_id = conn.execute(
            "INSERT INTO scans (root, started_at) VALUES (?, ?)", (str(root), _now())
        ).lastrowid
    try:
        entries = _list_files(root)
        if progress:
            progress("list", len(entries), len(entries))
        probed = _probe_all(conn, root, entries, progress)
        drafts = build_drafts(entries)
        _upsert(conn, scan_id, drafts)
        assigned = {f.path for d in drafts for f, _ in d.files}
        _record_unassigned(conn, scan_id, [e for e in entries if e.path not in assigned])
        with conn:
            conn.execute("DELETE FROM files WHERE seen_scan != ?", (scan_id,))
            conn.execute("DELETE FROM materials WHERE seen_scan != ? AND origin = 'library'", (scan_id,))
        analyzed = _analyze_pending(conn, root, workers, progress) if analyze else 0
        _mark_duplicates(conn)
        refresh_status(conn)
        with conn:
            conn.execute("INSERT INTO materials_fts(materials_fts) VALUES ('rebuild')")
            conn.execute(
                "UPDATE scans SET finished_at = ?, files_seen = ?, materials = ?, analyzed = ? "
                "WHERE id = ?",
                (_now(), len(entries), len(drafts), analyzed, scan_id),
            )
        return {
            "scan_id": scan_id,
            "files": len(entries),
            "probed": probed,
            "materials": len(drafts),
            "analyzed": analyzed,
        }
    except Exception as e:
        with conn:
            conn.execute(
                "UPDATE scans SET finished_at = ?, error = ? WHERE id = ?",
                (_now(), f"{type(e).__name__}: {e}"[:500], scan_id),
            )
        raise
