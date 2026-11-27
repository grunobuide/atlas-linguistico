"""Preparar uma lição de um percurso: textos de leitura, vocabulário, perguntas e escrita.

Como nos temas, o modelo propõe e o código confere:
1. transcrição: páginas de livros cuja escrita sai ilegível do PDF passam pelo modelo de visão;
2. textos e vocabulário: o modelo copia das páginas da lição os textos de leitura (linha a linha)
   e as palavras que a lição ensina. Uma linha só fica se está no texto das páginas; um texto só
   fica se a maior parte das linhas foi achada. Cada palavra do vocabulário precisa estar numa
   página da lição e vira um exemplo do tema (com livro e página), praticado e revisado como
   qualquer outro;
3. atividade: o modelo traduz as linhas para o português (tradução do tutor, não conferida),
   prepara perguntas de compreensão (com a resposta esperada e as linhas que a sustentam) e uma
   tarefa curta de escrita;
4. pontos: as seções de gramática, de uso e de pronúncia, conferidas nas páginas
   (learn/lesson_points.py).

Na leitura, a glosa de uma palavra vem do vocabulário do livro quando ele a traz; senão, do tutor
(e fica guardada para as próximas consultas, marcada como do tutor).
"""

from __future__ import annotations

import json
import re
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timezone

from ..ai.errors import ProviderError
from ..content.text import SCRIPT_RANGES, search_form, translit_fold
from . import lesson_points, metalang, paths, support
from . import reading_prompts as rp
from .topics import (
    GARBLED_BOOK, JsonFn, OcrFn, Progress, TopicError, _form_pair, _insert_units, _page_translit, _set_status,
    _spots, language, list_units, prompt_name, unit_key,
)  # fmt: skip
from ..i18n import N_, in_text, tr

MAX_LESSON_PAGES = 16
MAX_LESSON_CHARS = 14000
MAX_TEXTS = 3
MAX_LINES = 40
MAX_VOCAB = 25
MAX_QUESTIONS = 4
FOUND_SHARE = 0.6  # um texto fica se ao menos esta fração das linhas foi achada nas páginas
LONG_LINE = 160  # falas mais longas que isso também são divididas em frases
_SQUASH = re.compile(r"\s+")
_NON_WORD = re.compile(r"[^\w\s]+", re.UNICODE)
# fim de frase: pontuação, espaço e o começo da frase seguinte (maiúscula, aspas, ou escrita sem caixa)
_SENTENCE_END = re.compile(r"(?<=[.!?…؟])\s+(?=[\"“«(]?[^\W\d_a-zà-ÿ])")


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _squash(value) -> str:
    return _SQUASH.sub(" ", str(value or "")).strip()


def line_key(text: str, non_latin: bool) -> str:
    """Forma de comparação de uma frase: sem pontuação, caixa, diacríticos (ou vogais árabes)."""
    t = search_form(text).casefold() if non_latin else translit_fold(text)
    return " ".join(_NON_WORD.sub(" ", t).split())


# ---------------------------------------------------------------- páginas da lição

def _pages(conn: sqlite3.Connection, material_id: int, pages: list[int]) -> list[dict]:
    rows = {
        r["page"]: r
        for r in conn.execute(
            f"SELECT page, label, text, source FROM pages WHERE material_id = ? AND page IN ({','.join('?' * len(pages))})",
            (material_id, *pages),
        )
    }
    return [dict(rows[p]) for p in pages if p in rows]


def _prompt_text(pages: list[dict]) -> str:
    out, size = [], 0
    for p in pages:
        chunk = f"[p. {p['label'] or p['page']}]\n{p['text'].strip()}"
        if size + len(chunk) > MAX_LESSON_CHARS:
            chunk = chunk[: max(0, MAX_LESSON_CHARS - size)]
        if chunk:
            out.append(chunk)
            size += len(chunk)
        if size >= MAX_LESSON_CHARS:
            break
    return "\n\n".join(out)


# ---------------------------------------------------------------- textos conferidos

