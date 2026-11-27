"""Exercícios gerados dos exemplos de um tema, sempre citando livro e página.

- transform: dada a forma relacionada (ex.: singular), produzir a forma do exemplo (plural);
  aceita a escrita da língua ou a transliteração. Primeiro erro → pista; segundo → resposta.
- meaning: escolher a tradução entre opções tiradas de outros exemplos do tema.
- feature: classificar o exemplo por um traço anotado (ex.: molde do plural).
- listen: ouvir o trecho da gravação do curso em que a forma é dita e escrevê-la (só para
  exemplos com trecho achado pela transcrição, ver listening.py). Erros como no transform.
- recall: dado o significado em português, escrever a palavra (vocabulário das lições dos
  percursos). Erros como no transform.

Os exercícios de forma (transform, recall, listen) também aceitam a resposta dita em voz alta
(learn/speaking.py): vale a forma achada entre as palavras que o reconhecedor de fala entendeu.

A correção é feita no servidor, que registra cada resposta e atualiza o cartão de revisão
espaçada do exemplo (memory.py). A revisão junta exemplos vencidos de todos os temas.
"""

from __future__ import annotations

import json
import random
import re
import sqlite3

from ..content import speech
from ..content.speech import ALTERNATIVES
from ..content.text import ROMANIZABLE, romanizations, script_letters, search_form, translit_fold
from . import listening, memory, support
from .topics import language, list_units
from ..catalog.rules import lang_label
from ..i18n import N_, in_text, tr
from .support import support_label

_PUNCT = re.compile(r"[\s.,;:!?()\[\]{}«»“”\"'’‘…\-–—/]+")
_ARABIC_CASE = re.compile(r"(un|an|in)$")
_AR_EQUIV = str.maketrans({"ة": "ه", "ى": "ي"})
_AR_ARTICLE = re.compile(r"^(?:ال|al-?|el-?|il-?)", re.I)
KINDS = ("transform", "recall", "listen", "feature", "meaning")  # do mais exigente ao menos exigente
WRITTEN = memory.WRITTEN  # respostas escritas: primeiro erro → pista


def _shown(u: dict, *, translation: bool = True) -> dict:
    return {
        "text": u["text"],
        "translit": u["translit"],
        "label": u["label"],
        "translation": u["translation"] if translation else None,
    }


def _options(correct: str, pool: list[str], rnd: random.Random, k: int = 4) -> list[str]:
    others = list(dict.fromkeys(v for v in pool if v and v.casefold() != correct.casefold()))
    rnd.shuffle(others)
    opts = [correct, *others[: k - 1]]
    rnd.shuffle(opts)
    return opts


def _script_only(unit: dict, script: str) -> bool:
    """Sem transliteração do livro nem romanização regular: só vale a escrita da língua."""
    return script != "Latn" and not unit["translit"] and script not in ROMANIZABLE


def _features(conn: sqlite3.Connection, topic_id: int, raw: str) -> dict[str, str]:
    """Os traços do tema: {chave: rótulo na língua de apoio}."""
    d = support.topic_strings(conn, topic_id)
    return {f["key"]: support.localize_text(d, f["label"]) for f in json.loads(raw)}


