"""Língua de apoio (Fase 15): a língua em que o tutor explica e traduz.

Sem escolha própria (configuração `support_lang`), é a da interface (`ui_lang`); sem nenhuma
das duas, a língua padrão das mensagens (i18n.default()).

O que o tutor escreve fica guardado na língua de apoio de quando foi feito: o tema marca a sua
(`topics.support_lang`: o nome, o resumo e os traços; os significados, rótulos e glosas do
vocabulário; os pontos de uma lição; as traduções das linhas, as perguntas e a escrita da
leitura; os enunciados da investigação), o percurso de tema a dele (`paths.support_lang`: o nome,
o resumo e os passos), o balanço a dele (`sessions.summary_lang`) e cada glosa a sua
(`glosses.lang`). Trocar a língua de apoio põe na fila a tarefa "support" (prepare/run), que
traduz o que falta: para um tema, um percurso ou um balanço, um dicionário {texto original:
tradução} em `support_texts`, aplicado na leitura (localize_*, title); para as glosas, uma linha
nova na língua. Enquanto a tradução não existe, vale o original. Montar um tema (ou planejar um
percurso) de novo o traz para a língua de apoio atual (adopt).

O nome de uma lição ("Lição 3 · …") e o pedido dela são do Isogloss, não do tutor: refeitos na
língua da interface a cada leitura.
"""

from __future__ import annotations

import json
import re
import sqlite3
from datetime import datetime, timezone

from .. import i18n
from ..db import get_setting
from ..i18n import N_, tr

# o nome de cada língua de apoio dentro dos prompts (escritos em português) e, traduzido,
# na interface (support_label)
NAMES = {"en": N_("inglês"), "pt": N_("português"), "es": N_("espanhol")}
# a língua de apoio dentro dos prompts: eles dizem «apoio» onde ela vai (voice)
TOKEN = "«apoio»"
PROMPT_NAMES = {"en": "inglês", "pt": "português brasileiro", "es": "espanhol"}
BATCH = 60  # textos por chamada ao modelo
MAX_TEXT = 2000  # o que vai ao modelo de cada texto (a chave é o texto inteiro)

SYSTEM = """Você traduz os textos de apoio de um aplicativo de estudo de línguas: significados de \
palavras, traduções de frases, perguntas, respostas esperadas, enunciados de atividades e balanços \
de sessões escritos por um tutor.

Traduza cada texto para a língua pedida, com o mesmo sentido, registro e tamanho. Não traduza as \
formas da língua estudada citadas no texto (palavras em outra escrita, entre aspas ou em itálico), \
nem nomes próprios, siglas e rótulos gramaticais abreviados (ERG, PL, 3sg). Quando um item traz \
`original` (a frase ou a palavra na língua estudada), traduza a partir do sentido dela: o texto é \
a tradução que já existe numa outra língua. Não acrescente comentários. Devolva um item por texto, \
com o mesmo n."""

SCHEMA = {
    "type": "object",
    "properties": {
        "items": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {"n": {"type": "integer"}, "text": {"type": "string"}},
                "required": ["n", "text"],
            },
        }
    },
    "required": ["items"],
}


def support_lang(conn: sqlite3.Connection) -> str:
    return (
        i18n.valid(get_setting(conn, "support_lang"))
        or i18n.valid(get_setting(conn, "ui_lang"))
        or i18n.default()
    )


def support_name(conn: sqlite3.Connection) -> str:
    return NAMES[support_lang(conn)]


def support_label(conn: sqlite3.Connection) -> str:
    """A língua de apoio dita na língua da interface (\"português\", \"Portuguese\")."""
    return tr(NAMES[support_lang(conn)])


def voice(text: str, lang: str | None) -> str:
    """O prompt (escrito em português) com a língua de apoio no lugar de «apoio»."""
    return text.replace(TOKEN, PROMPT_NAMES[i18n.valid(lang) or i18n.SOURCE]) if text else text


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


# ---------------------------------------------------------------- leitura: o dicionário da língua atual