def sentences(text: str) -> list[str]:
    """Divide um parágrafo em frases (cada frase continua sendo um trecho da página)."""
    return [x.strip() for x in _SENTENCE_END.split(text) if x.strip()]


def ground_texts(raw_texts: list, pages: list[dict], non_latin: bool) -> list[dict]:
    """Os textos do modelo, só com as linhas que estão nas páginas (e a página de cada uma)."""
    keys = [line_key(p["text"], non_latin) for p in pages]
    joined = [f"{keys[i]} {keys[i + 1]}" for i in range(len(keys) - 1)]  # frase que vira a página

    def locate(k: str) -> int | None:
        for i, pk in enumerate(keys):
            if k in pk:
                return pages[i]["page"]
        for i, pk in enumerate(joined):
            if k in pk:
                return pages[i]["page"]
        return None

    out, seen = [], set()
    for raw in raw_texts if isinstance(raw_texts, list) else []:
        if not isinstance(raw, dict) or len(out) >= MAX_TEXTS:
            continue
        lines, returned, found = [], 0, 0
        for ln in raw.get("lines") or []:
            if not isinstance(ln, dict):
                continue
            text, speaker = _squash(ln.get("text")), _squash(ln.get("speaker"))[:40]
            if speaker and text.casefold().startswith(speaker.casefold() + ":"):
                text = text[len(speaker) + 1 :].strip()  # "HÅKON: Hei!" com o nome repetido
            k = line_key(text, non_latin)
            if len(k.replace(" ", "")) < 2:
                continue
            returned += 1
            if (page := locate(k)) is not None:
                found += 1
                # um parágrafo vira uma linha por frase: glosas, traduções e perguntas por frase
                parts = sentences(text) if not speaker or len(text) > LONG_LINE else [text]
                lines += [{"speaker": speaker if i == 0 else "", "text": x, "page": page} for i, x in enumerate(parts)]
        lines = lines[:MAX_LINES]
        first = line_key(lines[0]["text"], non_latin) if lines else ""
        if len(lines) < 2 or found < FOUND_SHARE * returned or first in seen:
            continue
        seen.add(first)
        kind = "diálogo" if "di" in _squash(raw.get("kind")).casefold() or any(x["speaker"] for x in lines) else "leitura"
        out.append({"title": _squash(raw.get("title"))[:120] or ("Diálogo" if kind == "diálogo" else "Texto"),
                    "kind": kind, "lines": lines})  # fmt: skip
    return out


def drop_metalanguage(conn: sqlite3.Connection, lang: str, texts: list[dict]) -> list[dict]:
    """Linhas em inglês (a tradução do livro ao lado do diálogo) saem; o texto que ficar com
    poucas linhas sai também."""
    out = []
    for t in texts:
        kept, _ = metalang.filter_units(conn, lang, [ln | {"evidence": "text"} for ln in t["lines"]])
        lines = [{k: ln[k] for k in ("speaker", "text", "page")} for ln in kept]
        if len(lines) >= 2 and len(lines) >= FOUND_SHARE * len(t["lines"]):
            out.append(t | {"lines": lines})
    return out


def ground_vocab(raw_vocab: list, pages: list[dict], script: str) -> list[tuple[int, dict]]:
    """(página, unidade) para cada palavra achada numa página da lição, com tradução."""
    non_latin = script in SCRIPT_RANGES
    spaces = [(p["page"], p["text"], search_form(p["text"]).casefold(), translit_fold(p["text"])) for p in pages]
    out = []
    for raw in (raw_vocab if isinstance(raw_vocab, list) else [])[: MAX_VOCAB * 2]:
        if not isinstance(raw, dict) or not _squash(raw.get("translation")):
            continue
        text, translit = _form_pair(raw, script)
        if translit_fold(_squash(raw.get("translation"))) in (translit_fold(text), translit_fold(translit)):
            continue  # "Oslo" → "Oslo": nome próprio, não vocabulário
        for page, _text, page_sf, page_tf in spaces:
            evidence, _ = _spots(text, translit, page_sf, page_tf, non_latin)
            if evidence:
                out.append((page, {
                    "text": text or translit, "translit": _page_translit(translit, page_tf), "label": _squash(raw.get("label"))[:60],
                    "related": None, "gloss": "", "translation": _squash(raw.get("translation")).strip("\"'“”")[:200],
                    "note": "", "features": {}, "evidence": evidence,
                }))  # fmt: skip
                break
    return out[:MAX_VOCAB]


