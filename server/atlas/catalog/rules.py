"""Classificação de materiais: língua-alvo, variedade, língua de instrução e categoria.

As regras explícitas são as desta máquina, em data/rules.toml (ATLAS_RULES_FILE; o modelo é
rules.example.toml): descrevem as pastas da biblioteca de cada pessoa e nunca são versionadas.
Quando elas não definem a língua, ela vem do nome de língua no caminho; quando não definem a
categoria, usamos palavras-chave nos nomes das pastas (de cima para baixo) e depois no título.
"""

from __future__ import annotations

import re
import tomllib
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from ..i18n import N_, current

HERE = Path(__file__).resolve().parent

CATEGORIES: dict[str, str] = {
    "curso": N_("Cursos e livros-texto"),
    "gramatica": N_("Gramáticas e descrições"),
    "leitura": N_("Leituras e histórias"),
    "dicionario": N_("Dicionários e vocabulário"),
    "escrita": N_("Sistema de escrita"),
    "cultura": N_("Cultura e sociedade"),
    "catalogo": N_("Listas de livros"),
    "corpus": N_("Frases e corpora"),  # Language-DB-V1 (atlas/ldb)
    "outros": N_("Outros"),
}

# Ordem importa: a primeira categoria cujo padrão casa vence.
CATEGORY_KEYWORDS: list[tuple[str, re.Pattern[str]]] = [
    (cat, re.compile(pat, re.IGNORECASE))
    for cat, pat in [
        ("catalogo", r"book ?list|book covers"),
        (
            "escrita",
            r"writing system|\bscripts?\b|alphabet|devanagari|\bhanzi\b|\bkanji\b|\bkana\b|hiragana"
            r"|katakana|calligraph|алфавит|пропис|иероглиф",
        ),
        (
            "dicionario",
            r"dictionar|phrase ?book|vocabular|idiom|expressions|\bwords\b|w[öo]rterbuch|sanakirja"
            r"|словар|разговорник|dicion[aá]rio|diccionario|dizionario|dictionnaire|lexi|glossar"
            r"|kauderwelsch|wort f[üu]r wort|making out in|parl[øo]r|synonym",
        ),
        (
            "gramatica",
            r"grammar|grammatik|grammaire|gram[aá]tica|grammatica|грамматик|workbook|arbeitsbuch"
            r"|exercis|[üu]bung|упражнен|\busage\b|\bverbs?\b|\bverbi\b|глагол|syntax|morpholog"
            r"|phonolog|practice book|practicum|практикум|\bkey to\b|linguistic|structure of"
            r"|pronouns?|preposition|sentence|sprachlehre|pronunciation|prononciation|pronuncia"
            r"|aussprache|произношен|uttal|udtale|[öø]vningsbok|[øo]vebog|\bfacit\b|\bchiavi\b"
            r"|practice makes perfect",
        ),
        (
            "leitura",
            r"reader|reading|graded|stor(y|ies)|\btales?\b|fairy|fiction|novel|lekt[üu]re|lecture"
            r"|lettur|lectur|сказ|рассказ|читанка|[cč]itanka|children|kinder|audiolivre|cuento"
            r"|racconti|harry potter|hunger games|narnia|hobbit|литератур|\bfolk\b|anecdot"
            r"|histoires|krimi|detektiv|journals?|newspaper|zeitung|magazine|журнал",
        ),
        (
            "cultura",
            r"cultur|societ|history|histor|touris|travel|\bguides?\b|eyewitness|civiliz|цивилиз"
            r"|страновед|путешеств|lonely planet|customs|geograph|music|lyrics|songs|cook|recipe"
            r"|pizz|cucina|кухн|literature",
        ),
        (
            "curso",
            r"course|textbook|beginner|intermediate|advanced|teach yourself|colloquial|\blearn"
            r"|method|m[ée]thode|metodo|manual|manuel|lesson|lekt|учебник|самоучитель|курс"
            r"|lehrbuch|kursbuch|foundation|\bbasic\b|complete|for dummies|living language"
            r"|linguaphone|assimil|pimsleur|michel thomas|nihongo|hanyu|curso|corso|\bcours\b"
            r"|\bskills\b|conversation|speak|spoken|\bstep\b|tutor|language pack|aktuell"
            r"|themen|schritte|tangram|studio d|menschen|tout va bien|alter ego|taxi|\bbeginning\b"
            r"|l[äa]robok|studieh[äa]fte|libro di|per stranieri|per studenti|f[öo]r utl[äa]ndska"
            r"|udl[æa]nd|begynder|aktivt|intensivt|без репетитора|samtal|dialog",
        ),
    ]
]

CYRILLIC = re.compile(r"[Ѐ-ӿ]")
UKRAINIAN_LETTERS = re.compile(r"[іїєґІЇЄҐ]")
CYRILLIC_TARGETS = {"rus", "ukr", "bel", "bul", "mkd", "hbs", "srp"}

# Heurística da língua de instrução pelo título (só quando difere da língua-alvo).
META_KEYWORDS: list[tuple[str, re.Pattern[str]]] = [
    ("por", re.compile(r"\b(iniciantes|portugu[eê]s|brasileiro)\b", re.IGNORECASE)),
    (
        "fra",
        re.compile(
            r"\b(manuel|m[ée]thode|parlons|francophones|grammaire|dictionnaire|apprendre|je parle"
            r"|pour|l'arabe|le persan|esquisse)\b",
            re.IGNORECASE,
        ),
    ),
    ("deu", re.compile(r"\b(kauderwelsch|wort f[üu]r wort|deutsch|f[üu]r|lehrbuch)\b", re.IGNORECASE)),
    ("spa", re.compile(r"\b(diccionario|español|los \d+ verbos|aprende)\b", re.IGNORECASE)),
    (
        "eng",
        re.compile(
            r"\b(teach yourself|colloquial|beginners?|course|grammar|dictionary|english|learn\w*"
            r"|introduction|reader|textbook|phrasebook|complete|basic|spoken|practical|guide"
            r"|for dummies|living language|workbook|reference)\b",
            re.IGNORECASE,
        ),
    ),
]


