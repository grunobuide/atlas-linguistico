"""Escuta das lições: o trecho da gravação do curso em que cada linha dos textos é dita.

Preparar o áudio da lição transcreve as faixas do curso com o reconhecedor de fala local (o
mesmo da escuta dos temas; as transcrições valem para todas as lições) e procura cada texto nas
palavras reconhecidas. As faixas candidatas são as ligadas à lição, pelo nome do arquivo ou
citadas nas páginas; sem ligação, as do livro, a começar pelas que devem ter a lição pela posição
dela no livro. Achado um texto, só as faixas vizinhas são transcritas para os que faltam.

O código confere tudo:
- um texto é achado quando ao menos 60% das palavras dele aparecem na gravação, na ordem
  (alinhamento local, que tolera palavras trocadas, a mais ou a menos);
- uma linha tem trecho quando metade das palavras dela está no alinhamento (a linha de uma palavra
  só, se ela foi reconhecida igual) e o trecho não é longo demais para a linha;
- dois textos não ficam com o mesmo trecho (um exercício repete falas do diálogo): fica o mais
  parecido.

O trecho é um indício: "O áudio não é deste texto" o põe de lado, e a busca seguinte evita aquele
pedaço da gravação.

Ditado (sessão de leitura): ouvir o trecho de uma linha e escrevê-la. A comparação é a da leitura
em voz alta, mais estrita: acento e letra trocada contam como "quase". A última tentativa de cada
linha fica na sessão e entra no balanço; cada tentativa é uma resposta aberta na memória (exercício
"dictation": prática de escuta com auxílio, nunca domínio, porque as linhas não são exemplos).
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from ..content import audio, speech
from . import lessons, memory, paths, sessions, speaking
from ..i18n import tr

TEXT_SHARE = 0.6  # fração das palavras do texto achadas na ordem para o texto valer
LINE_SHARE = 0.5  # idem, para uma linha ganhar trecho
# ou: a maioria das linhas bem achadas (uma linha estranha, como um quadro de vocabulário copiado
# junto, não derruba o texto)
GOOD_LINE, GOOD_LINES, MIN_GOOD = 0.8, 0.6, 3
MIN_TEXT_WORDS = 4  # textos menores não são procurados (achariam qualquer coisa)
# tamanho máximo do trecho de uma linha de n palavras: os cursos repetem a fala em pedaços, com
# pausas para o estudante repetir ("Jeg heter Håkon. … Jeg heter Håkon. … Og jeg bor…")
LINE_SECONDS = (5.0, 4.0)  # 5 s + 4 s por palavra
LINE_HEARD = (6, 3)  # 6 palavras ouvidas + 3 por palavra
MAX_DICTATED = 200
MAX_ANSWER = 400

# alinhamento local: pontos por palavra do texto achada (igual, parecida), trocada, faltando, e por
# palavra ouvida a mais: barata entre duas linhas (pausa, repetição da linha, narração), cara dentro
# de uma linha
_POINTS = {"ok": 2.0, "near": 1.0}
_SUB, _MISS, _EXTRA_EDGE, _EXTRA = -0.5, -1.0, -0.3, -1.0


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


# ---------------------------------------------------------------- textos da lição


def _non_latin(conn: sqlite3.Connection, topic_id: int) -> bool:
    r = conn.execute(
        "SELECT m.script_coverage FROM topics t JOIN paths p ON p.id = t.path_id "
        "JOIN materials m ON m.id = p.material_id WHERE t.id = ?",
        (topic_id,),
    ).fetchone()
    return bool(r and r["script_coverage"] is not None)


def text_key(text: dict, non_latin: bool) -> str:
    """Identidade de um texto da lição pelas linhas (sobrevive à cópia que a sessão guarda)."""
    joined = "|".join(lessons.line_key(ln["text"], non_latin) for ln in text["lines"])
    return hashlib.sha1(joined.encode()).hexdigest()[:16]


def _tokens(text: dict, lang: str) -> tuple[list[tuple[str, int]], list[int]]:
    """Palavras comparáveis do texto, com a linha de cada uma; e quantas há em cada linha."""
    toks: list[tuple[str, int]] = []
    per_line = []
    for li, ln in enumerate(text["lines"]):
        keys = [k for w in ln["text"].split() if (k := speech.match_key(w, lang))]
        toks += [(k, li) for k in keys]
        per_line.append(len(keys))
    return toks, per_line


# ---------------------------------------------------------------- alinhamento local


def _windows(ek: list[str], hk: list[str], masked: set[int]) -> list[tuple[int, int]]:
    """Pedaços da transcrição com mais palavras do texto: onde vale alinhar."""
    wanted = {k for k in ek if len(k) >= 3}
    anchors = [j for j, k in enumerate(hk) if k in wanted and j not in masked]
    if not anchors:
        return []
    width = 2 * len(ek) + 20
    scored = []
    hi = 0
    for lo, a in enumerate(anchors):
        while hi < len(anchors) and anchors[hi] < a + width:
            hi += 1
        scored.append((len({hk[j] for j in anchors[lo:hi]}), a))
    scored.sort(key=lambda x: (-x[0], x[1]))
    need = max(2, int(0.15 * len(wanted)))
    out: list[tuple[int, int]] = []
    for count, a in scored:
        if count < need or len(out) >= 3:
            break
        span = (max(0, a - 10), min(len(hk), a + width + 10))
        if all(span[1] <= s[0] or span[0] >= s[1] for s in out):
            out.append(span)
    return out


def _local(
    ek: list[str], hk: list[str], lo: int, hi: int, lang: str, masked: set[int], edges: set[int] = frozenset()
) -> dict:  # fmt: skip
    """Melhor alinhamento local (Smith-Waterman) do texto com as palavras ouvidas hk[lo:hi].

    `edges`: posições no texto entre duas linhas (palavras ouvidas a mais custam pouco ali).
    Devolve, para cada palavra do texto alinhada, o pedaço ouvido e o estado (ok, near, sub)."""
    h = hk[lo:hi]
    n, m = len(ek), len(h)
    cache: dict[tuple[str, str], str | None] = {}

    def cmp(e: str, x: str) -> str | None:
        if (e, x) not in cache:
            cache[(e, x)] = speaking._compare(e, x, lang)
        return cache[(e, x)]

    S = [[0.0] * (m + 1) for _ in range(n + 1)]
    B: list[list[tuple | None]] = [[None] * (m + 1) for _ in range(n + 1)]
    best = (0.0, 0, 0)
    for i in range(1, n + 1):
        Si, Sp, Bi = S[i], S[i - 1], B[i]
        extra = _EXTRA_EDGE if i in edges else _EXTRA
        for j in range(1, m + 1):
            v, bp = 0.0, None
            if (x := Sp[j] + _MISS) > v:
                v, bp = x, ("missed", 1, 0, None)
            if (x := Si[j - 1] + extra) > v:
                v, bp = x, ("extra", 0, 1, None)
            for a, b in ((1, 1), (1, 2), (2, 1)):
                if i < a or j < b:
                    continue
                if any(lo + y in masked for y in range(j - b, j)):
                    continue
                st = cmp("".join(ek[i - a : i]), "".join(h[j - b : j]))
                if st:
                    x = S[i - a][j - b] + _POINTS[st] * a
                elif a == b == 1:
                    st, x = "sub", Sp[j - 1] + _SUB
                else:
                    continue
                if x > v:
                    v, bp = x, ("pair", a, b, st)
            Si[j], Bi[j] = v, bp
            if v > best[0]:
                best = (v, i, j)
    pairs: dict[int, tuple[int, int, str]] = {}
    _, i, j = best
    while i > 0 and j > 0 and S[i][j] > 0 and B[i][j]:
        kind, a, b, st = B[i][j]
        if kind == "pair":
            for x in range(i - a, i):
                pairs[x] = (lo + j - b, lo + j - 1, st)
        i, j = i - a, j - b
    return {"score": best[0], "pairs": pairs}


def locate(text: dict, words: list[list], lang: str, *, masked: set[int] = frozenset(), keys=None) -> dict | None:
    """Onde o texto é dito nas palavras ouvidas, linha a linha (ou None, se não é achado).

    {"share": fração das palavras do texto achadas, "start", "end",
     "lines": {li: {"start", "end", "heard", "share"}}}"""
    toks, per_line = _tokens(text, lang)
    ek = [k for k, _ in toks]
    if len(ek) < MIN_TEXT_WORDS or not words:
        return None
    hk = keys if keys is not None else [speech.match_key(w[2], lang) for w in words]
    masked = set(masked)
    line_of = [li for _, li in toks]
    edges = {i for i in range(len(ek) + 1) if i in (0, len(ek)) or line_of[i - 1] != line_of[i]}
    best = None
    for lo, hi in _windows(ek, hk, masked):
        res = _local(ek, hk, lo, hi, lang, masked, edges)
        if best is None or res["score"] > best["score"]:
            best = res
    if not best:
        return None
    pairs = best["pairs"]
    found = sum(1 for _, _, st in pairs.values() if st != "sub")
    share = found / len(ek)

    first_tok: dict[int, int] = {}
    for x, li in enumerate(line_of):
        first_tok.setdefault(li, x)
    spans: dict[int, list[int]] = {}
    for li in first_tok:
        xs = [x for x in range(first_tok[li], first_tok[li] + per_line[li]) if x in pairs]
        if xs:
            spans[li] = [min(pairs[x][0] for x in xs), max(pairs[x][1] for x in xs)]
    ordered = sorted(spans)
    # o trecho de cada linha cresce, sem entrar nas vizinhas, sobre as palavras do começo e do fim que
    # não foram reconhecidas e sobre as repetições da própria linha (o curso diz a fala duas vezes)
    for pos, li in enumerate(ordered):
        a, b = spans[li]
        x0, n_line = first_tok[li], per_line[li]
        own = {ek[x] for x in range(x0, x0 + n_line)}
        lead = next(k for k, x in enumerate(range(x0, x0 + n_line)) if x in pairs)
        trail = next(k for k, x in enumerate(reversed(range(x0, x0 + n_line))) if x in pairs)
        floor = spans[ordered[pos - 1]][1] if pos else -1
        ceil = spans[ordered[pos + 1]][0] if pos + 1 < len(ordered) else len(words)

        def ok(j: int) -> bool:
            return floor < j < ceil and j not in masked

        def mine(j: int) -> bool:
            return ok(j) and hk[j] in own

        while ok(a - 1):
            if lead > 0 or hk[a - 1] in own:
                lead -= hk[a - 1] not in own
                a -= 1
            elif mine(a - 2) and mine(a - 3):  # uma palavra mal reconhecida no meio da repetição
                a -= 3
            else:
                break
        while ok(b + 1):
            if trail > 0 or hk[b + 1] in own:
                trail -= hk[b + 1] not in own
                b += 1
            elif mine(b + 2) and mine(b + 3):
                b += 3
            else:
                break
        spans[li] = [a, b]

    lines: dict[int, dict] = {}
    for li, (a, b) in spans.items():
        x0, n_line = first_tok[li], per_line[li]
        hits = [x for x in range(x0, x0 + n_line) if x in pairs and pairs[x][2] != "sub"]
        line_share = len(hits) / n_line
        if line_share < LINE_SHARE or (n_line == 1 and pairs[x0][2] != "ok"):
            continue
        start, end = words[a][0], words[b][1]
        if end - start > LINE_SECONDS[0] + LINE_SECONDS[1] * n_line or b - a + 1 > LINE_HEARD[0] + LINE_HEARD[1] * n_line:
            continue  # palavras da linha espalhadas demais na gravação
        lines[li] = {
            "start": start, "end": end, "share": round(line_share, 2),
            "heard": " ".join(w[2] for w in words[a : b + 1])[:300],
        }  # fmt: skip
    good = sum(1 for v in lines.values() if v["share"] >= GOOD_LINE)
    if not lines or (share < TEXT_SHARE and (good < MIN_GOOD or good < GOOD_LINES * len(per_line))):
        return None
    return {
        "share": round(share, 2),
        "start": min(v["start"] for v in lines.values()),
        "end": max(v["end"] for v in lines.values()),
        "lines": dict(sorted(lines.items())),
    }


def find_texts(texts: list[dict], transcripts: list[dict], lang: str, *, rejected: dict | None = None) -> dict:
    """Melhor lugar de cada texto entre as transcrições: {índice do texto: resultado + "transcript"}.

    `rejected`: {text_key: [(transcript, start, end)]}, pedaços que o estudante pôs de lado.
    Dois textos não ficam no mesmo pedaço da mesma gravação: fica o mais parecido."""
    rejected = rejected or {}
    keys = {t["key"]: [speech.match_key(w[2], lang) for w in t["words"]] for t in transcripts}
    cands = []
    for ti, text in enumerate(texts):
        best = None
        for t in transcripts:
            spans = [(s, e) for k, s, e in rejected.get(text["key"], []) if k == t["key"]]
            masked = {j for j, w in enumerate(t["words"]) if any(s - 0.5 <= w[0] <= e + 0.5 for s, e in spans)}
            res = locate(text, t["words"], lang, masked=masked, keys=keys[t["key"]])
            if res and (best is None or res["share"] > best["share"]):
                best = res | {"transcript": t["key"]}
        if best:
            cands.append((ti, best))
    cands.sort(key=lambda c: -c[1]["share"])
    out: dict[int, dict] = {}
    for ti, res in cands:
        clash = any(
            o["transcript"] == res["transcript"]
            and min(o["end"], res["end"]) - max(o["start"], res["start"]) > 0.5 * (res["end"] - res["start"])
            for o in out.values()
        )
        if not clash:
            out[ti] = res
    return dict(sorted(out.items()))


# ---------------------------------------------------------------- faixas candidatas


def _lesson_source(conn: sqlite3.Connection, topic_id: int) -> dict:
    t = conn.execute("SELECT kind, lang FROM topics WHERE id = ?", (topic_id,)).fetchone()
    if not t:
        raise LookupError(tr("Lição não encontrada"))
    if t["kind"] != "lesson":
        raise ValueError(tr("O áudio das linhas é das lições dos percursos"))
    return paths.lesson_pages(conn, topic_id) | {"lang": t["lang"]}


def candidates(conn: sqlite3.Connection, root: Path, src: dict) -> tuple[list[sqlite3.Row], bool]:
    """As faixas do curso na ordem de busca, e se são ligadas à lição."""
    mid = src["material_id"]
    audio.index_material(conn, root, mid)
    rows = audio.track_rows(conn, "t.material_id = ? ORDER BY t.ord", (mid,))
    if not rows:
        return [], False
    linked = {t["id"] for t in rows if t["lesson"] == src["lesson"]}
    for p in src["pages"]:
        linked |= {t["id"] for t in (audio.page_audio(conn, root, mid, p) or {}).get("tracks", [])}
    if linked:
        return [r for r in rows if r["id"] in linked], True
    # sem ligação: a lição deve estar na faixa da mesma posição relativa no livro
    lessons_ = sorted(paths.lesson_map(conn, mid))
    rank = lessons_.index(src["lesson"]) if src["lesson"] in lessons_ else 0
    guess = (rank + 0.5) / max(1, len(lessons_)) * len(rows) - 0.5
    order = sorted(range(len(rows)), key=lambda i: (abs(i - guess), i))
    return [rows[i] for i in order], False


def follows(conn: sqlite3.Connection, topic_id: int) -> bool:
    """A lição acabou de ser preparada: o áudio dela vem junto se o estudante já preparou o áudio
    de alguma lição do mesmo percurso (as transcrições já existem; alinhar é rápido)."""
    if not speech.available()[0]:
        return False
    rows = conn.execute(
        "SELECT t2.id FROM topics t JOIN topics t2 ON t2.path_id = t.path_id WHERE t.id = ? AND t.kind = 'lesson'",
        (topic_id,),
    ).fetchall()
    keys = [f"lesson_audio:{r['id']}" for r in rows]
    if not keys:
        return False
    q = ",".join("?" * len(keys))
    return conn.execute(f"SELECT 1 FROM settings WHERE key IN ({q}) LIMIT 1", keys).fetchone() is not None


def _transcript_ok(t: dict | None) -> bool:
    return bool(t and t["words"])


def status(conn: sqlite3.Connection, root: Path, topic_id: int) -> dict:
    """Estado do áudio da lição para a interface (sem transcrever nada)."""
    src = _lesson_source(conn, topic_id)
    rows = audio.track_rows(conn, "t.material_id = ? ORDER BY t.ord", (src["material_id"],))
    ok, reason = speech.available()
    done = conn.execute("SELECT value FROM settings WHERE key = ?", (f"lesson_audio:{topic_id}",)).fetchone()
    return {
        "available": ok,
        "reason": reason,
        "tracks": len(rows),
        "prepared": json.loads(done[0]) if done else None,
    }


# ---------------------------------------------------------------- preparação


def prepare(conn: sqlite3.Connection, root: Path, topic_id: int, *, progress=None) -> dict:
    """Transcreve as faixas candidatas que faltam e guarda o trecho de cada linha achada."""
    ok, reason = speech.available()
    if not ok:
        raise RuntimeError(tr("Reconhecimento de fala indisponível: {reason}", reason=reason))
    src = _lesson_source(conn, topic_id)
    reading = lessons.reading(conn, topic_id)
    if not reading or not reading.get("texts"):
        raise ValueError(tr("A lição ainda não foi preparada"))
    lang, non_latin = src["lang"], _non_latin(conn, topic_id)
    texts = [t | {"key": text_key(t, non_latin)} for t in reading["texts"]]
    rows, linked = candidates(conn, root, src)
    if not rows:
        raise ValueError(tr("O curso não tem gravações"))

    rejected: dict[str, list] = {}
    for r in conn.execute(
        "SELECT text_key, transcript, start, end FROM line_clips WHERE topic_id = ? AND rejected = 1", (topic_id,)
    ):
        rejected.setdefault(r["text_key"], []).append((r["transcript"], r["start"], r["end"]))

    place = {r["id"]: i for i, r in enumerate(sorted(rows, key=lambda r: r["ord"]))}  # posição no disco
    transcripts: dict[int, dict] = {}  # id da faixa → transcrição
    found: dict[int, dict] = {}
    transcribed = 0
    model_loaded = False
    try:
        for r in rows:
            if len(found) == len(texts):
                break
            if found and not linked:
                # achado um texto, o resto da lição está na mesma faixa ou numa vizinha
                hit = {place[i] for i, t in transcripts.items() if any(f["transcript"] == t["key"] for f in found.values())}
                if all(abs(p - place[r["id"]]) > 1 for p in hit):
                    continue
            key = audio.track_key(r)
            t = speech.transcript(conn, key)
            if t is None:
                if not model_loaded:
                    if progress:
                        progress("model", 0, 1)
                    speech.load_model()  # falha aqui (download, CUDA) interrompe antes de marcar faixas
                    model_loaded = True
                if progress:
                    progress("transcribe", transcribed, len(rows))
                t = speech.transcribe_track(conn, root, r, lang)
                transcribed += 1
            if not _transcript_ok(t):
                continue
            transcripts[r["id"]] = t
            if progress:
                progress("align", len(found), len(texts))
            found = find_texts(texts, list(transcripts.values()), lang, rejected=rejected)
    finally:
        if model_loaded:
            speech.release_model()

    now = _now()
    with conn:
        conn.execute("DELETE FROM line_clips WHERE topic_id = ? AND rejected = 0", (topic_id,))
        conn.executemany(
            """INSERT INTO line_clips (topic_id, text_key, line_key, transcript, start, end, heard, share, created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            [(topic_id, texts[ti]["key"], lessons.line_key(texts[ti]["lines"][li]["text"], non_latin), res["transcript"],
              ln["start"], ln["end"], ln["heard"], ln["share"], now)
             for ti, res in found.items() for li, ln in res["lines"].items()],
        )  # fmt: skip
        summary = {
            "at": now,
            "texts": len(texts),
            "found": len(found),
            "lines": sum(len(t["lines"]) for t in texts),
            "with_audio": sum(len(r["lines"]) for r in found.values()),
            "linked": linked,
        }
        conn.execute(
            "INSERT INTO settings(key, value) VALUES(?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (f"lesson_audio:{topic_id}", json.dumps(summary)),
        )
    return summary | {"transcribed": transcribed}