def _strings(conn: sqlite3.Connection, kind: str, ref, base: str | None) -> dict | None:
    """O dicionário {original: tradução} da língua de apoio atual; None quando o conteúdo já
    está nela ({} quando a tradução ainda não foi feita: vale o original)."""
    lang = support_lang(conn)
    if not base or base == lang:
        return None
    row = conn.execute(
        "SELECT data FROM support_texts WHERE kind = ? AND ref = ? AND lang = ?", (kind, str(ref), lang)
    ).fetchone()
    return json.loads(row["data"]) if row else {}


def topic_strings(conn: sqlite3.Connection, topic_id: int) -> dict | None:
    row = conn.execute("SELECT support_lang FROM topics WHERE id = ?", (topic_id,)).fetchone()
    return _strings(conn, "topic", topic_id, row["support_lang"] if row else None)


def session_strings(conn: sqlite3.Connection, session_id: str) -> dict | None:
    row = conn.execute("SELECT summary_lang FROM sessions WHERE id = ?", (session_id,)).fetchone()
    return _strings(conn, "session", session_id, row["summary_lang"] if row else None)


def path_strings(conn: sqlite3.Connection, path_id: int) -> dict | None:
    row = conn.execute("SELECT kind, support_lang FROM paths WHERE id = ?", (path_id,)).fetchone()
    return _strings(conn, "path", path_id, row["support_lang"] if row and row["kind"] == "topic" else None)


def _tx(d: dict | None, s):
    return d.get(s, s) if d and isinstance(s, str) and s else s


localize_text = _tx  # um texto do tutor, com o dicionário de topic_strings/session_strings


# o nome do tema de uma lição ("Lição 3 · Título no livro") e o pedido dela ("Lição 3 de Livro"):
# guardados na língua da interface de quando foram criados, refeitos na leitura
_LESSON = re.compile(r"^(?:Lição|Lesson|Lección) (\d+)(?: · (.+))?$")
_LESSON_OF = re.compile(r"^(?:Lição|Lesson|Lección) (\d+) (?:de|of) (.+)$")


def bare_lesson_title(text: str | None) -> bool:
    """O nome de lição sem o título do livro ("Lição 3"), em qualquer das línguas."""
    m = _LESSON.match(text or "")
    return bool(m) and not m[2]


def title(conn: sqlite3.Connection, topic_id: int | None, text: str | None) -> str | None:
    """O nome de um tema na língua atual: o de uma lição refeito, o do tutor traduzido."""
    if m := _LESSON.match(text or ""):
        return tr("Lição {n} · {title}", n=int(m[1]), title=m[2]) if m[2] else tr("Lição {n}", n=int(m[1]))
    return _tx(topic_strings(conn, topic_id), text) if topic_id and text else text


def path_title(conn: sqlite3.Connection, path_id: int | None, text: str | None) -> str | None:
    """O nome de um percurso: o de um livro fica; o de um percurso de tema é do tutor."""
    return _tx(path_strings(conn, path_id), text) if path_id and text else text


def localize_topic(conn: sqlite3.Connection, t: dict) -> dict:
    """Nome, resumo, pedido (de uma lição) e traços de um tema (o dicionário de _topic)."""
    if (m := _LESSON_OF.match(t.get("request") or "")) and t.get("kind") == "lesson":
        t["request"] = tr("Lição {n} de {book}", n=int(m[1]), book=m[2])
    if _LESSON.match(t.get("title") or ""):
        t["title"] = title(conn, None, t["title"])
    d = _strings(conn, "topic", t["id"], t.get("support_lang"))
    if d:
        t["title"], t["summary"] = _tx(d, t.get("title")), _tx(d, t.get("summary"))
        for f in t.get("features") or []:
            f["label"], f["hint"] = _tx(d, f.get("label")), _tx(d, f.get("hint"))
    return t


def localize_units(d: dict | None, units: list[dict]) -> list[dict]:
    if d:
        for u in units:
            for k in ("translation", "note", "label", "gloss", "doubt"):
                if k in u:
                    u[k] = _tx(d, u[k])
            if isinstance(u.get("related"), dict):
                u["related"]["label"] = _tx(d, u["related"].get("label"))
            if isinstance(u.get("features"), dict):
                u["features"] = {k: _tx(d, v) for k, v in u["features"].items()}
    return units