# ---------------------------------------------------------------- atividade de leitura

def _validate_activity(data: dict, texts: list[dict], vocab: list[dict]) -> dict:
    """Traduções, perguntas e escrita do modelo, com índices conferidos (base 1 no prompt)."""
    texts = [t | {"lines": [dict(ln) for ln in t["lines"]]} for t in texts]
    for tr in data.get("translations") or []:
        ti, li = (tr.get("text"), tr.get("line")) if isinstance(tr, dict) else (None, None)
        if isinstance(ti, int) and isinstance(li, int) and 1 <= ti <= len(texts) and 1 <= li <= len(texts[ti - 1]["lines"]):
            ln = texts[ti - 1]["lines"][li - 1]
            pt = _squash(tr.get("translation"))[:400]
            if ln["speaker"] and pt.casefold().startswith(ln["speaker"].casefold() + ":"):
                pt = pt[len(ln["speaker"]) + 1 :].strip()  # "HÅKON: Olá!" → "Olá!"
            if pt:
                ln["translation"] = pt
    questions = []
    for q in data.get("questions") or []:
        if not isinstance(q, dict) or len(questions) >= MAX_QUESTIONS:
            continue
        question, answer, ti = _squash(q.get("question"))[:300], _squash(q.get("answer"))[:300], q.get("text")
        ti = ti if isinstance(ti, int) and 1 <= ti <= len(texts) else 1
        n = len(texts[ti - 1]["lines"])
        lines = sorted({x for x in q.get("lines") or [] if isinstance(x, int) and 1 <= x <= n})[:4]
        if len(question) >= 8 and answer:
            questions.append({"question": question, "answer": answer, "text": ti - 1, "lines": [x - 1 for x in lines]})
    w = data.get("writing") if isinstance(data.get("writing"), dict) else {}
    forms = {unit_key(u["text"], u["translit"]): u["text"] for u in vocab}
    words = list(dict.fromkeys(forms[k] for x in w.get("words") or [] if (k := unit_key(_squash(x), "")) in forms))[:5]
    return {"texts": texts, "questions": questions, "writing": {"instruction": _squash(w.get("instruction"))[:400], "words": words}}


def _fallback_writing(lang_name: str, vocab: list[dict]) -> dict:
    return {
        "instruction": tr("Escreva duas ou três frases em {language} sobre você ou sobre a situação do texto, "
                          "usando palavras da lição.", language=in_text(lang_name)),
        "words": [u["text"] for u in vocab[:4]],
    }


def build_activity(
    conn: sqlite3.Connection, topic_id: int, texts: list[dict], llm: JsonFn, model_label: str | None, *, book: str
) -> dict:
    t = conn.execute("SELECT lang, title FROM topics WHERE id = ?", (topic_id,)).fetchone()
    lang = language(t["lang"])
    vocab = [u for u in list_units(conn, topic_id) if u["translation"]]
    content = None
    if texts:
        try:
            data = llm(
                rp.ACTIVITY_SYSTEM,
                rp.activity_user(language=prompt_name(lang["code"]), book=book, lesson_title=t["title"], texts=texts, vocab=vocab),
                rp.ACTIVITY_SCHEMA,
            )
            content = _validate_activity(data, texts, vocab)
        except ProviderError:
            content = None
    if content is None:
        content, model_label = {"texts": texts, "questions": [], "writing": {"instruction": "", "words": []}}, None
    if not content["writing"]["instruction"]:
        content["writing"] = _fallback_writing(lang["name"], vocab)
    with conn:
        conn.execute("DELETE FROM activities WHERE topic_id = ? AND kind = 'reading'", (topic_id,))
        if texts:
            conn.execute(
                "INSERT INTO activities (topic_id, kind, content, model, created_at) VALUES (?, 'reading', ?, ?, ?)",
                (topic_id, json.dumps(content, ensure_ascii=False), model_label, _now()),
            )
    return content


