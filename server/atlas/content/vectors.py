"""Busca semântica nas páginas dos livros (Fase 17).

Os embeddings vêm do Ollama local (`/api/embed`, modelo ATLAS_EMBED_MODEL, padrão bge-m3) e ficam
num arquivo à parte, ao lado do banco (`data/vectors.sqlite`): o banco principal não muda, e apagar
o arquivo desfaz tudo. Cada página é partida em trechos de até CHUNK caracteres, nas quebras de
linha; a página vale o seu melhor trecho. A busca carrega os vetores de uma língua numa matriz
numpy, normalizados (o produto interno é o cosseno). A busca híbrida junta a semântica e a busca
exata (FTS) por fusão de rankings.

O app usa `find`, que nunca falha: sem índice da língua, com o modelo desligado
(ATLAS_EMBED_MODEL vazio) ou com o Ollama fora do ar, devolve uma lista vazia e fica a busca exata.

Achar pelo significado não muda a regra do Isogloss: o exemplo continua conferido no texto da página.
"""

from __future__ import annotations

import hashlib
import sqlite3
import time
from collections.abc import Callable
from pathlib import Path

import httpx
import numpy as np

from ..config import get_settings

DEFAULT_MODEL = "bge-m3"
CHUNK = 1200  # caracteres por trecho (~350 tokens no árabe, ~300 no norueguês)
MIN_PAGE = 100  # páginas mais curtas não entram
BATCH = 32
RRF_K = 60

# modelos que pedem um prefixo diferente para a pergunta e para o documento
PREFIXES = {"nomic-embed-text": ("search_query: ", "search_document: ")}

SCHEMA = """
CREATE TABLE IF NOT EXISTS chunks (
    id INTEGER PRIMARY KEY,
    model TEXT NOT NULL,
    lang TEXT NOT NULL,
    material_id INTEGER NOT NULL,
    page INTEGER NOT NULL,
    n INTEGER NOT NULL,                -- o trecho da página
    hash TEXT NOT NULL,                -- do texto da página: mudou, refaz
    vec BLOB NOT NULL,                 -- float32, normalizado
    UNIQUE (model, material_id, page, n)
);
CREATE INDEX IF NOT EXISTS idx_chunks_lang ON chunks(model, lang);
CREATE TABLE IF NOT EXISTS phrases (       -- frases curtas: títulos de temas e de pontos, pedidos
    model TEXT NOT NULL,
    text TEXT NOT NULL,
    vec BLOB NOT NULL,
    PRIMARY KEY (model, text)
);
"""


def embed_model() -> str:
    """O modelo de embeddings configurado ("" desliga a busca semântica)."""
    return get_settings().embed_model


def vectors_path(conn: sqlite3.Connection | None = None) -> Path:
    """O arquivo dos vetores, ao lado do banco (o da conexão, se houver)."""
    if conn is not None:
        main = conn.execute("PRAGMA database_list").fetchone()[2]
        if main:
            return Path(main).parent / "vectors.sqlite"
    return get_settings().db_path.parent / "vectors.sqlite"


def connect_vectors(path: Path | None = None) -> sqlite3.Connection:
    path = path or vectors_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.executescript(SCHEMA)
    return conn


def _open(conn: sqlite3.Connection) -> sqlite3.Connection | None:
    """Os vetores do banco, se o arquivo já existe (sem criá-lo)."""
    path = vectors_path(conn)
    return connect_vectors(path) if path.is_file() else None


def chunks_of(text: str, size: int = CHUNK) -> list[str]:
    """Trechos de até `size` caracteres, nas quebras de linha (uma linha longa demais é cortada)."""
    out: list[str] = []
    cur: list[str] = []
    length = 0
    for line in (x.strip() for x in text.splitlines()):
        if not line:
            continue
        while len(line) > size:
            if cur:
                out.append("\n".join(cur))
                cur, length = [], 0
            out.append(line[:size])
            line = line[size:]
        if length + len(line) + 1 > size and cur:
            out.append("\n".join(cur))
            cur, length = [], 0
        cur.append(line)
        length += len(line) + 1
    if cur:
        out.append("\n".join(cur))
    return [c for c in out if len(c.strip()) >= 20]


Embedder = Callable[[list[str]], np.ndarray]