def localize_points(d: dict | None, points: list[dict]) -> list[dict]:
    """Os pontos de uma lição (lesson_points): nome, regra e as traduções dos exemplos."""
    if d:
        for p in points:
            p["title"], p["summary"] = _tx(d, p.get("title")), _tx(d, p.get("summary"))
            for ex in p.get("examples") or []:
                ex["translation"] = _tx(d, ex.get("translation"))
    return points


def localize_path(d: dict | None, p: dict) -> dict:
    """Um percurso de tema (topic_paths.get): nome, resumo e os passos."""
    if d:
        p["title"], p["summary"] = _tx(d, p.get("title")), _tx(d, p.get("summary"))
        for s in p.get("steps") or []:
            for k in ("title", "request", "why"):
                s[k] = _tx(d, s.get(k))
    return p


def localize_reading(d: dict | None, content: dict | None) -> dict | None:
    """A leitura de uma lição (ou a cópia dela numa sessão): traduções, perguntas e escrita."""
    if not d or not content:
        return content
    for t in content.get("texts") or []:
        for ln in t.get("lines") or []:
            ln["translation"] = _tx(d, ln.get("translation"))
    for q in content.get("questions") or []:
        q["question"], q["answer"] = _tx(d, q.get("question")), _tx(d, q.get("answer"))
    if isinstance(content.get("writing"), dict):
        content["writing"]["instruction"] = _tx(d, content["writing"].get("instruction"))
    if content.get("steps"):
        localize_steps(d, content["steps"])
    return content


def localize_steps(d: dict | None, steps: list[dict] | None) -> list[dict] | None:
    """As etapas de uma investigação ou de uma leitura (e as que o balanço leu)."""
    if d and steps:
        for st in steps:
            for k in ("title", "instruction", "answer", "expected"):
                if k in st:
                    st[k] = _tx(d, st[k])
            if isinstance(st.get("hints"), list):
                st["hints"] = [_tx(d, h) for h in st["hints"]]
    return steps


def localize_summary(d: dict | None, summary: dict | None) -> dict | None:
    if d and summary:
        for items in summary.values():
            for it in items if isinstance(items, list) else []:
                if isinstance(it, dict):
                    it["text"] = _tx(d, it.get("text"))
    return summary


# ---------------------------------------------------------------- os textos a traduzir


def _topic_texts(conn: sqlite3.Connection, topic_id: int) -> list[dict]:
    """Os textos do tutor de um tema, na língua em que foram feitos: [{text, original?}]."""
    out: list[dict] = []

    def add(text, original=None) -> None:
        if isinstance(text, str) and text.strip():
            out.append({"text": text} | ({"original": original[:MAX_TEXT]} if original else {}))

    t = conn.execute("SELECT title, summary, features FROM topics WHERE id = ?", (topic_id,)).fetchone()
    if not t:
        return out
    if not _LESSON.match(t["title"] or ""):
        add(t["title"])
    add(t["summary"])
    for f in json.loads(t["features"] or "[]"):
        add(f.get("label"))
        add(f.get("hint"))
    for u in conn.execute(
        "SELECT text, translation, note, label, gloss, doubt, related, features FROM units WHERE topic_id = ?", (topic_id,)
    ):
        add(u["translation"], u["text"])
        add(u["gloss"], u["text"])
        for k in ("note", "label", "doubt"):
            add(u[k])
        add((json.loads(u["related"]) if u["related"] else {}).get("label"))
        for v in json.loads(u["features"] or "{}").values():
            add(v)
    # os pontos de uma lição (learn/lesson_points.py)
    for p in conn.execute("SELECT title, summary, examples FROM lesson_points WHERE topic_id = ?", (topic_id,)):
        add(p["title"])
        add(p["summary"])
        for ex in json.loads(p["examples"] or "[]"):
            add(ex.get("translation"), ex.get("text"))
    for a in conn.execute("SELECT kind, content FROM activities WHERE topic_id = ?", (topic_id,)):
        c = json.loads(a["content"])
        for t in c.get("texts") or []:
            for ln in t.get("lines") or []:
                add(ln.get("translation"), ln.get("text"))
        for q in c.get("questions") or []:
            add(q.get("question"))
            add(q.get("answer"))
        add((c.get("writing") or {}).get("instruction"))
        for st in c.get("steps") or []:
            for k in ("title", "instruction", "answer"):
                add(st.get(k))
            for h in st.get("hints") or []:
                add(h)
    return out