def _topic_items(conn: sqlite3.Connection, topic_id: int, rnd: random.Random) -> dict[str, list[dict]]:
    """Todos os exercícios possíveis do tema, por tipo."""
    t = conn.execute("SELECT lang, title, features, kind FROM topics WHERE id = ?", (topic_id,)).fetchone()
    by_kind: dict[str, list[dict]] = {k: [] for k in KINDS}
    if not t:
        return by_kind
    features = _features(conn, topic_id, t["features"])
    lang = language(t["lang"])
    units = list_units(conn, topic_id)
    clips = listening.best_clips(conn, [u["id"] for u in units])
    translations = [u["translation"] for u in units if u["translation"]]
    for u in units:
        base = {
            "unit_id": u["id"],
            "topic_id": topic_id,
            "topic_title": support.title(conn, topic_id, t["title"]),
            "language": lang["name"],
            "source": u["source"],
            "dir": lang["dir"],
            "script": lang["script"],
        }
        rel = u["related"]
        if rel and rel.get("text"):
            by_kind["transform"].append(
                base
                | {
                    "kind": "transform",
                    "key": None,
                    "prompt": tr("Qual é o {label}?", label=u["label"]) if u["label"] else tr("Qual é a forma correspondente?"),
                    "shown": {
                        "text": rel["text"],
                        "translit": rel.get("translit"),
                        "label": rel.get("label") or tr("forma"),
                        "translation": u["translation"],
                    },
                    "options": None,
                    # sem transliteração no livro, só a escrita da língua pode ser conferida
                    "accepts": "script" if _script_only(u, lang["script"]) else "any",
                }
            )
        if t["kind"] == "lesson" and u["translation"]:
            by_kind["recall"].append(
                base
                | {
                    "kind": "recall",
                    "key": None,
                    "prompt": tr("Como se diz em {language}?", language=in_text(lang_label(t["lang"]))),
                    "shown": {"text": u["translation"], "translit": None, "label": u["label"] or support_label(conn),
                              "translation": None},
                    "options": None,
                    "accepts": "script" if _script_only(u, lang["script"]) else "any",
                }
            )  # fmt: skip
        if u["id"] in clips:
            by_kind["listen"].append(
                base
                | {
                    "kind": "listen",
                    "key": None,
                    "prompt": tr("Que forma do tema você ouve? Escreva-a."),
                    "shown": {"text": None, "translit": None, "label": u["label"], "translation": None},
                    "clip": clips[u["id"]],
                    "options": None,
                    "accepts": "script" if _script_only(u, lang["script"]) else "any",
                }
            )
        if u["translation"] and len(set(translations)) >= 3:
            by_kind["meaning"].append(
                base
                | {
                    "kind": "meaning",
                    "key": None,
                    "prompt": "O que significa?",
                    "shown": _shown(u, translation=False),
                    "options": _options(u["translation"], translations, rnd),
                }
            )
        for key, value in u["features"].items():
            if key not in features:
                continue
            pool = [x["features"].get(key) for x in units]
            if len({v for v in pool if v}) < 2:
                continue
            by_kind["feature"].append(
                base
                | {
                    "kind": "feature",
                    "key": key,
                    "prompt": tr("Qual é o {label}?", label=features[key]),
                    "shown": _shown(u),
                    "options": _options(value, pool, rnd),
                }
            )
    return by_kind


def _number(items: list[dict]) -> list[dict]:
    for i, ex in enumerate(items):
        ex["id"] = f"{ex['kind']}:{ex['key'] or ''}:{ex['unit_id']}:{i}"
    return items


def build_practice(
    conn: sqlite3.Connection, topic_id: int, *, n: int = 8, seed: int | None = None
) -> list[dict]:
    rnd = random.Random(seed)
    by_kind = _topic_items(conn, topic_id, rnd)

    # exemplos errados (ou acertados só com pista) na última resposta voltam primeiro;
    # depois, os de revisão vencida
    weak = {
        r["unit_id"]
        for r in conn.execute(
            """SELECT unit_id, grade FROM attempts a
               WHERE topic_id = ? AND unit_id IS NOT NULL AND grade IS NOT NULL AND id = (
                 SELECT MAX(id) FROM attempts b
                 WHERE b.unit_id = a.unit_id AND b.grade IS NOT NULL)""",
            (topic_id,),
        )
        if r["grade"] < 3
    }
    due = {r["unit_id"] for r in memory.due_cards(conn, limit=1000) if r["topic_id"] == topic_id}
    # alterna os tipos e evita o mesmo exemplo duas vezes seguidas
    queues = [by_kind[k] for k in KINDS]
    for q in queues:
        rnd.shuffle(q)
        q.sort(key=lambda ex: (ex["unit_id"] not in weak, ex["unit_id"] not in due))
    out: list[dict] = []
    while len(out) < n:
        progressed = False
        for q in queues:
            if len(out) >= n:
                break
            last = out[-1]["unit_id"] if out else None
            idx = next((i for i, ex in enumerate(q) if ex["unit_id"] != last), None)
            if idx is not None:
                out.append(q.pop(idx))
                progressed = True
        if not progressed:
            break
    return _number(out)