def ollama_embedder(model: str = DEFAULT_MODEL, *, query: bool = False, timeout: float = 600) -> Embedder:
    """Os vetores (normalizados) de uma lista de textos, pelo Ollama local."""
    base = get_settings().ollama_url.rstrip("/")
    prefix = PREFIXES.get(model.split(":")[0], ("", ""))[0 if query else 1]

    def embed(texts: list[str]) -> np.ndarray:
        r = httpx.post(
            f"{base}/api/embed",
            json={"model": model, "input": [prefix + t for t in texts], "truncate": True},
            timeout=timeout,
        )
        r.raise_for_status()
        return normalize(np.asarray(r.json()["embeddings"], dtype=np.float32))

    return embed


_installed: dict[str, tuple[float, bool]] = {}


def installed(model: str) -> bool:
    """O modelo está no Ollama local? (guardado por um minuto)"""
    now = time.monotonic()
    if model in _installed and now - _installed[model][0] < 60:
        return _installed[model][1]
    try:
        r = httpx.get(f"{get_settings().ollama_url.rstrip('/')}/api/tags", timeout=3)
        names = {m["name"] for m in r.json().get("models", [])}
        ok = model in names or f"{model}:latest" in names
    except (httpx.HTTPError, ValueError, KeyError):
        ok = False
    _installed[model] = (now, ok)
    return ok


def normalize(m: np.ndarray) -> np.ndarray:
    norms = np.linalg.norm(m, axis=1, keepdims=True)
    return m / np.where(norms == 0, 1, norms)


def _pages(conn: sqlite3.Connection, lang: str):
    return conn.execute(
        """SELECT p.material_id, p.page, p.text FROM pages p JOIN materials m ON m.id = p.material_id
           WHERE m.lang = ? AND m.duplicate_of IS NULL AND p.source != 'none' AND m.category != 'corpus'
             AND p.text IS NOT NULL AND length(p.text) >= ?
           ORDER BY p.material_id, p.page""",
        (lang, MIN_PAGE),
    )


def index(
    conn: sqlite3.Connection,
    vconn: sqlite3.Connection,
    lang: str,
    *,
    model: str = DEFAULT_MODEL,
    embed: Embedder | None = None,
    limit: int | None = None,
    progress: Callable[[str, int, int], None] | None = None,
) -> dict:
    """Indexa as páginas da língua que faltam (ou que mudaram); devolve as contagens."""
    embed = embed or ollama_embedder(model)
    known = {
        (r[0], r[1]): r[2]
        for r in vconn.execute(
            "SELECT material_id, page, hash FROM chunks WHERE model = ? AND lang = ? AND n = 0", (model, lang)
        )
    }
    todo: list[tuple[int, int, str, list[str]]] = []
    pages = 0
    for mid, page, text in _pages(conn, lang):
        pages += 1
        h = hashlib.sha1(text.encode("utf-8")).hexdigest()[:16]
        if known.get((mid, page)) == h:
            continue
        parts = chunks_of(text)
        if parts:
            todo.append((mid, page, h, parts))
        if limit and len(todo) >= limit:
            break

    total = sum(len(parts) for *_, parts in todo)
    done = 0
    t0 = time.monotonic()
    if progress:
        progress("embed", 0, total)

    def flush(group: list[tuple[int, int, str, list[str]]]) -> None:
        # páginas inteiras por lote: uma página interrompida no meio não fica pela metade
        nonlocal done
        rows = [(mid, page, h, n, part) for mid, page, h, parts in group for n, part in enumerate(parts)]
        vecs = embed([r[4] for r in rows])
        with vconn:
            for mid, page, *_ in group:
                vconn.execute("DELETE FROM chunks WHERE model = ? AND material_id = ? AND page = ?", (model, mid, page))
            vconn.executemany(
                "INSERT INTO chunks (model, lang, material_id, page, n, hash, vec) VALUES (?, ?, ?, ?, ?, ?, ?)",
                [(model, lang, r[0], r[1], r[3], r[2], v.astype(np.float32).tobytes()) for r, v in zip(rows, vecs)],
            )
        done += len(rows)
        if progress:
            progress("embed", done, total)

    group: list[tuple[int, int, str, list[str]]] = []
    size = 0
    for item in todo:
        group.append(item)
        size += len(item[3])
        if size >= BATCH:
            flush(group)
            group, size = [], 0
    if group:
        flush(group)
    return {"pages": pages, "indexed": len(todo), "chunks": total, "seconds": round(time.monotonic() - t0, 1)}


