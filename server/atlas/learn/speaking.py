"""Fala: ler em voz alta as linhas de uma lição e responder falando nos exercícios de forma.

O reconhecedor de fala local (content/speech.py, o mesmo que transcreve as gravações dos cursos)
transcreve a gravação do estudante na língua estudada, e o código compara o que ele entendeu com
o esperado, palavra por palavra. É um indício de inteligibilidade, não uma nota de pronúncia: uma
palavra não reconhecida pode ser a pronúncia, o ruído da sala ou um limite do reconhecedor (que
escreve o árabe sem vogais curtas, por exemplo). A gravação não é guardada; fica só o que foi
reconhecido.

- read_aloud: uma linha do texto de uma lição (sessão de leitura). A última tentativa de cada
  linha fica na sessão e entra no balanço; cada tentativa é uma resposta aberta na memória
  (exercício "speaking": prática com auxílio, nunca domínio).
- spoken_answer: um exercício de forma (transform, recall, listen) respondido em voz alta,
  corrigido como o escrito (exercises.check_answer) e registrado como resposta dita.
"""

from __future__ import annotations

import json
import sqlite3
import subprocess
from datetime import datetime, timezone
from typing import Callable

from ..content import speech
from ..content.text import search_form
from . import exercises, memory, sessions
from ..i18n import tr

MAX_BYTES = 4_000_000
MAX_SECONDS = 30  # o navegador para a gravação antes disso
OK_SHARE = 0.8  # linha lida: 80% das palavras reconhecidas (iguais ou parecidas)
MAX_SPOKEN = 200

# (gravação, língua) → palavras [[início, fim, palavra, prob], …] e duração
Transcriber = Callable[[bytes, str], tuple[list[list], float]]


class SpeechError(ValueError):
    """A gravação não pôde ser transcrita (sem reconhecedor, áudio ilegível, grande demais)."""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def transcribe(data: bytes, lang: str) -> tuple[list[list], float]:
    ok, reason = speech.available()
    if not ok:
        raise SpeechError(tr("Fala indisponível: {reason}.", reason=reason))
    if not data:
        raise SpeechError(tr("A gravação veio vazia."))
    if len(data) > MAX_BYTES:
        raise SpeechError(tr("A gravação é longa demais."))
    try:
        return speech.transcribe_bytes(data, lang, max_seconds=MAX_SECONDS)
    except (speech.DecodeError, subprocess.TimeoutExpired) as e:
        raise SpeechError(tr("Não deu para ler a gravação ({error}).", error=str(e)[:120])) from e


# ---------------------------------------------------------------- o esperado ↔ o ouvido


def _near_edits(n: int) -> int:
    """Letras de diferença para "parecida": nada em palavras curtas (no árabe sem vogais, duas
    palavras diferentes podem diferir por uma letra)."""
    return 0 if n <= 3 else 1 if n <= 6 else 2 if n <= 10 else n // 4


def strict_key(text: str) -> str:
    """Forma escrita comparável no ditado: sem caixa nem pontuação, mas com acentos e letras
    (å ≠ a, ة ≠ ه); as vogais curtas árabes saem, como em toda a busca."""
    return speech._NONLETTER.sub("", search_form(text).casefold())


def _compare(e: str, h: str, lang: str, es: str | None = None, hs: str | None = None) -> str | None:
    """"ok" (igual), "near" (parecida) ou None. Com as formas estritas (es, hs: ditado), "ok"
    exige a mesma escrita, e a diferença só de acento ou de letra equivalente é "near"."""
    if not e or not h:
        return None
    if es is not None:
        if es == hs:
            return "ok"
        if e == h:
            return "near"  # acento, caixa de letra equivalente (å/a, ة/ه)
        e, h = es, hs
    elif e == h:
        return "ok"
    if lang == "ara" and speech._bare(e) == speech._bare(h):
        return "near"  # com ou sem o artigo
    limit = _near_edits(max(len(e), len(h)))
    if limit and speech._distance(e, h, limit) <= limit:
        return "near"
    return None


_POINTS = {"ok": 2, "near": 1}