def build_review(
    conn: sqlite3.Connection, *, lang: str | None = None, kind: str | None = None, n: int = 12,
    seed: int | None = None,
) -> list[dict]:  # fmt: skip
    """Um exercício por exemplo vencido (o mais exigente disponível), os mais atrasados primeiro."""
    rnd = random.Random(seed)
    rows = memory.due_cards(conn, lang=lang, kind=kind, limit=n)
    cache: dict[int, dict[str, list[dict]]] = {}
    out: list[dict] = []
    for r in rows:
        if r["topic_id"] not in cache:
            cache[r["topic_id"]] = _topic_items(conn, r["topic_id"], rnd)
        by_kind = cache[r["topic_id"]]
        ex = next((e for k in KINDS for e in by_kind[k] if e["unit_id"] == r["unit_id"]), None)
        if ex:
            out.append(ex)
    # sem o mesmo tema em sequência quando dá para alternar
    out.sort(key=lambda ex: ex["topic_id"])
    mixed: list[dict] = []
    while out:
        last = mixed[-1]["topic_id"] if mixed else None
        idx = next((i for i, ex in enumerate(out) if ex["topic_id"] != last), 0)
        mixed.append(out.pop(idx))
    return _number(mixed)


# ---------------------------------------------------------------- correção


def _script_key(text: str, lang: str) -> str:
    k = _PUNCT.sub("", search_form(text)).casefold()
    return k.translate(_AR_EQUIV) if lang == "ara" else k


def _translit_key(text: str, lang: str) -> str:
    k = _PUNCT.sub("", translit_fold(text))
    return _ARABIC_CASE.sub("", k) if lang == "ara" else k  # kutubun ~ kutub


def _alternatives(unit: dict) -> list[dict]:
    """"نسوان، نساء": cada forma dada pelo livro vale como resposta."""
    texts = [t for t in ALTERNATIVES.split(unit["text"] or "") if t.strip()]
    if len(texts) < 2:
        return []
    trs = [t for t in ALTERNATIVES.split(unit["translit"] or "") if t.strip()]
    trs = trs if len(trs) == len(texts) else [None] * len(texts)
    return [unit | {"text": t, "translit": tr} for t, tr in zip(texts, trs)]


def form_matches(answer: str, unit: dict, lang: str, *, article: bool = False) -> bool:
    """article: aceita a forma com o artigo árabe (na gravação, al-kutub por kutub)."""
    answer = (answer or "").strip()
    if not answer:
        return False
    if any(form_matches(answer, alt, lang, article=article) for alt in _alternatives(unit)):
        return True
    if article and lang == "ara" and _AR_ARTICLE.match(answer):
        bare = _AR_ARTICLE.sub("", answer, count=1)
        if bare and form_matches(bare, unit, lang):
            return True
    a_script, a_tr = _script_key(answer, lang), _translit_key(answer, lang)
    if a_script and a_script == _script_key(unit["text"], lang):
        return True
    script = language(lang)["script"]
    for form in (unit["translit"], unit["text"], *romanizations(unit["text"], script, lang)):
        if form and a_tr and a_tr == _translit_key(form, lang):
            return True
    return False


def heard_matches(answer: str, unit: dict, lang: str) -> bool:
    """Escuta: o trecho pode trazer palavras vizinhas ("إلى المدارس الحكومية"); vale a resposta
    que contém a forma, com ou sem o artigo árabe."""
    words = (answer or "").split()
    n = len((unit["text"] or "").split()) + 1
    return any(
        form_matches(" ".join(words[i:j]), unit, lang, article=True)
        for i in range(len(words))
        for j in range(i + 1, min(len(words), i + n) + 1)
    )


def spoken_matches(words: list[list], unit: dict, lang: str) -> bool:
    """Resposta dita: a forma está entre as palavras reconhecidas (como na escuta), ou o
    reconhecedor a escreveu com uma ou duas letras de diferença numa forma longa."""
    if heard_matches(" ".join(w[2] for w in words), unit, lang):
        return True
    forms = [a["text"] for a in _alternatives(unit)] or [unit["text"]]
    return any(speech.find_form(words, f, lang, limit=1) for f in forms if f)


SILENT = N_("Não deu para ouvir fala na gravação. Tente de novo, mais perto do microfone.")


def _hint(unit: dict, features: dict[str, str]) -> str:
    for key, value in unit["features"].items():
        if key in features:
            return tr("Pista: o {label} desta forma é {value}.", label=features[key], value=value)
    form = unit["translit"] or unit["text"]
    return tr("Pista: a forma começa com “{start}”.", start=form[:2])