# ---------------------------------------------------------------- trechos para a sessão


def for_texts(conn: sqlite3.Connection, topic_id: int, texts: list[dict]) -> dict:
    """Os trechos dos textos de uma sessão de leitura: {"lines": {"ti:li": trecho},
    "texts": {ti: {"from": id, "to": id, "track", "book", "share"}}}."""
    non_latin = _non_latin(conn, topic_id)
    rows = conn.execute(
        """SELECT c.*, t.file_id, t.entry, m.title AS book FROM line_clips c
           JOIN transcripts t ON t.key = c.transcript JOIN materials m ON m.id = t.material_id
           WHERE c.topic_id = ? AND c.rejected = 0 ORDER BY c.start""",
        (topic_id,),
    ).fetchall()
    by_text: dict[str, dict[str, sqlite3.Row]] = {}
    for r in rows:
        by_text.setdefault(r["text_key"], {}).setdefault(r["line_key"], r)
    titles: dict[str, str | None] = {}
    out_lines: dict[str, dict] = {}
    out_texts: dict[int, dict] = {}
    for ti, text in enumerate(texts):
        clips = by_text.get(text_key(text, non_latin))
        if not clips:
            continue
        first = last = None
        for li, ln in enumerate(text["lines"]):
            c = clips.get(lessons.line_key(ln["text"], non_latin))
            if not c:
                continue
            if c["transcript"] not in titles:
                try:
                    titles[c["transcript"]] = speech.clip_track(conn, c)["title"]
                except LookupError:
                    titles[c["transcript"]] = None
            if titles[c["transcript"]] is None:
                continue  # a gravação mudou: o trecho não vale mais
            out_lines[f"{ti}:{li}"] = {"id": c["id"], "start": c["start"], "end": c["end"], "heard": c["heard"]}
            first = c if first is None or c["start"] < first["start"] else first
            last = c if last is None or c["end"] > last["end"] else last
        if first is not None:
            out_texts[ti] = {
                "from": first["id"], "to": last["id"], "track": titles[first["transcript"]], "book": first["book"],
                "start": first["start"], "end": last["end"],
            }  # fmt: skip
    return {"lines": out_lines, "texts": out_texts}