def _session_texts(conn: sqlite3.Connection, session_id: str) -> list[dict]:
    row = conn.execute("SELECT summary FROM sessions WHERE id = ?", (session_id,)).fetchone()
    summary = json.loads(row["summary"]) if row and row["summary"] else {}
    return [
        {"text": it["text"]}
        for items in summary.values() if isinstance(items, list)
        for it in items if isinstance(it, dict) and isinstance(it.get("text"), str) and it["text"].strip()
    ]  # fmt: skip


def _path_texts(conn: sqlite3.Connection, path_id: int) -> list[dict]:
    """Os textos do tutor de um percurso de tema: o nome, o resumo e os passos."""
    p = conn.execute("SELECT title, summary FROM paths WHERE id = ?", (path_id,)).fetchone()
    texts = [p["title"], p["summary"]] if p else []
    for s in conn.execute("SELECT title, request, why FROM path_steps WHERE path_id = ?", (path_id,)):
        texts += [s["title"], s["request"], s["why"]]
    return [{"text": x} for x in texts if isinstance(x, str) and x.strip()]


def _todo(conn: sqlite3.Connection, lang: str) -> dict:
    """O que falta na língua: temas, percursos de tema e balanços feitos em outra, sem
    tradução, e glosas. Uma lição sem conteúdo não tem o que traduzir (o nome é refeito)."""
    topics = [
        r["id"]
        for r in conn.execute(
            """SELECT t.id FROM topics t
               WHERE t.support_lang != ?
                 AND (t.kind != 'lesson'
                      OR EXISTS (SELECT 1 FROM units u WHERE u.topic_id = t.id)
                      OR EXISTS (SELECT 1 FROM activities a WHERE a.topic_id = t.id)
                      OR EXISTS (SELECT 1 FROM lesson_points p WHERE p.topic_id = t.id))
                 AND NOT EXISTS (SELECT 1 FROM support_texts s
                                 WHERE s.kind = 'topic' AND s.ref = CAST(t.id AS TEXT) AND s.lang = ?)
               ORDER BY t.updated_at DESC""",
            (lang, lang),
        )
    ]
    paths = [
        r["id"]
        for r in conn.execute(
            """SELECT p.id FROM paths p
               WHERE p.kind = 'topic' AND p.status = 'ready' AND p.support_lang != ?
                 AND NOT EXISTS (SELECT 1 FROM support_texts s
                                 WHERE s.kind = 'path' AND s.ref = CAST(p.id AS TEXT) AND s.lang = ?)
               ORDER BY p.updated_at DESC""",
            (lang, lang),
        )
    ]
    sessions = [
        r["id"]
        for r in conn.execute(
            """SELECT s.id FROM sessions s
               WHERE s.summary IS NOT NULL AND COALESCE(s.summary_lang, 'pt') != ?
                 AND NOT EXISTS (SELECT 1 FROM support_texts x WHERE x.kind = 'session' AND x.ref = s.id AND x.lang = ?)
               ORDER BY s.ended_at DESC""",
            (lang, lang),
        )
    ]
    glosses = [
        (r["topic_id"], r["key"])
        for r in conn.execute(
            """SELECT DISTINCT g.topic_id, g.key FROM glosses g
               WHERE NOT EXISTS (SELECT 1 FROM glosses h WHERE h.topic_id = g.topic_id AND h.key = g.key AND h.lang = ?)""",
            (lang,),
        )
    ]
    return {"topics": topics, "paths": paths, "sessions": sessions, "glosses": glosses}


def pending(conn: sqlite3.Connection, lang: str | None = None) -> int:
    todo = _todo(conn, lang or support_lang(conn))
    return len(todo["topics"]) + len(todo["paths"]) + len(todo["sessions"]) + len(todo["glosses"])


# ---------------------------------------------------------------- a tarefa "support"