@dataclass(frozen=True)
class Rule:
    pattern: re.Pattern[str]
    fields: dict[str, str]


@dataclass(frozen=True)
class Classification:
    lang: str | None
    variety: str | None
    meta_lang: str | None
    meta_lang_source: str | None
    category: str


def rules_file() -> Path:
    from ..config import get_settings

    return get_settings().rules_file


def load_rules(path: Path | None = None) -> tuple[Rule, ...]:
    """As regras de data/rules.toml (ou de ATLAS_RULES_FILE); sem o arquivo, nenhuma. Lidas de
    novo quando o arquivo muda, para que a próxima varredura já use a regra nova."""
    path = path or rules_file()
    try:
        mtime = path.stat().st_mtime_ns
    except OSError:
        return ()
    return _parse_rules(path, mtime)


@lru_cache(maxsize=4)
def _parse_rules(path: Path, mtime: int) -> tuple[Rule, ...]:
    data = tomllib.loads(path.read_text(encoding="utf-8"))
    rules = []
    for r in data.get("rule", []):
        fields = {k: v for k, v in r.items() if k != "path"}
        rules.append(Rule(re.compile(r["path"], re.IGNORECASE), fields))
    return tuple(rules)


@lru_cache(maxsize=1)
def load_languages(path: Path = HERE / "languages.toml") -> dict[str, dict]:
    return tomllib.loads(path.read_text(encoding="utf-8"))


def lang_name(info: dict, code: str | None = None) -> str:
    """O nome da língua na língua da interface (name_en, name_es; name é o português)."""
    return info.get(f"name_{current()}") or info.get("name") or code or ""


def lang_label(code: str) -> str:
    return lang_name(load_languages().get(code, {}), code)


def _resolve(rules: tuple[Rule, ...], rel_path: str) -> dict[str, str]:
    out: dict[str, str] = {}
    for rule in rules:
        if not rule.pattern.search(rel_path):
            continue
        for k, v in rule.fields.items():
            out.setdefault(k, v)
    return out


def infer_category(segments: list[str], title: str) -> str:
    """Pastas abaixo da coleção (de cima para baixo), depois o título."""
    for text in [*segments, title]:
        for cat, pat in CATEGORY_KEYWORDS:
            if pat.search(text):
                return cat
    return "outros"


def infer_meta_lang(title: str, lang: str | None) -> str | None:
    if CYRILLIC.search(title) and lang not in CYRILLIC_TARGETS:
        return "ukr" if UKRAINIAN_LETTERS.search(title) else "rus"
    for code, pat in META_KEYWORDS:
        if code != lang and pat.search(title):
            return code
    return None


# outros nomes comuns nos títulos, além dos de languages.toml
LANG_ALIASES = {
    "ell": ("Greek", "Griego", "Grego"), "cmn": ("Chinese", "Mandarin", "Chinês", "Chino"),
    "hbs": ("Serbian", "Croatian", "Bosnian", "Montenegrin"), "nor": ("Bokmål", "Nynorsk"),
    "fas": ("Farsi",), "swa": ("Kiswahili",),
}  # fmt: skip


@lru_cache(maxsize=1)
def _lang_names() -> tuple[tuple[str, re.Pattern], ...]:
    out = []
    for code, info in load_languages().items():
        names = {info.get(k) for k in ("name", "name_en", "name_es", "endonym")} | set(LANG_ALIASES.get(code, ()))
        names = {n.split(" (")[0].strip() for n in names if n}
        alts = "|".join(re.escape(n) for n in sorted(names, key=len, reverse=True))
        out.append((code, re.compile(rf"(?<!\w)(?:{alts})(?!\w)", re.IGNORECASE)))
    return tuple(out)


def infer_lang(rel_path: str) -> str | None:
    """Sem regra para a pasta (a biblioteca de outra pessoa): a língua cujo nome (em inglês,
    português, espanhol ou o da própria língua) aparece primeiro no caminho: "German Course",
    "Deutsch Grammatik", "Spanish for English Speakers" (espanhol)."""
    best: tuple[int, str] | None = None
    for code, pat in _lang_names():
        m = pat.search(rel_path)
        if m and (best is None or m.start() < best[0]):
            best = (m.start(), code)
    return best[1] if best else None


def classify(rel_dir: str, title: str) -> Classification:
    """rel_dir: diretório relativo à raiz ("" para arquivos na raiz); title: nome sem extensão."""
    rel_path = f"{rel_dir}/{title}" if rel_dir else title
    fields = _resolve(load_rules(), rel_path)

    segments = rel_dir.split("/")[1:] if rel_dir else []
    category = fields.get("category") or infer_category(segments, title)
    if category == "outros" and "default_category" in fields:
        category = fields["default_category"]

    lang = fields.get("lang") or (None if "lang" in fields else infer_lang(rel_path))
    variety = fields.get("variety") or None

    if "meta_lang" in fields:
        meta, source = fields["meta_lang"], "rule"
    else:
        meta = infer_meta_lang(title, lang)
        source = "heuristic" if meta else None

    return Classification(lang, variety, meta, source, category)