def segment(conn: sqlite3.Connection, root: Path, clip_id: int, to_id: int | None = None) -> Path:
    """O arquivo do trecho de uma linha, ou de `clip_id` até o fim de `to_id` (o texto inteiro)."""
    a = conn.execute("SELECT * FROM line_clips WHERE id = ?", (clip_id,)).fetchone()
    if not a:
        raise LookupError(tr("trecho não encontrado"))
    end = a["end"]
    if to_id is not None:
        b = conn.execute("SELECT * FROM line_clips WHERE id = ?", (to_id,)).fetchone()
        if not b or b["transcript"] != a["transcript"] or b["topic_id"] != a["topic_id"] or b["end"] < a["start"]:
            raise LookupError(tr("trecho não encontrado"))
        end = b["end"]
    return speech.segment_file(conn, root, a["transcript"], a["start"], end)


def reject_text(conn: sqlite3.Connection, clip_id: int) -> int:
    """"O áudio não é deste texto": põe de lado os trechos do texto naquela gravação."""
    c = conn.execute("SELECT topic_id, text_key, transcript FROM line_clips WHERE id = ?", (clip_id,)).fetchone()
    if not c:
        raise LookupError(tr("trecho não encontrado"))
    with conn:
        cur = conn.execute(
            "UPDATE line_clips SET rejected = 1 WHERE topic_id = ? AND text_key = ? AND transcript = ?",
            (c["topic_id"], c["text_key"], c["transcript"]),
        )
    return cur.rowcount