def reading(conn: sqlite3.Connection, topic_id: int) -> dict | None:
    row = conn.execute(
        "SELECT content FROM activities WHERE topic_id = ? AND kind = 'reading' ORDER BY id DESC LIMIT 1",
        (topic_id,),
    ).fetchone()
    return json.loads(row["content"]) if row else None


def support_meanings(
    conn: sqlite3.Connection, topic_id: int, pages: list[dict], llm: JsonFn, language_name: str
) -> int:
    """O modelo costuma copiar o significado que o livro dá (em inglês, ao lado da palavra): os
    significados ainda não revistos passam por uma tradução para a língua de apoio, e a glosa do
    livro, quando está na página, fica na nota da palavra. Devolve quantos mudaram."""
    page_tf = translit_fold(" ".join(p["text"] for p in pages))
    copied = [u for u in list_units(conn, topic_id, include_hidden=True) if u["translation"] and not u["note"]]
    if not copied:
        return 0
    try:
        data = llm(rp.VOCAB_SYSTEM, rp.vocab_user(language_name, [(u["text"], u["translation"]) for u in copied]),
                   rp.VOCAB_SCHEMA)  # fmt: skip
    except ProviderError:
        return 0
    done = 0
    with conn:
        for it in data.get("items") or []:
            n = it.get("n") if isinstance(it, dict) else None
            pt = _squash(it.get("translation"))[:200] if isinstance(n, int) else ""
            if isinstance(n, int) and 1 <= n <= len(copied) and pt and pt.casefold() != copied[n - 1]["translation"].casefold():
                u = copied[n - 1]
                book = len(translit_fold(u["translation"])) >= 3 and translit_fold(u["translation"]) in page_tf
                conn.execute(
                    "UPDATE units SET translation = ?, note = ? WHERE id = ?",
                    (pt, tr("No livro: {translation}", translation=u["translation"]) if book else None, u["id"]),
                )
                done += 1
    return done


# ---------------------------------------------------------------- preparação completa