def _echoed(batch: list[dict], got: dict[str, str]) -> bool:
    """O modelo devolveu o lote sem traduzir: a maioria das frases (3 palavras ou mais) veio igual."""
    long = [it["text"] for it in batch if len(it["text"].split()) >= 3 and it["text"] in got]
    same = [t for t in long if " ".join(t.split()) == got[t]]
    return len(long) >= 2 and len(same) >= 0.6 * len(long)


def translate(llm, items: list[dict], lang: str) -> dict[str, str]:
    """{texto: tradução} dos itens, em lotes; o que o modelo não devolve fica de fora. Um lote
    devolvido sem tradução (alguns modelos locais copiam o original) é pedido de novo uma vez;
    se vier igual outra vez, as frases copiadas ficam de fora."""
    target = NAMES[lang]
    out: dict[str, str] = {}
    unique = list({it["text"]: it for it in items}.values())
    for start in range(0, len(unique), BATCH):
        batch = unique[start : start + BATCH]
        user = (
            f"Traduza para o {target}. Devolva {len(batch)} itens.\n\n"
            + json.dumps([{"n": i} | it | {"text": it["text"][:MAX_TEXT]} for i, it in enumerate(batch, 1)],
                         ensure_ascii=False, indent=1)
        )
        for attempt in range(2):
            got: dict[str, str] = {}
            data = llm(SYSTEM, user, SCHEMA)
            for it in data.get("items") or []:
                n, text = (it.get("n"), it.get("text")) if isinstance(it, dict) else (None, None)
                if isinstance(n, int) and 1 <= n <= len(batch) and isinstance(text, str) and text.strip():
                    got[batch[n - 1]["text"]] = " ".join(text.split())[:MAX_TEXT]
            if not _echoed(batch, got):
                break
            if attempt == 0:
                user += f"\n\nAtenção: escreva cada texto em {target}; não copie o original."
            else:
                got = {k: v for k, v in got.items() if " ".join(k.split()) != v}
        out.update(got)
    return out


def _store(conn: sqlite3.Connection, kind: str, ref, lang: str, data: dict, model: str | None) -> None:
    with conn:
        conn.execute(
            "INSERT INTO support_texts (kind, ref, lang, data, model, created_at) VALUES (?, ?, ?, ?, ?, ?) "
            "ON CONFLICT (kind, ref, lang) DO UPDATE SET data = excluded.data, model = excluded.model, "
            "created_at = excluded.created_at",
            (kind, str(ref), lang, json.dumps(data, ensure_ascii=False), model, _now()),
        )


def run(conn: sqlite3.Connection, lang: str, *, llm, model_label: str | None = None, progress=None) -> dict:
    """Traduz para `lang` o que falta (a tarefa "support"): temas, percursos, balanços e glosas."""
    progress = progress or (lambda *_: None)
    todo = _todo(conn, lang)
    total = len(todo["topics"]) + len(todo["paths"]) + len(todo["sessions"]) + (1 if todo["glosses"] else 0)
    done = 0
    untranslated = 0

    def one(kind: str, ref, texts: list[dict]) -> None:
        """Sem nenhuma tradução (o modelo só copiou), nada é guardado: fica para a próxima vez."""
        nonlocal untranslated
        d = translate(llm, texts, lang)
        if texts and not any(" ".join(k.split()) != v for k, v in d.items()):
            untranslated += 1
            return
        _store(conn, kind, ref, lang, d, model_label)

    for tid in todo["topics"]:
        progress("topics", done, total)
        one("topic", tid, _topic_texts(conn, tid))
        done += 1
    for pid in todo["paths"]:
        progress("paths", done, total)
        one("path", pid, _path_texts(conn, pid))
        done += 1
    for sid in todo["sessions"]:
        progress("sessions", done, total)
        one("session", sid, _session_texts(conn, sid))
        done += 1
    if todo["glosses"]:
        progress("glosses", done, total)
        rows = []
        for tid, key in todo["glosses"]:
            r = conn.execute(
                "SELECT data FROM glosses WHERE topic_id = ? AND key = ? ORDER BY created_at DESC LIMIT 1", (tid, key)
            ).fetchone()
            rows.append((tid, key, json.loads(r["data"])))
        items = [{"text": g[f], "original": g.get("form") or g.get("word") or ""}
                 for _, _, g in rows for f in ("translation", "note") if g.get(f)]  # fmt: skip
        d = translate(llm, items, lang)
        with conn:
            for tid, key, g in rows:
                g = g | {f: _tx(d, g.get(f)) for f in ("translation", "note")}
                conn.execute(
                    "INSERT OR IGNORE INTO glosses (topic_id, key, lang, data, model, created_at) VALUES (?, ?, ?, ?, ?, ?)",
                    (tid, key, lang, json.dumps(g, ensure_ascii=False), model_label, _now()),
                )
        done += 1
    progress("done", total, total)
    return {"lang": lang} | {k: len(v) for k, v in todo.items()} | {"untranslated": untranslated}