def missing(conn: sqlite3.Connection, lang: str, model: str | None = None) -> int:
    """Quantas páginas da língua ainda não estão no índice (contagem rápida, sem ler os textos)."""
    model = model or embed_model()
    eligible = conn.execute(
        """SELECT COUNT(*) FROM pages p JOIN materials m ON m.id = p.material_id
           WHERE m.lang = ? AND m.duplicate_of IS NULL AND p.source != 'none' AND m.category != 'corpus'
             AND p.text IS NOT NULL AND length(p.text) >= ?""",
        (lang, MIN_PAGE),
    ).fetchone()[0]
    vconn = _open(conn)
    if vconn is None:
        return eligible
    try:
        indexed = vconn.execute(
            "SELECT COUNT(*) FROM chunks WHERE model = ? AND lang = ? AND n = 0", (model, lang)
        ).fetchone()[0]
    finally:
        vconn.close()
    return max(0, eligible - indexed)


# ---------------------------------------------------------------- busca

# (arquivo, modelo, língua) -> (marca do índice, chaves, matriz); a marca muda quando o índice muda
_cache: dict[tuple[str, str, str], tuple[tuple, np.ndarray, np.ndarray]] = {}


def _file(vconn: sqlite3.Connection) -> str:
    return vconn.execute("PRAGMA database_list").fetchone()[2]


def load(vconn: sqlite3.Connection, lang: str, model: str = DEFAULT_MODEL) -> tuple[np.ndarray, np.ndarray]:
    """(chaves [material_id, page] por trecho, matriz dos vetores) da língua."""
    key = (_file(vconn), model, lang)
    stamp = tuple(
        vconn.execute("SELECT COUNT(*), MAX(id) FROM chunks WHERE model = ? AND lang = ?", (model, lang)).fetchone()
    )
    cached = _cache.get(key)
    if cached is None or cached[0] != stamp:
        rows = vconn.execute(
            "SELECT material_id, page, vec FROM chunks WHERE model = ? AND lang = ? ORDER BY id", (model, lang)
        ).fetchall()
        keys = np.array([(r[0], r[1]) for r in rows], dtype=np.int64).reshape(-1, 2)
        mat = np.frombuffer(b"".join(r[2] for r in rows), dtype=np.float32)
        mat = mat.reshape(len(rows), -1) if rows else np.zeros((0, 1), dtype=np.float32)
        cached = _cache[key] = (stamp, keys, mat)
    return cached[1], cached[2]


def semantic(
    vconn: sqlite3.Connection,
    lang: str,
    query: str,
    *,
    model: str = DEFAULT_MODEL,
    embed: Embedder | None = None,
    limit: int = 20,
    materials: set[int] | None = None,
) -> list[dict]:
    """As páginas mais próximas da pergunta, pelo melhor trecho de cada uma (só destes livros, se dados)."""
    keys, mat = load(vconn, lang, model)
    if materials is not None:
        mask = np.isin(keys[:, 0], list(materials))
        keys, mat = keys[mask], mat[mask]
    if not len(keys):
        return []
    q = (embed or ollama_embedder(model, query=True, timeout=60))([query])[0]
    scores = mat @ q
    order = np.argsort(-scores)
    out: list[dict] = []
    seen: set[tuple[int, int]] = set()
    for i in order:
        key = (int(keys[i][0]), int(keys[i][1]))
        if key in seen:
            continue
        seen.add(key)
        out.append({"material_id": key[0], "page": key[1], "score": float(scores[i])})
        if len(out) >= limit:
            break
    return out


def available(conn: sqlite3.Connection, lang: str) -> bool:
    """Há índice da língua para o modelo configurado?"""
    model = embed_model()
    if not model:
        return False
    vconn = _open(conn)
    if vconn is None:
        return False
    try:
        return vconn.execute("SELECT 1 FROM chunks WHERE model = ? AND lang = ? LIMIT 1", (model, lang)).fetchone() is not None
    finally:
        vconn.close()


