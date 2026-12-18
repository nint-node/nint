"""Idioma de la ventana: sale en español si el equipo da cualquier pista de español, y el idioma guardado solo
manda si la persona lo eligió con el botón. python3 -m pytest test_idioma_ventana.py"""
import json
import subprocess
import sys
from pathlib import Path

import pytest

AQUI = Path(__file__).parent


@pytest.fixture
def S(tmp_path, monkeypatch):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    monkeypatch.syspath_prepend(str(AQUI))
    monkeypatch.syspath_prepend(str(AQUI / "app-store"))
    sys.modules.pop("nint_store", None)
    import nint_store
    nint_store.DATA.mkdir(parents=True, exist_ok=True)
    return nint_store


@pytest.mark.parametrize("lang,esperado", [("es_MX.UTF-8", "es"), ("en_US.UTF-8", "en"), ("C", "en")])
def test_idioma_sistema_linux(S, monkeypatch, lang, esperado):
    for v in ("LC_ALL", "LC_MESSAGES", "LANGUAGE"):
        monkeypatch.delenv(v, raising=False)
    monkeypatch.setenv("LANG", lang)
    monkeypatch.setattr(S.locale if hasattr(S, "locale") else __import__("locale"), "getlocale", lambda *a: (None, None))
    assert S.idioma_sistema() == esperado


def test_idioma_calculado_no_se_guarda(S, monkeypatch):
    monkeypatch.setattr(S, "idioma_sistema", lambda: "en")
    S.poner_ajuste(hito_visto=10)                       # antes esto dejaba "en" guardado para siempre
    assert "idioma" not in json.loads(S.AJUSTES.read_text())
    monkeypatch.setattr(S, "idioma_sistema", lambda: "es")
    assert S.ajustes()["idioma"] == "es"


def test_idioma_viejo_guardado_sin_elegir_no_manda(S, monkeypatch):
    S.AJUSTES.write_text(json.dumps({"idioma": "en", "hito_visto": 5}))   # lo que dejaban la 0.1.21 y anteriores
    monkeypatch.setattr(S, "idioma_sistema", lambda: "es")
    assert S.ajustes()["idioma"] == "es"


def test_idioma_elegido_manda(S, monkeypatch):
    monkeypatch.setattr(S, "idioma_sistema", lambda: "es")
    S.poner_ajuste(idioma="en", idioma_elegido=True)
    assert S.ajustes()["idioma"] == "en"


def test_mac_idioma_por_region(tmp_path, monkeypatch):
    monkeypatch.setenv("NINT_DATOS", str(tmp_path))
    monkeypatch.syspath_prepend(str(AQUI)); monkeypatch.syspath_prepend(str(AQUI / "app-mac"))
    sys.modules.pop("nint_ventana_mac", None)
    import nint_ventana_mac as M
    salidas = {"AppleLanguages": '(\n    "en-US",\n    "es-419"\n)\n', "AppleLocale": "en_US\n"}
    monkeypatch.setattr(M.subprocess, "run", lambda a, **k: subprocess.CompletedProcess(a, 0, salidas[a[-1]], ""))
    monkeypatch.setenv("LANG", "")
    assert M.idioma_sistema() == "es"
    salidas.update(AppleLanguages='(\n    "en-US"\n)\n', AppleLocale="es_ES\n")
    assert M.idioma_sistema() == "es"
    salidas.update(AppleLocale="en_GB\n")
    assert M.idioma_sistema() == "en"
    salidas.update(AppleLanguages='(\n    "et-EE"\n)\n', AppleLocale="et_EE\n")   # estonio no es español
    assert M.idioma_sistema() == "en"