# ---------------------------------------------------------------- ditado


def dictate(conn: sqlite3.Connection, session_id: str, text: int, line: int, answer: str) -> dict:
    """Confere a linha escrita de ouvido; a última tentativa de cada linha fica na sessão."""
    answer = " ".join(str(answer or "").split())[:MAX_ANSWER]
    if not answer:
        raise ValueError("Escreva o que ouviu")
    row = sessions._open_row(conn, session_id)
    if row["mode"] != "reading":
        raise ValueError(tr("O ditado é das lições dos percursos"))
    texts = json.loads(row["activity"]).get("texts") or []
    if not 0 <= text < len(texts) or not 0 <= line < len(texts[text]["lines"]):
        raise ValueError(tr("Linha não encontrada"))
    lang = conn.execute("SELECT lang FROM topics WHERE id = ?", (row["topic_id"],)).fetchone()["lang"]
    if f"{text}:{line}" not in for_texts(conn, row["topic_id"], texts)["lines"]:
        raise ValueError(tr("Essa linha não tem trecho da gravação"))
    typed = [[0, 0, w, 1.0] for w in answer.split()]
    result = speaking.align(texts[text]["lines"][line]["text"], typed, lang, strict=True)
    result["right"] = result["total"] > 0 and result["ok"] == result["total"]
    with sessions._write(conn):
        row = sessions._open_row(conn, session_id)
        done = json.loads(row["dictation"])
        prev = next((d for d in done if d["text"] == text and d["line"] == line), None)
        entry = {
            "text": text, "line": line, "answer": answer, "tokens": result["tokens"], "share": result["share"],
            "total": result["total"], "ok": result["ok"], "near": result["near"], "right": result["right"],
            "tries": (prev["tries"] + 1) if prev else 1, "at": _now(),
        }  # fmt: skip
        done = [d for d in done if d is not prev] + [entry]
        conn.execute(
            "UPDATE sessions SET dictation = ?, updated_at = ? WHERE id = ?",
            (json.dumps(done[-MAX_DICTATED:], ensure_ascii=False), _now(), session_id),
        )
    memory.record_attempt(
        conn, topic_id=row["topic_id"], unit_id=None, exercise="dictation", answer=answer,
        correct=result["right"], session=session_id, mode="reading",
    )  # fmt: skip
    return {"result": entry, "dictation": done}