def find(
    conn: sqlite3.Connection,
    lang: str,
    query: str,
    *,
    limit: int = 40,
    materials: set[int] | None = None,
    embed: Embedder | None = None,
) -> list[dict]:
    """A busca semântica que o app usa: [] sem índice, com o modelo desligado ou com o Ollama fora."""
    model = embed_model()
    if not model or not query.strip():
        return []
    vconn = _open(conn)
    if vconn is None:
        return []
    try:
        return semantic(vconn, lang, query, model=model, embed=embed, limit=limit, materials=materials)
    except (httpx.HTTPError, sqlite3.Error, ValueError, KeyError):
        return []
    finally:
        vconn.close()


def exact(conn: sqlite3.Connection, lang: str, query: str, *, limit: int = 20) -> list[dict]:
    """A busca exata (a dos temas): a frase inteira no índice FTS, por bm25."""
    from ..learn.topics import search_hits

    return [{"material_id": r["material_id"], "page": r["page"]} for r in search_hits(conn, lang, query, limit)]


def hybrid(
    conn: sqlite3.Connection,
    vconn: sqlite3.Connection,
    lang: str,
    query: str,
    *,
    model: str = DEFAULT_MODEL,
    embed: Embedder | None = None,
    limit: int = 20,
) -> list[dict]:
    """Fusão de rankings (RRF) da busca exata e da semântica."""
    score: dict[tuple[int, int], float] = {}
    for ranking in (
        exact(conn, lang, query, limit=100),
        semantic(vconn, lang, query, model=model, embed=embed, limit=100),
    ):
        for rank, r in enumerate(ranking):
            key = (r["material_id"], r["page"])
            score[key] = score.get(key, 0.0) + 1 / (RRF_K + rank + 1)
    best = sorted(score.items(), key=lambda kv: -kv[1])[:limit]
    return [{"material_id": k[0], "page": k[1], "score": s} for k, s in best]


def phrase_vectors(
    vconn: sqlite3.Connection, texts: list[str], *, model: str = DEFAULT_MODEL, embed: Embedder | None = None
) -> np.ndarray:
    """Os vetores de frases curtas, guardados no arquivo: cada frase é calculada uma vez."""
    known = {}
    for i in range(0, len(texts), 500):
        part = texts[i : i + 500]
        known.update(
            vconn.execute(
                f"SELECT text, vec FROM phrases WHERE model = ? AND text IN ({','.join('?' * len(part))})", (model, *part)
            ).fetchall()
        )
    new = [t for t in dict.fromkeys(texts) if t not in known]
    if new:
        vecs = (embed or ollama_embedder(model, query=True, timeout=60))(new)
        with vconn:
            vconn.executemany(
                "INSERT OR REPLACE INTO phrases (model, text, vec) VALUES (?, ?, ?)",
                [(model, t, v.astype(np.float32).tobytes()) for t, v in zip(new, vecs)],
            )
        known.update((t, v.astype(np.float32).tobytes()) for t, v in zip(new, vecs))
    return np.stack([np.frombuffer(known[t], dtype=np.float32) for t in texts])


def similarity(conn: sqlite3.Connection, a: list[str], b: list[str], *, embed: Embedder | None = None) -> np.ndarray | None:
    """O cosseno entre cada frase de `a` e cada uma de `b` (matriz len(a) x len(b)); None sem o
    índice, com o modelo desligado ou com o Ollama fora."""
    model = embed_model()
    if not model or not a or not b:
        return None
    vconn = _open(conn)
    if vconn is None:
        return None
    try:
        va = phrase_vectors(vconn, a, model=model, embed=embed)
        vb = phrase_vectors(vconn, b, model=model, embed=embed)
        return va @ vb.T
    except (httpx.HTTPError, sqlite3.Error, ValueError, KeyError):
        return None
    finally:
        vconn.close()


def stats(vconn: sqlite3.Connection) -> list[dict]:
    return [
        {"model": r[0], "lang": r[1], "pages": r[2], "chunks": r[3]}
        for r in vconn.execute(
            "SELECT model, lang, COUNT(DISTINCT material_id || ':' || page), COUNT(*) FROM chunks GROUP BY model, lang"
        )
    ]
