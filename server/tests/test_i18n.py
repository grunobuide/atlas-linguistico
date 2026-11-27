"""Mensagens do servidor em três línguas (Fase 15): os catálogos e a língua de cada pedido."""

from __future__ import annotations

import ast
import json
import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from atlas import i18n
from atlas.api import app
from atlas.db import connect, get_setting
from atlas.learn import support

ATLAS = Path(i18n.__file__).parent
FIELDS = re.compile(r"\{(\w+)\}")


def _calls() -> tuple[dict, list[str]]:
    """As frases do código: as de tr(), trn() e N_() ({frase: plural ou None}), e os trn() sem
    literal. Um tr() de variável traduz uma frase marcada com N_()."""
    found, bad = {}, []
    for path in sorted(ATLAS.rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            name = node.func.id if isinstance(node.func, ast.Name) else getattr(node.func, "attr", None)
            if name not in ("tr", "trn", "N_") or not node.args:
                continue
            where = f"{path.relative_to(ATLAS).as_posix()}:{node.lineno}"
            args = node.args[: 2 if name == "trn" else 1]
            if not all(isinstance(a, ast.Constant) and isinstance(a.value, str) for a in args):
                if name != "tr":
                    bad.append(where)
                continue
            found.setdefault(args[0].value, args[1].value if name == "trn" else None)
    return found, bad


def fields(s: str) -> set[str]:
    return set(FIELDS.findall(s))


@pytest.mark.parametrize("code", ["en", "es"])
def test_catalogs_cover_the_code(code):
    used, bad = _calls()
    assert not bad, f"trn()/N_() sem frase literal: {bad}"
    cat = json.loads((ATLAS / "locales" / f"{code}.json").read_text(encoding="utf-8"))
    problems = []
    for msg, plural in used.items():
        value = cat.get(msg)
        if value is None:
            problems.append(f"falta: {msg!r}")
        elif plural is None:
            if not isinstance(value, str) or fields(value) != fields(msg):
                problems.append(f"campos diferentes: {msg!r} → {value!r}")
        elif not (isinstance(value, list) and len(value) == 2) or any(
            not fields(v) <= fields(msg) | fields(plural) | {"n"} for v in value
        ):
            problems.append(f"plural: {msg!r} → {value!r}")
    problems += [f"não usada: {msg!r}" for msg in cat if msg not in used]
    assert not problems, "\n".join(problems)


def test_tr_and_trn_follow_the_language():
    with i18n.using("pt"):
        assert i18n.tr("Tema não encontrado") == "Tema não encontrado"
        assert i18n.trn("{n} página", "{n} páginas", 2) == "2 páginas"
    with i18n.using("en"):
        assert i18n.tr("Tema não encontrado") == "Topic not found"
        assert i18n.tr("Língua desconhecida: {code}", code="xx") == "Unknown language: xx"
    with i18n.using("es"):
        assert i18n.tr("Tema não encontrado") == "Tema no encontrado"
    assert i18n.current() == "pt"  # o padrão dos testes (conftest)


def test_request_language_and_settings(api_env):
    c = TestClient(app)
    assert c.get("/api/topics/999999").json()["detail"] == "Tema não encontrado"
    assert c.get("/api/topics/999999", headers={"X-Atlas-Lang": "en"}).json()["detail"] == "Topic not found"
    assert c.get("/api/topics/999999", headers={"X-Atlas-Lang": "es"}).json()["detail"] == "Tema no encontrado"

    s = c.get("/api/settings").json()
    assert s["ui_lang"] is None and s["support_lang"] is None and s["langs"] == ["en", "pt", "es"]
    assert c.put("/api/settings", json={"ui_lang": "xx"}).status_code == 400
    s = c.put("/api/settings", json={"ui_lang": "es", "support_lang": "en"}).json()
    assert (s["ui_lang"], s["support_lang"]) == ("es", "en")
    conn = connect(api_env.db_path)
    try:
        assert get_setting(conn, "ui_lang") == "es"
        assert support.support_lang(conn) == "en"
        # sem língua de apoio própria, vale a da interface
        c.put("/api/settings", json={"ui_lang": "pt", "support_lang": None})
        assert support.support_lang(conn) == "pt" and support.support_name(conn) == "português"
    finally:
        conn.close()
        i18n.set_default("pt")
