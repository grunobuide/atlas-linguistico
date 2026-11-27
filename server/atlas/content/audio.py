"""Áudio da biblioteca: faixas dos cursos ligadas às páginas dos livros.

As gravações ficam onde estão — soltas na pasta ou dentro de .rar/.zip que acompanham o livro.
Os arquivos compactados são listados com o bsdtar (o `tar.exe` do Windows usa a libarchive,
que lê RAR e ZIP) e cada faixa é extraída só quando alguém a toca, para `data/audio`.
Formatos que o navegador não toca (APE, WMA) são convertidos com o ffmpeg, se houver.

A ligação faixa ↔ página é dita com a sua base, para o estudante saber quanto confiar nela:
  - page:   a página cita a faixa ("CD 1, Track 4", "CD1, TR2");
  - lesson: a página pertence à lição N e o nome do arquivo traz a lição N.
"""

from __future__ import annotations

import hashlib
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import threading
from datetime import datetime, timezone
from functools import lru_cache
from pathlib import Path

from ..catalog.scan import AUDIO_EXT
from ..i18n import N_, tr

ENTRY_EXT = AUDIO_EXT | {".ape", ".opus", ".oga"}
PLAYABLE = {".mp3", ".m4a", ".aac", ".ogg", ".oga", ".opus", ".flac", ".wav"}
CACHE_LIMIT = 2 * 1024**3  # bytes em data/audio antes de apagar as faixas menos ouvidas
LIST_TIMEOUT = 120

_ARCHIVE_NAME = "mbcs" if sys.platform == "win32" else "utf-8"  # o bsdtar escreve nomes na página ANSI


# ---------------------------------------------------------------- ferramentas

@lru_cache(maxsize=1)
def bsdtar() -> str | None:
    """bsdtar (libarchive): lê RAR e ZIP. O tar do Git (GNU) não serve."""
    cands = [
        os.environ.get("ATLAS_BSDTAR"),
        shutil.which("bsdtar"),
        str(Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "tar.exe"),
        shutil.which("tar"),
    ]
    for c in cands:
        if not c or not Path(c).is_file():
            continue
        try:
            out = subprocess.run([c, "--version"], capture_output=True, timeout=10).stdout
        except (OSError, subprocess.SubprocessError):
            continue
        if b"bsdtar" in out:
            return c
    return None


@lru_cache(maxsize=1)
def ffmpeg() -> str | None:
    return os.environ.get("ATLAS_FFMPEG") or shutil.which("ffmpeg")


# ---------------------------------------------------------------- nomes das faixas

_DISC = re.compile(r"(?i)(?:^|[^a-z])(?:cd|disc|disk|dvd)[\s_-]*0*(\d{1,2})(?!\d)")
_LESSON_WORDS = (
    r"lesson|unit|chapter|leksjon|kapittel|lektion|le[cç]on|lezione|lecci[oó]n|unidad|"
    r"unidade|li[cç][aã]o|capitolo|kapitel|урок|глава|درس"
)
_LESSON = re.compile(rf"(?i)(?:{_LESSON_WORDS})[\s_.-]*0*(\d{{1,3}})(?!\d)")
_LESSON_SHORT = re.compile(r"(?:^|[_\s-])L0*(\d{1,3})(?=[_\s-])")  # 001_L1_Matrix_Dial
_NUM_LESSON = re.compile(r"^\s*0*(\d{1,3})-0*(\d{1,2})-")  # 02-1-letters: faixa 2, lição 1
_NUM = re.compile(r"(?i)^\s*(?:track|spor|piste|faixa|pista|traccia)?[\s_.-]*0*(\d{1,3})(?!\d)")
_NUM_AFTER_DISC = re.compile(r"(?i)(?:cd|disc|disk)\s*\d{1,2}[\s_-]+0*(\d{1,3})\s*$")
_LEAD = re.compile(r"(?i)^\s*(?:track|spor|piste|faixa)?[\s_.-]*\d{1,3}(?:-\d{1,2}-)?[\s_.)-]*")
_NATURAL = re.compile(r"(\d+)")