def build_lesson(
    conn: sqlite3.Connection,
    topic_id: int,
    *,
    llm: JsonFn,
    model_label: str,
    ocr: OcrFn | None = None,
    progress: Progress | None = None,
) -> dict:
    """Prepara a lição (ou prepara de novo: o vocabulário já praticado fica). Devolve contagens."""
    progress = progress or (lambda *_: None)
    src = paths.lesson_pages(conn, topic_id)
    t = conn.execute("SELECT lang, title FROM topics WHERE id = ?", (topic_id,)).fetchone()
    lang = language(t["lang"])
    non_latin = lang["script"] in SCRIPT_RANGES
    support.adopt(conn, topic_id)
    _set_status(conn, topic_id, "building", error=None, model=model_label)
    try:
        page_nums = src["pages"][:MAX_LESSON_PAGES]
        if not page_nums:
            raise TopicError(tr("Não encontrei as páginas desta lição no livro."))
        garbled = non_latin and src["script_coverage"] is not None and src["script_coverage"] < GARBLED_BOOK
        to_ocr = (
            [r["page"] for r in _pages(conn, src["material_id"], page_nums) if r["source"] != "ocr"]
            if garbled and ocr else []
        )  # fmt: skip
        for i, page in enumerate(to_ocr):
            progress("ocr", i, len(to_ocr))
            try:
                ocr(src["material_id"], page)
            except (ProviderError, IndexError):
                pass  # segue com o texto do PDF
        pages = _pages(conn, src["material_id"], page_nums)

        progress("extract", 0, 1)
        script_note = f"escrita {lang['script']}, {'da direita para a esquerda' if lang['dir'] == 'rtl' else 'da esquerda para a direita'}"
        data = llm(
            rp.LESSON_SYSTEM,
            rp.lesson_user(language=prompt_name(lang["code"]), script_note=script_note, book=src["book"], lesson=src["lesson"],
                           text=_prompt_text(pages)),  # fmt: skip
            rp.LESSON_SCHEMA,
        )
        texts = drop_metalanguage(conn, t["lang"], ground_texts(data.get("texts"), pages, non_latin))
        found = ground_vocab(data.get("vocabulary"), pages, lang["script"])
        kept, _ = metalang.filter_units(conn, t["lang"], [u for _, u in found])
        kept_ids = {id(u) for u in kept}
        seen = {unit_key(u["text"], u["translit"]) for u in list_units(conn, topic_id, include_hidden=True)}
        added = 0
        for page, u in found:
            if id(u) in kept_ids:
                added += _insert_units(conn, topic_id, src["material_id"], page, [u], seen)
        support_meanings(conn, topic_id, pages, llm, prompt_name(lang["code"]))
        progress("extract", 1, 1)

        if (title := _squash(data.get("title"))[:80]) and support.bare_lesson_title(t["title"]):
            _set_status(conn, topic_id, "building", title=paths.lesson_title(src["lesson"], title))
        progress("activity", 0, 1)
        activity = build_activity(conn, topic_id, texts, llm, model_label, book=src["book"])
        progress("activity", 1, 1)
        if not texts and not list_units(conn, topic_id):
            raise TopicError(tr("Não encontrei texto de leitura nem vocabulário nas páginas da lição."))
        progress("points", 0, 1)
        points = lesson_points.try_extract(conn, topic_id, llm=llm, pages=pages)
        progress("points", 1, 1)
        _set_status(conn, topic_id, "ready")
        return {"pages": len(pages), "texts": len(texts), "units": added, "questions": len(activity["questions"]),
                "points": points["points"] if points else 0, "ocr": len(to_ocr)}  # fmt: skip
    except (ProviderError, TopicError) as e:
        status = "ready" if list_units(conn, topic_id) or reading(conn, topic_id) else "error"
        _set_status(conn, topic_id, status, error=str(e))
        raise


def run_build(conn: sqlite3.Connection, topic_id: int, settings, *, llm=None, progress: Progress | None = None) -> dict:
    """Prepara a lição com o provedor de IA configurado e o OCR local (a tarefa "lesson")."""
    from ..ai.providers import JsonModel
    from ..content import ocr as ocr_mod
    from ..content.search import primary_path

    model = llm or JsonModel(conn, settings)

    def ocr(material_id: int, page: int) -> None:
        path = primary_path(conn, settings.library_root, material_id)
        if path and path.is_file():
            ocr_mod.ocr_page(conn, path, material_id, page, ollama_url=settings.ollama_url, model=settings.ocr_model)

    try:
        return build_lesson(conn, topic_id, llm=model, model_label=getattr(model, "label", "?"), ocr=ocr, progress=progress)
    finally:
        if llm is None:
            model.close()


# ---------------------------------------------------------------- na leitura: glosas e retorno do tutor

@dataclass
class ReadingTurn:
    """O pedido ao tutor depois de uma resposta na leitura (os prompts já montados)."""

    topic_id: int
    system: str
    user: str
    sources: list[dict]
    mock: str


MOCK_REPLY = N_("Resposta guardada (modo offline). Com um modelo configurado, o tutor compararia a sua resposta com o texto.")


def _source(conn: sqlite3.Connection, material_id: int, book: str, pages: list[int]) -> list[dict]:
    labels = dict(
        conn.execute(
            f"SELECT page, label FROM pages WHERE material_id = ? AND page IN ({','.join('?' * len(pages))})",
            (material_id, *pages),
        ).fetchall()
    ) if pages else {}  # fmt: skip
    return [{"material_id": material_id, "title": book, "page": p, "label": labels.get(p)} for p in pages]


