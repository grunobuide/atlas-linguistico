"""Escuta: os trechos das gravações em que os exemplos de um tema são ditos.

Para cada exemplo, as faixas candidatas são as ligadas à página de origem (a página cita a
faixa, ou é da mesma lição); sem ligação, todas as faixas do livro. Preparar a escuta transcreve
as faixas que faltam e procura a forma de cada exemplo nas palavras reconhecidas: primeiro nas
faixas ligadas, depois nas outras faixas transcritas do mesmo livro e, por fim, nas gravações
já transcritas de outros livros da língua (para treinar o ouvido, vale qualquer gravação da forma).

Um trecho é só um indício: o estudante pode marcar "o trecho não tem essa forma", e o próximo
trecho guardado (se houver) passa a ser usado.
"""

from __future__ import annotations

import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from ..content import audio, speech
from .topics import list_units
from ..i18n import tr


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _candidates(conn: sqlite3.Connection, root: Path, units: list[dict]) -> dict[int, tuple[list, bool]]:
    """unit_id → (faixas candidatas, ligadas à página?)."""
    out: dict[int, tuple[list, bool]] = {}
    by_material: dict[int, list] = {}
    pages: dict[tuple[int, int], dict | None] = {}
    for u in units:
        mid, page = u["source"]["material_id"], u["source"]["page"]
        if mid is None or page is None:
            continue
        if mid not in by_material:
            audio.index_material(conn, root, mid)
            by_material[mid] = audio.track_rows(conn, "t.material_id = ? ORDER BY t.ord", (mid,))
        if not by_material[mid]:
            continue
        if (mid, page) not in pages:
            pages[(mid, page)] = audio.page_audio(conn, root, mid, page)
        linked_ids = {t["id"] for t in (pages[(mid, page)] or {}).get("tracks", [])}
        if linked_ids:
            out[u["id"]] = ([r for r in by_material[mid] if r["id"] in linked_ids], True)
        else:
            out[u["id"]] = (by_material[mid], False)
    return out


def status(conn: sqlite3.Connection, root: Path, topic_id: int) -> dict:
    units = list_units(conn, topic_id)
    cands = _candidates(conn, root, units)
    keys = {audio.track_key(r) for rows, _ in cands.values() for r in rows}
    done = set()
    if keys:
        q = ",".join("?" * len(keys))
        done = {r[0] for r in conn.execute(f"SELECT key FROM transcripts WHERE key IN ({q})", list(keys))}
    ok, reason = speech.available()
    with_clip = conn.execute(
        """SELECT COUNT(DISTINCT c.unit_id) FROM clips c JOIN units u ON u.id = c.unit_id
           WHERE u.topic_id = ? AND u.hidden = 0 AND c.rejected = 0""",
        (topic_id,),
    ).fetchone()[0]
    searched = conn.execute("SELECT value FROM settings WHERE key = ?", (f"listening:{topic_id}",)).fetchone()
    return {
        "available": ok,
        "reason": reason,
        "units": len(units),
        "with_audio": len(cands),
        "tracks": len(keys),
        "transcribed": len(done),
        "with_clip": with_clip,
        "searched": searched is not None,
        # exemplos que chegaram ("buscar mais") depois da última busca nas gravações
        "new_units": sum(1 for u in units if u["id"] in cands and searched and u["created_at"] > searched[0]),
    }  # fmt: skip


def _search_unit(
    conn: sqlite3.Connection, unit: dict, lang: str, tracks: list, linked: bool, cache: dict
) -> list[dict]:
    """Trechos da forma nas faixas candidatas; sem nenhum, nas outras já transcritas."""

    def transcript(key: str) -> dict | None:
        if key not in cache:
            cache[key] = speech.transcript(conn, key)
        return cache[key]

    keys = list(dict.fromkeys(audio.track_key(r) for r in tracks))

    def search(keys: list[str], linked: bool) -> list[dict]:
        out = []
        for key in keys:
            t = transcript(key)
            if t and t["words"]:
                out += [h | {"transcript": key, "linked": linked} for h in speech.find_form(t["words"], unit["text"], lang)]
        return out

    # faixas ligadas à página → outras faixas do livro → gravações de outros livros da língua
    found = search(keys, linked)
    for where, params in (
        ("material_id = ?", [unit["source"]["material_id"]]),
        ("material_id <> ? AND lang = ?", [unit["source"]["material_id"], speech.WHISPER_LANG.get(lang, lang)]),
    ):
        if found:
            break
        rows = conn.execute(f"SELECT key FROM transcripts WHERE {where} AND words IS NOT NULL ORDER BY key", params)
        found = search([r["key"] for r in rows if r["key"] not in keys], False)
    found.sort(key=lambda h: (-h["score"], not h["linked"], -h["prob"]))
    return found[: speech.MAX_CLIPS + 2]  # sobra para quando um trecho rejeitado volta a ser achado


