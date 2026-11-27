from pathlib import Path

import pytest

from atlas.catalog.probe import probe_file
from atlas.catalog.rules import classify
from atlas.catalog.scan import companion_stem, display_title, norm_stem

from .conftest import make_bytes


def _probe(p: Path):
    return probe_file(p, p.stat().st_size)


def test_probe_states(tmp_path: Path):
    make_bytes(tmp_path / "zero.pdf", zero=True)
    make_bytes(tmp_path / "full.pdf", seed=1)
    half = tmp_path / "half.pdf"
    half.write_bytes((tmp_path / "full.pdf").read_bytes()[:100_000] + b"\0" * 100_000)
    (tmp_path / "tiny.txt").write_bytes(b"ola")
    (tmp_path / "void.txt").write_bytes(b"")

    assert _probe(tmp_path / "zero.pdf").download == "empty"
    full = _probe(tmp_path / "full.pdf")
    assert full.download == "complete" and full.fingerprint
    assert _probe(half).download == "partial"
    assert _probe(tmp_path / "tiny.txt").download == "complete"
    assert _probe(tmp_path / "void.txt").download == "empty"


def test_fingerprint_identifies_copies(tmp_path: Path):
    make_bytes(tmp_path / "a.pdf", seed=9)
    (tmp_path / "b.pdf").write_bytes((tmp_path / "a.pdf").read_bytes())
    make_bytes(tmp_path / "c.pdf", seed=10)
    fa, fb, fc = (_probe(tmp_path / n).fingerprint for n in ("a.pdf", "b.pdf", "c.pdf"))
    assert fa == fb != fc


@pytest.mark.parametrize(
    "stem, expected",
    [
        ("03 Serbian Step by Step CD 1", "03 serbian step by step"),
        ("12 Polish Basic Course - 8 CDs", "12 polish basic course"),
        ("Levantine Arabic MP3", "levantine arabic"),
        ("Scenes from village life  Audio", "scenes from village life"),
        ("Audio", ""),
        ("05 CD 3", "05"),
        ("Audio Courses Guide", "audio courses guide"),
    ],
)
def test_companion_stem(stem, expected):
    assert companion_stem(norm_stem(stem)) == expected


@pytest.mark.parametrize(
    "stem, rel_dir, expected",
    [
        ("03 Norwegian Step by Step", "Norwegian Collection", "Norwegian Step by Step"),
        ("5.A Basque Grammar for Students", "Basque", "A Basque Grammar for Students"),
        ("19. Красная Шапочка", "Russian/Fairy Tales", "Красная Шапочка"),
        ("250 Spanish Verbs", "Spanish", "250 Spanish Verbs"),
        ("PDF 4", "Greek for Children - 1982/CD 04", "Greek for Children - 1982 / CD 04 — PDF 4"),
        ("1-175", "Arabic/The Big Dictionary", "The Big Dictionary — 1-175"),
        ("551-end", "Arabic/The Big Dictionary", "The Big Dictionary — 551-end"),
        ("Steg 1", "Swedish", "Steg 1"),
    ],
)
def test_display_title(stem, rel_dir, expected):
    assert display_title(stem, rel_dir) == expected


AR = "Arabic Collection"
HBS = "Serbo-Croatian Collection"
HU = "Hindi-Urdu Collection"


# As regras são as de tests/rules.toml (conftest.py); as coleções sem regra testam a língua pelo nome.
@pytest.mark.parametrize(
    "rel_dir, title, lang, variety, meta, category",
    [
        (f"{AR}/Levantine and Iraqi Dialects", "Iraqi Arabic A Textbook", "ara", "Iraquiano", "eng", "curso"),
        (f"{AR}/Levantine and Iraqi Dialects", "Spoken Levantine for Beginners", "ara", "Levantino", "eng", "curso"),
        # nenhuma palavra-chave casa → default_category da pasta de dialetos
        (f"{AR}/Maghrebi Dialects", "L'arabe parlé à Tunis", "ara", "Tunisiano", "fra", "curso"),
        ("Danish Collection", "Dansk udtale, øvelser", "dan", None, None, "gramatica"),
        (f"{AR}/Grammar", "Arabic Verbs", "ara", None, None, "gramatica"),
        (f"{AR}/Dictionaries", "Arabic Lexicon", "ara", None, None, "dicionario"),
        (HBS, "10 Croatian and Serbian for Beginners", "hbs", None, "eng", "curso"),
        (HBS, "13 Complete Croatian", "hbs", "Croata", "eng", "curso"),
        (HU, "14 Hindi Urdu Conversation A Beginners Course", "hin", None, "eng", "curso"),
        (HU, "30 Basic Urdu", "urd", None, "eng", "curso"),
        ("", "Курс корейского языка - 2004", "kor", None, "rus", "curso"),
        ("Norwegian Collection/Audio Courses", "27 Норвежский язык для начинающих", "nor", None, "rus", "curso"),
        ("Chinese Collection/Writing System", "Learning Chinese Characters", "cmn", None, "eng", "escrita"),
        ("Polish and Ukrainian Collection/Ukrainian", "02 Ukrainian for Beginners", "ukr", None, "eng", "curso"),
        ("Hörspiele/Folge 01", "Folge 01", "deu", None, None, "leitura"),
        ("Le polonais pour tous - 1999/CD 1", "CD 1", "pol", None, "fra", "curso"),
        ("Unknown Collection", "Something", None, None, None, "outros"),
    ],
)
def test_classify(rel_dir, title, lang, variety, meta, category):
    c = classify(rel_dir, title)
    assert (c.lang, c.variety, c.meta_lang, c.category) == (lang, variety, meta, category)


def test_language_from_folder_and_file_names_when_no_rule_says():
    from atlas.catalog.rules import classify

    assert classify("German Course", "Deutsch Grammatik").lang == "deu"
    assert classify("", "Spanish for English Speakers").lang == "spa"  # a primeira que aparece
    assert classify("Libros", "Gramática del español").lang == "spa"
    assert classify("Books", "Modern Greek Grammar").lang == "ell"
    assert classify("Misc", "Notes").lang is None
