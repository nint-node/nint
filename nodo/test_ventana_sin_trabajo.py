"""La ventana de Windows dice la verdad cuando una ronda no hace nada: falta memoria libre o las pruebas dan error
(23 dic: un equipo de 8 GB hizo 111 rondas vacías diciendo «Trabajando»). python3 -m pytest test_ventana_sin_trabajo.py"""
import json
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
    nint_store.DATOS.mkdir(parents=True, exist_ok=True)
    return nint_store


def ronda(S, hora, **resumen):
    f = S.DATOS / "estado.json"
    antes = (S.leer_json(f, None) or {}).get("ultimo_ciclo")
    f.write_text(json.dumps({"ultimo_ciclo": {"hora": hora, **resumen}}))
    S.resultado_pruebas(antes)
    return S.leer_estado()


def test_falta_memoria_se_dice_y_se_quita_al_trabajar(S):
    e = ronda(S, "1", verificadas=0, generadas=0, sin_memoria={"libre_gb": 1.8, "necesita_gb": 2.4})
    assert S.memoria_en_espera(e, "waiting") == {"libre_gb": 1.8, "necesita_gb": 2.4}
    assert S.memoria_en_espera(e, "paused") is None
    assert S.ultimo_trabajo({**e, "ultimo_ciclo": "2026-12-23T08:00:00Z", "pruebas_total": 0}) is None
    e = ronda(S, "2", verificadas=4, generadas=1)
    assert S.memoria_en_espera(e, "waiting") is None and S.ultimo_trabajo(e)


def test_empezar_otra_ronda_no_hace_saltar_el_titulo(S):
    m = {"libre_gb": 1.8, "necesita_gb": 2.4}
    assert S.memoria_en_espera({"sin_memoria": m, "paso": "tests", "paso_desde": S.ahora()}, "working") == m
    assert S.memoria_en_espera({"sin_memoria": m, "paso": "tests", "paso_desde": "2026-12-23T08:00:00Z"}, "working") is None


def test_error_repetido_se_cuenta_y_una_ronda_buena_lo_borra(S):
    for i in range(S.PRUEBAS_FALLOS_MAX):
        e = ronda(S, str(i), error="HTTPError: 500")
    assert e["pruebas_fallos"] == S.PRUEBAS_FALLOS_MAX and "500" in e["pruebas_error"]
    assert ronda(S, "x", verificadas=1, generadas=0)["pruebas_fallos"] == 0


def test_ronda_que_no_escribio_no_cuenta(S):
    f = S.DATOS / "estado.json"
    u = {"hora": "1", "error": "x"}
    f.write_text(json.dumps({"ultimo_ciclo": u}))
    S.resultado_pruebas(u)
    assert not S.leer_estado().get("pruebas_fallos")


@pytest.mark.parametrize("m", [{"libre_gb": 1.8, "necesita_gb": 2.4}, {"espera_min": 12}, {"libre_gb": .4}])
@pytest.mark.parametrize("idioma", ["en", "es"])
def test_textos(S, m, idioma):
    t = S.texto_memoria(m, lambda k: S.TEXTOS[idioma][k], idioma)
    assert t and "{" not in t
    if "necesita_gb" in m:
        assert ("1,8 GB" if idioma == "es" else "1.8 GB") in t