def prepare(conn: sqlite3.Connection, root: Path, topic_id: int, *, progress=None, force: bool = False) -> dict:
    """Transcreve as faixas candidatas que faltam e guarda os trechos de cada exemplo."""
    ok, reason = speech.available()
    if not ok:
        raise RuntimeError(tr("Reconhecimento de fala indisponível: {reason}", reason=reason))
    t = conn.execute("SELECT lang FROM topics WHERE id = ?", (topic_id,)).fetchone()
    if not t:
        raise LookupError(tr("tema não encontrado"))
    lang = t["lang"]
    units = list_units(conn, topic_id)
    cands = _candidates(conn, root, units)

    todo: dict[str, sqlite3.Row] = {}
    for rows, _ in cands.values():
        for r in rows:
            todo.setdefault(audio.track_key(r), r)
    if not force:
        q = ",".join("?" * len(todo))
        have = {r[0] for r in conn.execute(f"SELECT key FROM transcripts WHERE key IN ({q})", list(todo))} if todo else set()
        todo = {k: r for k, r in todo.items() if k not in have}

    errors = 0
    try:
        if todo:
            if progress:
                progress("model", 0, 1)
            speech.load_model()  # falha aqui (download, CUDA) interrompe antes de marcar faixas
        for i, r in enumerate(todo.values(), start=1):
            if progress:
                progress("transcribe", i - 1, len(todo))
            res = speech.transcribe_track(conn, root, r, lang, force=force)
            errors += bool(res and res["error"])
        if progress:
            progress("transcribe", len(todo), len(todo))
    finally:
        speech.release_model()

    by_id = {u["id"]: u for u in units}
    cache: dict[str, dict | None] = {}
    found_units = 0
    with conn:
        conn.execute(
            "DELETE FROM clips WHERE rejected = 0 AND unit_id IN (SELECT id FROM units WHERE topic_id = ?)",
            (topic_id,),
        )
    for i, (uid, (rows, linked)) in enumerate(cands.items(), start=1):
        if progress:
            progress("search", i, len(cands))
        hits = _search_unit(conn, by_id[uid], lang, rows, linked, cache)
        found_units += bool(hits)
        with conn:
            conn.executemany(
                """INSERT OR IGNORE INTO clips (unit_id, transcript, start, end, heard, score, prob, linked, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                [(uid, h["transcript"], h["start"], h["end"], h["heard"], h["score"], h["prob"], int(h["linked"]), _now())
                 for h in hits],
            )  # fmt: skip
    with conn:
        conn.execute(
            "INSERT INTO settings(key, value) VALUES(?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (f"listening:{topic_id}", _now()),
        )
    return {"transcribed": len(todo), "errors": errors, "units": len(cands), "with_clip": found_units}


# ---------------------------------------------------------------- trechos para a interface


def best_clips(conn: sqlite3.Connection, unit_ids: list[int]) -> dict[int, dict]:
    """Melhor trecho não rejeitado de cada exemplo."""
    if not unit_ids:
        return {}
    q = ",".join("?" * len(unit_ids))
    out: dict[int, dict] = {}
    rows = conn.execute(
        f"""SELECT c.*, t.file_id, t.entry, m.title AS book FROM clips c
            JOIN transcripts t ON t.key = c.transcript JOIN materials m ON m.id = t.material_id
            WHERE c.unit_id IN ({q}) AND c.rejected = 0
            ORDER BY c.unit_id, c.score DESC, c.linked DESC, c.prob DESC""",
        unit_ids,
    ).fetchall()
    titles: dict[str, str | None] = {}
    for c in rows:
        if c["unit_id"] in out:
            continue
        if c["transcript"] not in titles:
            try:
                titles[c["transcript"]] = speech.clip_track(conn, c)["title"]
            except LookupError:
                titles[c["transcript"]] = None
        if titles[c["transcript"]] is None:
            continue  # a gravação mudou: o trecho não vale mais
        out[c["unit_id"]] = {
            "id": c["id"],
            "track": titles[c["transcript"]],
            "book": c["book"],
            "start": c["start"],
            "end": c["end"],
            "heard": c["heard"],
            "score": c["score"],
            "linked": bool(c["linked"]),
        }
    return out


def attach(conn: sqlite3.Connection, items: list[dict], key: str = "unit_id") -> None:
    clips = best_clips(conn, [it[key] for it in items if it.get(key) is not None])
    for it in items:
        if it.get(key) in clips:
            it["clip"] = clips[it[key]]


def set_rejected(conn: sqlite3.Connection, clip_id: int, rejected: bool) -> dict | None:
    with conn:
        cur = conn.execute("UPDATE clips SET rejected = ? WHERE id = ?", (int(rejected), clip_id))
    if not cur.rowcount:
        return None
    unit_id = conn.execute("SELECT unit_id FROM clips WHERE id = ?", (clip_id,)).fetchone()[0]
    return {"id": clip_id, "rejected": rejected, "next": best_clips(conn, [unit_id]).get(unit_id)}