def align(expected: str, words: list[list], lang: str, *, strict: bool = False) -> dict:
    """Cada palavra do texto esperado como ok / near / missed (ou skip: números e pontuação, que o
    reconhecedor escreve de outro jeito), com o que foi ouvido no lugar dela.

    Alinhamento por programação dinâmica, permitindo que uma palavra seja ouvida como duas
    (compostos, clíticos) ou duas como uma. `strict` (ditado: as palavras foram escritas pelo
    estudante): acento e letra trocada contam como "near", não como "ok".
    """
    exp = expected.split()
    heard = [w[2] for w in words]
    ek = [speech.match_key(t, lang) for t in exp]
    hk = [speech.match_key(t, lang) for t in heard]
    es = [strict_key(t) for t in exp] if strict else None
    hs = [strict_key(t) for t in heard] if strict else None
    E = [i for i, k in enumerate(ek) if k]
    H = [j for j, k in enumerate(hk) if k]
    n, m = len(E), len(H)
    best = [[0] * (m + 1) for _ in range(n + 1)]
    move: list[list[tuple | None]] = [[None] * (m + 1) for _ in range(n + 1)]
    for i in range(n, -1, -1):
        for j in range(m, -1, -1):
            if i == n and j == m:
                continue
            cands: list[tuple[int, tuple]] = []
            if i < n and j < m:
                for a, b in ((1, 1), (1, 2), (2, 1)):
                    if i + a > n or j + b > m:
                        continue
                    e = "".join(ek[E[x]] for x in range(i, i + a))
                    h = "".join(hk[H[y]] for y in range(j, j + b))
                    strict_pair = (
                        ("".join(es[E[x]] for x in range(i, i + a)), "".join(hs[H[y]] for y in range(j, j + b)))
                        if strict else (None, None)
                    )  # fmt: skip
                    if s := _compare(e, h, lang, *strict_pair):
                        cands.append((best[i + a][j + b] + _POINTS[s] * a, ("pair", a, b, s)))
            if i < n:
                cands.append((best[i + 1][j], ("missed",)))
            if j < m:
                cands.append((best[i][j + 1], ("extra",)))
            best[i][j], move[i][j] = max(cands, key=lambda c: c[0])  # empate: o par vem antes

    status: dict[int, str] = {}
    heard_as: dict[int, str] = {}
    used: set[int] = set()
    i = j = 0
    while i < n or j < m:
        mv = move[i][j]
        if mv[0] == "missed":
            status[E[i]] = "missed"
            i += 1
        elif mv[0] == "extra":
            j += 1
        else:
            _, a, b, s = mv
            said = " ".join(heard[H[y]] for y in range(j, j + b))
            for x in range(i, i + a):
                status[E[x]], heard_as[E[x]] = s, said
            used.update(H[y] for y in range(j, j + b))
            i, j = i + a, j + b

    tokens = [
        {"text": t, "status": status.get(k, "skip"), "heard": heard_as.get(k) if status.get(k) == "near" else None}
        for k, t in enumerate(exp)
    ]
    ok = sum(1 for t in tokens if t["status"] == "ok")
    near = sum(1 for t in tokens if t["status"] == "near")
    share = (ok + near) / n if n else 0.0
    return {
        "tokens": tokens,
        "heard": " ".join(heard),
        "extra": [heard[y] for y in H if y not in used],
        "ok": ok,
        "near": near,
        "missed": n - ok - near,
        "total": n,
        "share": round(share, 2),
        "read": n > 0 and share >= OK_SHARE,
    }


# ---------------------------------------------------------------- leitura em voz alta


def read_aloud(
    conn: sqlite3.Connection, session_id: str, text: int, line: int, data: bytes, *,
    transcriber: Transcriber | None = None,
) -> dict:  # fmt: skip
    """Compara a gravação com uma linha do texto da lição; a última tentativa de cada linha fica
    na sessão (sem fala na gravação, nada é registrado)."""
    row = sessions._open_row(conn, session_id)
    if row["mode"] != "reading":
        raise ValueError(tr("A leitura em voz alta é das lições dos percursos"))
    texts = json.loads(row["activity"]).get("texts") or []
    if not 0 <= text < len(texts) or not 0 <= line < len(texts[text]["lines"]):
        raise ValueError(tr("Linha não encontrada"))
    lang = conn.execute("SELECT lang FROM topics WHERE id = ?", (row["topic_id"],)).fetchone()["lang"]
    words, _ = (transcriber or transcribe)(data, lang)  # fora da transação: o reconhecedor leva um tempo
    result = align(texts[text]["lines"][line]["text"], words, lang) | {"text": text, "line": line}
    if not words:
        return result | {"silent": True, "spoken": spoken_lines(conn, session_id)}
    with sessions._write(conn):
        row = sessions._open_row(conn, session_id)
        spoken = json.loads(row["spoken"])
        prev = next((s for s in spoken if s["text"] == text and s["line"] == line), None)
        entry = {k: result[k] for k in ("text", "line", "tokens", "heard", "share", "read", "total")} | {
            "tries": (prev["tries"] + 1) if prev else 1, "at": _now(),
        }  # fmt: skip
        spoken = [s for s in spoken if s is not prev] + [entry]
        conn.execute(
            "UPDATE sessions SET spoken = ?, updated_at = ? WHERE id = ?",
            (json.dumps(spoken[-MAX_SPOKEN:], ensure_ascii=False), _now(), session_id),
        )
    memory.record_attempt(
        conn, topic_id=row["topic_id"], unit_id=None, exercise="speaking", answer=result["heard"],
        correct=result["read"], session=session_id, mode="reading", spoken=True,
    )  # fmt: skip
    return result | {"spoken": spoken_lines(conn, session_id)}


def spoken_lines(conn: sqlite3.Connection, session_id: str) -> list[dict]:
    r = conn.execute("SELECT spoken FROM sessions WHERE id = ?", (session_id,)).fetchone()
    return json.loads(r["spoken"]) if r else []


# ---------------------------------------------------------------- resposta falada


def spoken_answer(
    conn: sqlite3.Connection, topic_id: int, *, unit_id: int, exercise: str, data: bytes, key: str | None = None,
    try_n: int = 1, session: str | None = None, mode: str = "practice", transcriber: Transcriber | None = None,
) -> dict | None:  # fmt: skip
    if exercise not in memory.WRITTEN:
        raise ValueError(tr("Só os exercícios de forma aceitam resposta falada"))
    t = conn.execute("SELECT lang FROM topics WHERE id = ?", (topic_id,)).fetchone()
    if not t:
        return None
    words, _ = (transcriber or transcribe)(data, t["lang"])
    return exercises.check_answer(
        conn, topic_id, unit_id=unit_id, exercise=exercise, key=key, answer="", try_n=try_n,
        session=session, mode=mode, heard_words=words,
    )  # fmt: skip