def reading_turn(
    conn: sqlite3.Connection, topic_id: int, activity: dict, step: int, answer: str
) -> ReadingTurn:
    """Monta o pedido ao tutor para a resposta de uma etapa da leitura."""
    src = paths.lesson_pages(conn, topic_id)
    lang = language(conn.execute("SELECT lang FROM topics WHERE id = ?", (topic_id,)).fetchone()["lang"])
    steps, texts = activity["steps"], activity["texts"]
    st = steps[step]
    vocab = [u for u in list_units(conn, topic_id) if u["translation"]][:MAX_VOCAB]
    if st["kind"] == "question" and texts:
        t = texts[min(st.get("text") or 0, len(texts) - 1)]
        pages = sorted({t["lines"][i]["page"] for i in st.get("lines") or [] if i < len(t["lines"])})
    else:
        pages = sorted({ln["page"] for t in texts for ln in t["lines"]})[:3]
    return ReadingTurn(
        topic_id=topic_id,
        system=rp.reading_tutor_system(prompt_name(lang["code"]), src["book"]),
        user=rp.reading_tutor_user(
            kind=st["kind"], step_index=step, step_count=len(steps), instruction=st.get("instruction") or "",
            expected=st.get("answer"), texts=texts, vocab=vocab, words=st.get("words") or [], answer=answer,
        ),  # fmt: skip
        sources=_source(conn, src["material_id"], src["book"], pages),
        mock=tr(MOCK_REPLY),
    )


def word_key(word: str, lang: str) -> str:
    return line_key(word, language(lang)["script"] in SCRIPT_RANGES)


def find_gloss(conn: sqlite3.Connection, topic_id: int, lang: str, word: str) -> dict | None:
    """A glosa já conhecida: do vocabulário do livro (a palavra, ou uma expressão que a contém)
    ou do tutor (consultada antes)."""
    key = word_key(word, lang)
    if not key:
        return None
    best = None
    for u in list_units(conn, topic_id):
        uk = word_key(u["text"], lang)
        if uk == key or (u["translit"] and word_key(u["translit"], lang) == key):
            best = u
            break
        if best is None and key in uk.split():
            best = u  # "heter" em "jeg heter"
    if best:
        return {"word": word, "key": key, "source": "book", "form": best["text"], "translit": best["translit"],
                "translation": best["translation"], "note": " · ".join(x for x in (best["label"], best["note"]) if x),
                "page": (best.get("source") or {}).get("page")}  # fmt: skip
    # a glosa do tutor na língua de apoio atual; sem ela, a de outra língua (até a tradução)
    row = conn.execute(
        "SELECT data FROM glosses WHERE topic_id = ? AND key = ? ORDER BY lang = ? DESC, created_at DESC LIMIT 1",
        (topic_id, key, support.support_lang(conn)),
    ).fetchone()
    if row:
        return json.loads(row["data"]) | {"word": word}
    return None


def gloss_prompt(ctx: dict) -> tuple[str, str, dict]:
    return (
        rp.GLOSS_SYSTEM,
        rp.gloss_user(language=ctx["language"], word=ctx["word"], line=ctx["line"], translation=ctx.get("translation")),
        rp.GLOSS_SCHEMA,
    )


def save_gloss(conn: sqlite3.Connection, ctx: dict, data: dict, model_label: str | None) -> dict:
    gloss = {
        "word": ctx["word"], "key": ctx["key"], "source": "tutor",
        "form": _squash(data.get("lemma"))[:80] or ctx["word"],
        "translit": None,
        "translation": _squash(data.get("translation"))[:200] or None,
        "note": _squash(data.get("note"))[:200],
        "page": None,
    }  # fmt: skip
    with conn:
        conn.execute(
            "INSERT INTO glosses (topic_id, key, lang, data, model, created_at) VALUES (?, ?, ?, ?, ?, ?) "
            "ON CONFLICT (topic_id, key, lang) DO UPDATE SET data = excluded.data, model = excluded.model",
            (ctx["topic_id"], ctx["key"], support.support_lang(conn), json.dumps(gloss, ensure_ascii=False),
             model_label, _now()),
        )
    return gloss


def no_gloss(word: str) -> dict:
    return {"word": word, "key": "", "source": "none", "form": word, "translit": None, "translation": None,
            "note": tr("A palavra não está no vocabulário da lição; com um modelo configurado, o tutor daria a glosa."),
            "page": None}  # fmt: skip