def _natural(s: str) -> list:
    return [int(p) if p.isdigit() else p.lower() for p in _NATURAL.split(s)]


def parse_entry(path: str) -> dict:
    """Disco, número, lição e título de uma faixa a partir do caminho dentro do arquivo."""
    parts = [p for p in path.replace("\\", "/").split("/") if p]
    name = parts[-1]
    stem, ext = os.path.splitext(name)
    disc = None
    for p in reversed(parts):
        m = _DISC.search(os.path.splitext(p)[0] if p is name else p)
        if m:
            disc = int(m.group(1))
            break
    num = lesson = None
    if m := _NUM_LESSON.match(stem):
        num, lesson = int(m.group(1)), int(m.group(2))
    else:
        if m := _NUM.match(stem):
            num = int(m.group(1))
        elif m := _NUM_AFTER_DISC.search(stem):
            num = int(m.group(1))
        lm = _LESSON.search(stem) or _LESSON_SHORT.search(stem)
        if lm:
            lesson = int(lm.group(1))
            if num is not None and lm.start() == 0:  # "Lesson01Listen1": o número é da lição
                num = None
    title = _LEAD.sub("", stem) if num is not None else stem
    title = " ".join(title.replace("_", " ").split()) or stem
    return {"disc": disc, "num": num, "lesson": lesson, "title": title, "ext": ext.lower()}


def _common_suffix(titles: list[str]) -> str:
    """Sufixo comum como "-Jane Wightwick & Mahmoud Gaafar" (autor repetido em cada faixa)."""
    if len(titles) < 3:
        return ""
    s = os.path.commonprefix([t[::-1] for t in titles])[::-1]
    i = s.find("-")
    return s[i:] if i >= 0 and len(s) - i >= 4 else ""


def finish_tracks(items: list[dict]) -> list[dict]:
    """Ordena, numera por disco e limpa títulos de um conjunto de faixas do mesmo material."""
    items.sort(key=lambda t: (t["disc"] or 0, _natural(t["entry"] or t["path"])))
    suffix = _common_suffix([t["title"] for t in items])
    by_disc: dict[int | None, list[dict]] = {}
    for t in items:
        if suffix and t["title"].endswith(suffix):
            t["title"] = t["title"][: -len(suffix)].strip() or t["title"]
        by_disc.setdefault(t["disc"], []).append(t)
    for tracks in by_disc.values():
        nums = [t["num"] for t in tracks]
        if None in nums or len(set(nums)) != len(nums):
            # sem número confiável no nome: vale a posição no disco (ordem natural dos nomes)
            for i, t in enumerate(tracks, start=1):
                t["num"] = i
    for i, t in enumerate(items):
        t["ord"] = i
    return items


# ---------------------------------------------------------------- índice

def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


_UNREADABLE = N_("Os nomes das faixas usam letras que o tar do Windows não lê (ex.: cirílico).")


def _run_tar(args: list[str], path: Path, **kw) -> subprocess.CompletedProcess:
    """Roda o bsdtar sobre um arquivo compactado.

    O bsdtar do Windows recebe argumentos na página ANSI: um caminho com letras fora dela
    (cirílico, árabe) não abre. Nesse caso o arquivo entra pela entrada padrão.
    """
    tool = bsdtar()
    if not tool:
        raise RuntimeError(tr("bsdtar não encontrado (necessário para ler .rar/.zip)"))
    try:
        str(path).encode(_ARCHIVE_NAME, "strict")
    except UnicodeEncodeError:
        with open(path, "rb") as fh:
            return subprocess.run([tool, *args, "-", *kw.pop("members", [])], stdin=fh, **kw)
    return subprocess.run([tool, *args, str(path), *kw.pop("members", [])], **kw)