def prepare(conn: sqlite3.Connection) -> dict | None:
    """Põe na fila a tradução do que falta na língua de apoio atual (com um modelo real)."""
    from .. import jobs
    from ..ai import providers
    from ..ai.errors import ProviderError
    from ..config import get_settings

    lang = support_lang(conn)
    if not pending(conn, lang):
        return None
    try:
        providers.JsonModel(conn, get_settings()).close()
    except ProviderError:
        return None  # mock: traduzir exige um modelo; vale o original
    return jobs.enqueue(conn, "support", {"lang": lang})


def adopt(conn: sqlite3.Connection, topic_id: int) -> None:
    """Antes de montar (de novo) um tema: o conteúdo dele passa a ser da língua de apoio atual.
    Os significados que ficam (o vocabulário já praticado) levam a tradução que houver."""
    lang = support_lang(conn)
    row = conn.execute("SELECT support_lang FROM topics WHERE id = ?", (topic_id,)).fetchone()
    if not row or row["support_lang"] == lang:
        return
    d = topic_strings(conn, topic_id)
    with conn:
        if d:
            t = dict(conn.execute("SELECT * FROM topics WHERE id = ?", (topic_id,)).fetchone())
            t = localize_topic(conn, t | {"features": json.loads(t["features"] or "[]")})
            conn.execute(
                "UPDATE topics SET title = ?, summary = ?, features = ? WHERE id = ?",
                (t["title"], t["summary"], json.dumps(t["features"], ensure_ascii=False), topic_id),
            )
            for r in conn.execute(
                "SELECT id, translation, note, label, gloss, doubt, related, features FROM units WHERE topic_id = ?",
                (topic_id,),
            ).fetchall():
                u = dict(r) | {"related": json.loads(r["related"]) if r["related"] else None,
                               "features": json.loads(r["features"] or "{}")}  # fmt: skip
                localize_units(d, [u])
                conn.execute(
                    "UPDATE units SET translation = ?, note = ?, label = ?, gloss = ?, doubt = ?, related = ?, "
                    "features = ? WHERE id = ?",
                    (u["translation"], u["note"], u["label"], u["gloss"], u["doubt"],
                     json.dumps(u["related"], ensure_ascii=False) if u["related"] else None,
                     json.dumps(u["features"], ensure_ascii=False), u["id"]),
                )  # fmt: skip
            for r in conn.execute(
                "SELECT id, title, summary, examples FROM lesson_points WHERE topic_id = ?", (topic_id,)
            ).fetchall():
                p = localize_points(d, [dict(r) | {"examples": json.loads(r["examples"] or "[]")}])[0]
                conn.execute(
                    "UPDATE lesson_points SET title = ?, summary = ?, examples = ? WHERE id = ?",
                    (p["title"], p["summary"], json.dumps(p["examples"], ensure_ascii=False), p["id"]),
                )
        conn.execute("UPDATE topics SET support_lang = ? WHERE id = ?", (lang, topic_id))
        conn.execute("DELETE FROM support_texts WHERE kind = 'topic' AND ref = ?", (str(topic_id),))


def adopt_path(conn: sqlite3.Connection, path_id: int) -> None:
    """Ao planejar (de novo) um percurso de tema: ele passa a ser da língua de apoio atual."""
    with conn:
        conn.execute("UPDATE paths SET support_lang = ? WHERE id = ?", (support_lang(conn), path_id))
        conn.execute("DELETE FROM support_texts WHERE kind = 'path' AND ref = ?", (str(path_id),))
