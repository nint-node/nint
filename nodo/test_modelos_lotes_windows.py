"""La app de Windows deja pasar al nodo los modelos «solo_lotes» que caben (25 dic: ninguno hacía los lotes del modelo que
razona, porque la app los quitaba de la lista). python3 -m pytest test_modelos_lotes_windows.py"""
import hashlib
import io
import json
import sys
from pathlib import Path

import pytest

AQUI = Path(__file__).parent
PIENSA = {"nombre": "piensa", "min_ram_gb": 1024, "solo_lotes": {"min_ram_gb": 8}}
LISTA = [{"nombre": "peque"}, {"nombre": "cuatro", "min_ram_gb": 8}, {"nombre": "partido", "min_ram_gb": 999}, PIENSA]


@pytest.fixture
def S(tmp_path, monkeypatch):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    monkeypatch.syspath_prepend(str(AQUI))
    monkeypatch.syspath_prepend(str(AQUI / "app-store"))
    sys.modules.pop("nint_store", None)
    import nint_store
    nint_store.DATOS.mkdir(parents=True, exist_ok=True)
    datos = json.dumps({"modelos": LISTA}).encode()
    monkeypatch.setattr(nint_store, "sumas_firmadas", lambda: {"modelos.json": hashlib.sha256(datos).hexdigest()})
    monkeypatch.setattr(nint_store.urllib.request, "urlopen", lambda *a, **k: io.BytesIO(datos))
    return nint_store


@pytest.mark.parametrize("ram,nodo", [(15.7, ["peque", "cuatro", "piensa"]), (7.7, ["peque", "cuatro", "piensa"]),
                                      (6.0, ["peque"])])
def test_el_nodo_recibe_los_que_caben(S, monkeypatch, ram, nodo):
    monkeypatch.setattr(S, "ram_total_gb", lambda: ram)
    S.poner_al_dia_modelos()
    assert [m["nombre"] for m in json.loads(S.MODELOS.read_text())["modelos"]] == nodo


def test_la_app_no_baja_por_su_cuenta_los_de_lotes(S, monkeypatch):
    monkeypatch.setattr(S, "ram_total_gb", lambda: 15.7)
    S.poner_al_dia_modelos()
    assert [m["nombre"] for m in S.lista_modelos()] == ["peque", "cuatro"]


def test_misma_memoria_que_nint_nodo(S, monkeypatch):
    import nint_nodo
    for m in (*LISTA, {"nombre": "x", "min_ram_gb": 8, "solo_lotes": True}):
        for ram in (6, 8, 16):
            monkeypatch.setattr(S, "ram_total_gb", lambda: ram)
            assert S.cabe(m) == (ram >= (nint_nodo.min_ram_de(m) or 0))