def check_answer(
    conn: sqlite3.Connection,
    topic_id: int,
    *,
    unit_id: int,
    exercise: str,
    key: str | None,
    answer: str,
    try_n: int = 1,
    give_up: bool = False,
    session: str | None = None,
    mode: str = "practice",
    heard_words: list[list] | None = None,
) -> dict | None:
    """Corrige, registra a resposta e, se ela é final, agenda a próxima revisão do exemplo.

    give_up: o estudante desistiu depois da pista (conta como erro, mostra a resposta).
    heard_words: resposta dita em voz alta, as palavras que o reconhecedor de fala entendeu.
    """
    t = conn.execute("SELECT lang, features FROM topics WHERE id = ?", (topic_id,)).fetchone()
    unit = next((u for u in list_units(conn, topic_id, include_hidden=True) if u["id"] == unit_id), None)
    if not t or not unit:
        return None
    features = _features(conn, topic_id, t["features"])
    spoken = heard_words is not None
    if spoken:
        if exercise not in WRITTEN:
            raise ValueError(tr("Só os exercícios de forma aceitam resposta falada"))
        answer = " ".join(w[2] for w in heard_words)
        if not heard_words and not give_up:  # não conta como tentativa
            return {"correct": False, "reveal": False, "retry": True, "hint": tr(SILENT), "heard": "",
                    "source": unit["source"]}  # fmt: skip

    if exercise in WRITTEN:
        lang = language(t["lang"])
        if give_up:
            correct, reveal = False, True
        elif spoken:
            correct = spoken_matches(heard_words, unit, t["lang"])
            reveal = correct or try_n >= 2
        elif _script_only(unit, lang["script"]) and not script_letters(answer or "", lang["script"]):
            # não conta como tentativa: o livro não dá transliteração para conferir
            return {
                "correct": False,
                "reveal": False,
                "retry": True,
                "hint": tr("O livro não traz a transliteração deste exemplo: escreva em escrita {language}.",
                           language=in_text(lang_label(t["lang"]))),
                "source": unit["source"],
            }
        else:
            correct = (
                heard_matches(answer, unit, t["lang"])
                if exercise == "listen"
                else form_matches(answer, unit, t["lang"])
            )
            reveal = correct or try_n >= 2
        result = {"correct": correct, "reveal": reveal, "hint": None if reveal else _hint(unit, features)}
    elif exercise == "meaning":
        correct = not give_up and (answer or "").strip().casefold() == (unit["translation"] or "").casefold()
        result = {"correct": correct, "reveal": True, "hint": None}
    elif exercise == "feature" and key:
        correct = not give_up and (answer or "").strip().casefold() == (unit["features"].get(key) or "").casefold()
        result = {"correct": correct, "reveal": True, "hint": None}
    else:
        raise ValueError(tr("Exercício desconhecido: {exercise}", exercise=exercise))

    card = memory.record_attempt(
        conn,
        topic_id=topic_id,
        unit_id=unit_id,
        exercise=exercise if exercise != "feature" else f"feature:{key}",
        answer=answer,
        correct=correct,
        try_n=try_n,
        grade=memory.grade_for(exercise, correct, try_n, give_up) if result["reveal"] else None,
        session=session,
        mode=mode if mode in ("practice", "review") else "practice",
        spoken=spoken,
    )
    if spoken:
        result["heard"] = answer
    if result["reveal"]:
        result["expected"] = {
            "text": unit["text"],
            "translit": unit["translit"],
            "gloss": unit["gloss"],
            "translation": unit["translation"],
            "value": unit["features"].get(key) if key else None,
        }
        result["note"] = unit["note"]
    if card:
        result["next_review"] = card.due.isoformat(timespec="seconds")
    result["source"] = unit["source"]
    return result


def record_open_answer(
    conn: sqlite3.Connection, topic_id: int, answer: str, *, exercise: str = "discovery", session: str | None = None
) -> None:
    memory.record_attempt(
        conn, topic_id=topic_id, unit_id=None, exercise=exercise, answer=answer, correct=None,
        session=session, mode="discovery",
    )  # fmt: skip