def _list_archive(path: Path) -> list[tuple[str, int | None]]:
    proc = _run_tar(["-tvf"], path, capture_output=True, timeout=LIST_TIMEOUT)
    err = proc.stderr.decode(_ARCHIVE_NAME, "replace")
    if proc.returncode != 0 and not proc.stdout:
        if "unreadable filename" in err:
            raise RuntimeError(tr(_UNREADABLE))
        raise RuntimeError(err.strip()[:300] or tr("erro ao listar"))
    entries = []
    for raw in proc.stdout.splitlines():
        line = raw.decode(_ARCHIVE_NAME, "replace")
        if line.startswith("d"):
            continue
        # -rw-r--r--  0 0      0    27016880 mai 20  2012 caminho/da faixa.mp3
        m = re.match(r"^\S+\s+\d+\s+\S+\s+\S+\s+(\d+)\s+\S+\s+\d+\s+[\d:]+\s(.+)$", line)
        name, size = (m.group(2), int(m.group(1))) if m else (line.strip(), None)
        if os.path.splitext(name)[1].lower() in ENTRY_EXT:
            entries.append((name, size))
    return entries


def _sources(conn: sqlite3.Connection, material_id: int) -> list[sqlite3.Row]:
    kind = conn.execute("SELECT kind FROM materials WHERE id = ?", (material_id,)).fetchone()
    if not kind:
        return []
    archives = "f.kind = 'archive'" if kind["kind"] in ("archive", "audio") else (
        "f.kind = 'archive' AND f.role = 'companion'"
    )
    return conn.execute(
        f"""SELECT f.id, f.path, f.ext, f.kind, f.size, f.mtime_ns FROM files f
            WHERE f.material_id = ? AND f.download = 'complete'
              AND (f.kind = 'audio' OR ({archives}))
            ORDER BY f.path""",
        (material_id,),
    ).fetchall()


def index_material(conn: sqlite3.Connection, root: Path, material_id: int, *, force: bool = False) -> int:
    """Lista as faixas do material (só reabre arquivos que mudaram). Devolve o total de faixas."""
    sources = _sources(conn, material_id)
    known = {
        r["file_id"]: r
        for r in conn.execute("SELECT * FROM audio_sources WHERE material_id = ?", (material_id,))
    }
    current = {s["id"] for s in sources}
    stale = [fid for fid in known if fid not in current]
    todo = [
        s for s in sources
        if force or s["id"] not in known
        or (known[s["id"]]["size"], known[s["id"]]["mtime_ns"]) != (s["size"], s["mtime_ns"])
    ]  # fmt: skip
    if not todo and not stale:
        return conn.execute("SELECT COUNT(*) FROM tracks WHERE material_id = ?", (material_id,)).fetchone()[0]

    found: list[dict] = []
    status: dict[int, tuple[int, str | None]] = {}
    todo_ids = {s["id"] for s in todo}
    keep = [s for s in sources if s["id"] not in todo_ids]
    for s in todo:
        if s["kind"] == "audio":
            found.append({"file_id": s["id"], "entry": None, "path": s["path"], "size": s["size"],
                          **parse_entry(s["path"].rsplit("/", 1)[-1])})  # fmt: skip
            status[s["id"]] = (1, None)
            continue
        try:
            entries = _list_archive(root / s["path"])
        except (RuntimeError, OSError, subprocess.SubprocessError) as e:
            status[s["id"]] = (0, str(e)[:300])
            continue
        for name, size in entries:
            found.append({"file_id": s["id"], "entry": name, "path": s["path"], "size": size, **parse_entry(name)})
        status[s["id"]] = (len(entries), None)

    # faixas dos arquivos que não mudaram entram de novo na numeração do conjunto
    for s in keep:
        for r in conn.execute("SELECT * FROM tracks WHERE file_id = ?", (s["id"],)):
            p = parse_entry(r["entry"] or s["path"].rsplit("/", 1)[-1])
            found.append({"file_id": s["id"], "entry": r["entry"], "path": s["path"], "size": r["size"], **p})
    tracks = finish_tracks(found)
    with conn:
        conn.execute("DELETE FROM tracks WHERE material_id = ?", (material_id,))
        conn.executemany(
            "DELETE FROM audio_sources WHERE file_id = ?", [(fid,) for fid in stale]
        )
        conn.executemany(
            """INSERT INTO tracks (material_id, file_id, entry, ord, title, disc, num, lesson, ext, size)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            [
                (material_id, t["file_id"], t["entry"], t["ord"], t["title"], t["disc"], t["num"],
                 t["lesson"], t["ext"], t["size"])
                for t in tracks
            ],  # fmt: skip
        )
        for s in todo:
            n, err = status[s["id"]]
            conn.execute(
                """INSERT INTO audio_sources (file_id, material_id, size, mtime_ns, tracks, error, indexed_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?)
                   ON CONFLICT(file_id) DO UPDATE SET size = excluded.size, mtime_ns = excluded.mtime_ns,
                     tracks = excluded.tracks, error = excluded.error, indexed_at = excluded.indexed_at""",
                (s["id"], material_id, s["size"], s["mtime_ns"], n, err, _now()),
            )
    return len(tracks)


def _track_dict(r: sqlite3.Row) -> dict:
    return {
        "id": r["id"], "title": r["title"], "disc": r["disc"], "num": r["num"],
        "lesson": r["lesson"], "ext": r["ext"], "size": r["size"],
        "converted": r["ext"] not in PLAYABLE,
    }  # fmt: skip


def material_tracks(conn: sqlite3.Connection, root: Path, material_id: int) -> list[dict]:
    index_material(conn, root, material_id)
    return [
        _track_dict(r)
        for r in conn.execute("SELECT * FROM tracks WHERE material_id = ? ORDER BY ord", (material_id,))
    ]


def material_audio(conn: sqlite3.Connection, root: Path, material_id: int) -> dict:
    tracks = material_tracks(conn, root, material_id)
    errors = [
        r["error"]
        for r in conn.execute(
            "SELECT error FROM audio_sources WHERE material_id = ? AND error IS NOT NULL", (material_id,)
        )
    ]
    discs = sorted({t["disc"] for t in tracks if t["disc"] is not None})
    return {
        "tracks": tracks,
        "discs": discs,
        "lessons": len({t["lesson"] for t in tracks if t["lesson"] is not None}),
        "errors": errors,
        "convert": bool(ffmpeg()),
    }


# ---------------------------------------------------------------- página → lição → faixas

# "Unit 3", "LESSON ONE", "LESSON O N E", "Chapter Two: …" no início da linha
_HEADING = re.compile(
    rf"(?im)^[ \t]*(?:{_LESSON_WORDS})[ \t]*[:.]?[ \t]*(\d(?:[ \t]?\d){{0,2}}\b|[a-z](?:[ \t]?[a-z-]){{1,30}})"
)
_SECTION_NUM = re.compile(r"^\s*0*(\d{1,2})[\s.:)]+\w*[^\W\d]")  # "3 Family life", não "003"
_ONES = {
    w: i for i, w in enumerate(
        "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen "
        "fifteen sixteen seventeen eighteen nineteen".split()
    )
}  # fmt: skip
_TENS = {"twenty": 20, "thirty": 30, "forty": 40}


def _lesson_number(s: str) -> int | None:
    """'12' → 12; 'ONE: HEADS' → 1; 'O N E' → 1; 'twenty-one' → 21."""
    s = s.strip()
    if s[:1].isdigit():
        return int(s)
    tokens = re.findall(r"[a-z]+", s.lower())
    if tokens and len(tokens[0]) == 1:  # letras espaçadas: O N E
        joined = ""
        while tokens and len(tokens[0]) == 1:
            joined += tokens.pop(0)
        tokens.insert(0, joined)
    if not tokens:
        return None
    if tokens[0] in _ONES and tokens[0] != "zero":
        return _ONES[tokens[0]]
    if tokens[0] in _TENS:
        n = _TENS[tokens[0]]
        if len(tokens) > 1 and 0 < _ONES.get(tokens[1], 0) < 10:
            n += _ONES[tokens[1]]
        return n
    return None
_REF_DISC = re.compile(
    r"(?i)\b(?:cd|disc|disk)\s*0*(\d{1,2})\s*[,;:/.-]?\s*(?:tr|track|faixa|spor|piste|pista)\.?\s*0*(\d{1,3})(?!\d)"
)
_REF = re.compile(r"(?i)\b(?:track|faixa|spor|piste|pista|traccia)\s*0*(\d{1,3})(?!\d)")
_lesson_maps: dict[tuple[int, str | None], dict[int, int]] = {}


def _lessons_from_sections(conn: sqlite3.Connection, material_id: int) -> dict[int, int] | None:
    rows = conn.execute(
        "SELECT level, title, page_start FROM sections WHERE material_id = ? AND page_start IS NOT NULL "
        "ORDER BY page_start, ord",
        (material_id,),
    ).fetchall()
    pages = conn.execute("SELECT MAX(page) FROM pages WHERE material_id = ?", (material_id,)).fetchone()[0] or 0
    top_level = min((r["level"] for r in rows), default=1)
    if not rows or sum(r["level"] == top_level for r in rows) > 0.5 * max(pages, 1):
        return None  # um marcador por página ("Image 0001", "001"): não é sumário
    marks: list[tuple[int, int, int | None]] = []  # (página, nível, lição ou None)
    for r in rows:
        title = r["title"].strip()
        m = _HEADING.match(title)
        n = _lesson_number(m.group(1)) if m else None
        if n is None and r["level"] == 1 and (m := _SECTION_NUM.match(title)):
            n = int(m.group(1))
        marks.append((r["page_start"], r["level"], n))
    numbered = [m for m in marks if m[2] is not None]
    if len({m[2] for m in numbered}) < 2:
        return None
    top = min(m[1] for m in numbered)
    out: dict[int, int] = {}
    cur, i = None, 0
    marks = [m for m in marks if m[1] <= top]  # subseções não mudam a lição
    for page in range(1, pages + 1):
        while i < len(marks) and marks[i][0] <= page:
            cur = marks[i][2]  # seção sem número (apêndice, glossário) encerra a lição
            i += 1
        if cur is not None:
            out[page] = cur
    return out


def _heading_candidates(g: str) -> list[int]:
    """Leituras possíveis do número de um cabeçalho, da mais provável à menos.

    O OCR separa dígitos ("Unit 1 1") e troca 1 por 7 ("Unit 7 0" = Unit 10); "Unit 3 45"
    pode ser a lição 3 seguida do número da página. Quem decide é a sequência das lições.
    """
    if not g[:1].isdigit():
        n = _lesson_number(g)
        return [n] if n is not None else []
    groups = g.split()
    out: list[int] = []
    for f in ("".join(groups), groups[0]):
        for v in (f, f.replace("7", "1")):
            n = int(v)
            if n and n not in out:
                out.append(n)
    return out


def _lessons_from_headings(conn: sqlite3.Connection, material_id: int) -> dict[int, int]:
    """Cabeçalhos "Unit 3", "LESSON ONE" no início de linha, em sequência crescente."""
    out: dict[int, int] = {}
    cur = None
    for page, text in conn.execute(
        "SELECT page, text FROM pages WHERE material_id = ? ORDER BY page", (material_id,)
    ):
        found = [c for g in _HEADING.findall(text or "") if (c := _heading_candidates(g))]
        if len({c[0] for c in found}) <= 2:  # sumários e índices citam muitas lições de uma vez
            for cands in found:
                for n in cands:
                    if (cur is None and n <= 3) or (cur is not None and cur <= n <= cur + 2):
                        cur = n
                        break
        if cur is not None:
            out[page] = cur
    return _cap_last_lesson(out)


def _cap_last_lesson(out: dict[int, int]) -> dict[int, int]:
    """A última lição não engole apêndices e glossário: no máximo 1,5× a lição típica."""
    if not out:
        return out
    spans: dict[int, list[int]] = {}
    for page, n in out.items():
        spans.setdefault(n, []).append(page)
    if len(spans) < 3:
        return out
    lengths = sorted(max(ps) - min(ps) + 1 for ps in spans.values())
    typical = lengths[len(lengths) // 2]
    last = max(spans, key=lambda n: min(spans[n]))
    start = min(spans[last])
    limit = start + int(typical * 1.5)
    return {p: n for p, n in out.items() if n != last or p < limit}


def page_lessons(conn: sqlite3.Connection, material_id: int) -> dict[int, int]:
    stamp = conn.execute("SELECT extracted_at FROM materials WHERE id = ?", (material_id,)).fetchone()
    key = (material_id, stamp[0] if stamp else None)
    if key not in _lesson_maps:
        _lesson_maps[key] = _lessons_from_sections(conn, material_id) or _lessons_from_headings(conn, material_id)
    return _lesson_maps[key]


def _summary(t: dict) -> dict:
    return {"id": t["id"], "title": t["title"], "disc": t["disc"], "num": t["num"]}


def page_audio(conn: sqlite3.Connection, root: Path, material_id: int, page: int) -> dict | None:
    """Faixas ligadas a uma página, com a base da ligação. None se o livro não tem áudio."""
    tracks = material_tracks(conn, root, material_id)
    if not tracks:
        return None
    row = conn.execute(
        "SELECT text FROM pages WHERE material_id = ? AND page = ?", (material_id, page)
    ).fetchone()
    text = row["text"] if row else ""
    multi_disc = len({t["disc"] for t in tracks}) > 1

    refs, labels = [], []
    for m in _REF_DISC.finditer(text):
        refs.append((int(m.group(1)), int(m.group(2))))
        labels.append(tr("CD {disc}, faixa {n}", disc=int(m.group(1)), n=int(m.group(2))))
    if not refs and not multi_disc:
        for m in _REF.finditer(text):
            refs.append((None, int(m.group(1))))
            labels.append(tr("faixa {n}", n=int(m.group(1))))
    if refs:
        hit = [
            t for t in tracks
            if any(t["num"] == n and (d is None or t["disc"] == d or (t["disc"] is None and not multi_disc))
                   for d, n in refs)
        ]  # fmt: skip
        if hit:
            return {"basis": "page", "ref": "; ".join(dict.fromkeys(labels)), "tracks": [_summary(t) for t in hit],
                    "total": len(tracks)}  # fmt: skip

    lesson = page_lessons(conn, material_id).get(page)
    if lesson is not None:
        hit = [t for t in tracks if t["lesson"] == lesson]
        if hit:
            return {"basis": "lesson", "lesson": lesson, "tracks": [_summary(t) for t in hit], "total": len(tracks)}
    return {"basis": "book", "tracks": [], "total": len(tracks)}


def attach(conn: sqlite3.Connection, root: Path, items: list[dict], source=lambda x: x.get("source")) -> None:
    """Põe `audio` (faixas da página de origem) em cada item que vem de um livro com áudio."""
    cache: dict[tuple[int, int], dict | None] = {}
    for it in items:
        src = source(it) or {}
        key = (src.get("material_id"), src.get("page"))
        if None in key:
            continue
        if key not in cache:
            a = page_audio(conn, root, *key)
            cache[key] = a if a and a["tracks"] else None
        if cache[key]:
            it["audio"] = cache[key]


# ---------------------------------------------------------------- arquivo para tocar

_locks: dict[str, threading.Lock] = {}
_locks_guard = threading.Lock()


def _lock(key: str) -> threading.Lock:
    with _locks_guard:
        return _locks.setdefault(key, threading.Lock())


def cache_dir() -> Path:
    from ..config import get_settings

    return get_settings().db_path.parent / "audio"


def _prune(directory: Path, keep: Path) -> None:
    files = [p for p in directory.iterdir() if p.is_file() and p.suffix != ".part"]
    total = sum(p.stat().st_size for p in files)
    for p in sorted(files, key=lambda p: p.stat().st_mtime):
        if total <= CACHE_LIMIT:
            break
        if p != keep:
            size = p.stat().st_size
            try:
                p.unlink(missing_ok=True)
            except OSError:  # aberto em outra requisição (Windows): fica para a próxima
                continue
            total -= size


_TRACK_ROW = """SELECT t.*, f.path, f.size AS fsize, f.mtime_ns FROM tracks t JOIN files f ON f.id = t.file_id"""


def track_rows(conn: sqlite3.Connection, where: str, params: tuple | list = ()) -> list[sqlite3.Row]:
    """Faixas com o caminho, tamanho e data do arquivo de origem (para `track_key`)."""
    return conn.execute(f"{_TRACK_ROW} WHERE {where}", params).fetchall()


def track_key(r: sqlite3.Row | dict) -> str:
    """Identidade do conteúdo da faixa: muda se o arquivo muda, não se as faixas são reindexadas."""
    return hashlib.sha1(f"{r['path']}|{r['entry']}|{r['fsize']}|{r['mtime_ns']}".encode()).hexdigest()[:24]


def track_file(conn: sqlite3.Connection, root: Path, track_id: int) -> Path:
    """Caminho de um arquivo tocável da faixa (extrai e converte na primeira vez)."""
    rows = track_rows(conn, "t.id = ?", (track_id,))
    if not rows:
        raise LookupError(tr("faixa não encontrada"))
    r = rows[0]
    src = root / r["path"]
    if r["entry"] is None and r["ext"] in PLAYABLE:
        if not src.is_file():
            raise LookupError(tr("arquivo de áudio indisponível"))
        return src

    out_ext = r["ext"] if r["ext"] in PLAYABLE else ".m4a"
    key = track_key(r)
    directory = cache_dir()
    out = directory / f"{key}{out_ext}"
    with _lock(key):
        if out.is_file():
            out.touch()
            return out
        directory.mkdir(parents=True, exist_ok=True)
        raw = directory / f"{key}.raw.part"
        try:
            if r["entry"] is not None:
                with open(raw, "wb") as fh:
                    proc = _run_tar(
                        ["-xOqf"], src, members=[r["entry"]], stdout=fh, stderr=subprocess.PIPE, timeout=600
                    )
                if proc.returncode != 0 or raw.stat().st_size == 0:
                    msg = proc.stderr.decode(_ARCHIVE_NAME, "replace").strip()[:300]
                    raise RuntimeError(msg or tr("não foi possível extrair a faixa"))
                origin = raw
            else:
                origin = src
            if out_ext != r["ext"]:
                tool = ffmpeg()
                if not tool:
                    raise RuntimeError(tr("o navegador não toca {ext} e o ffmpeg não foi encontrado", ext=r["ext"]))
                tmp = directory / f"{key}.part{out_ext}"
                proc = subprocess.run(
                    [tool, "-y", "-v", "error", "-i", str(origin), "-vn", "-c:a", "aac", "-b:a", "128k", str(tmp)],
                    capture_output=True, timeout=600,
                )  # fmt: skip
                if proc.returncode != 0:
                    tmp.unlink(missing_ok=True)
                    raise RuntimeError(proc.stderr.decode("utf-8", "replace").strip()[:300] or tr("falha na conversão"))
                tmp.replace(out)
            else:
                raw.replace(out)
        finally:
            raw.unlink(missing_ok=True)
        _prune(directory, out)
    return out


# ---------------------------------------------------------------- lote (linha de comando)

def index_all(conn: sqlite3.Connection, root: Path, *, langs: list[str] | None = None, progress=None) -> dict:
    where = "(m.has_audio = 1 OR m.kind IN ('audio', 'archive')) AND m.download = 'complete'"
    params: list = []
    if langs:
        where += f" AND m.lang IN ({','.join('?' * len(langs))})"
        params += langs
    ids = [r[0] for r in conn.execute(f"SELECT m.id FROM materials m WHERE {where} ORDER BY m.id", params)]
    total = tracks = with_audio = 0
    for i, mid in enumerate(ids, start=1):
        n = index_material(conn, root, mid)
        tracks += n
        with_audio += n > 0
        total += 1
        if progress:
            progress("audio", i, len(ids))
    return {"materials": total, "with_audio": with_audio, "tracks": tracks}
