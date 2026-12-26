"""Actualizarse sola desde la Store (26 dic: ningún Windows lo hacía, faltaba typing_extensions en el paquete).
python3 -m pytest test_actualizar_tienda.py"""
import sys
from pathlib import Path

import pytest

from test_procesador import S  # noqa: F401

sys.path.insert(0, str(Path(__file__).parent / "app-store"))
import comprobar_ruedas  # noqa: E402


@pytest.fixture
def T(S, monkeypatch):  # noqa: F811
    hecho = []
    monkeypatch.setattr(S.os, "name", "nt")
    monkeypatch.setattr(S, "VERSION", "0.1.34.0")
    monkeypatch.setattr(S, "prestando_ahora", lambda d: False)
    for f in ("parar_presta", "parar_motor", "reabrir_por_si_acaso"):
        monkeypatch.setattr(S, f, lambda f=f: hecho.append(f))
    S.hecho = hecho
    return S


def tienda(monkeypatch, S, hay, instala="estado 3"):  # noqa: F811
    monkeypatch.setattr(S, "_tienda_actualizaciones", lambda instalar: S.hecho.append("instalar") or instala if instalar else hay)


def test_sin_permiso_no_para_el_trabajo(T, monkeypatch):
    tienda(monkeypatch, T, T.SIN_PERMISO)
    T.actualizar_desde_tienda(); T.actualizar_desde_tienda()
    assert T.hecho == [] and not T.leer_estado().get("tienda_pendiente_desde")


def test_si_no_se_instala_no_lo_repite_en_cada_ciclo(T, monkeypatch):
    tienda(monkeypatch, T, 1)
    T.actualizar_desde_tienda(); T.actualizar_desde_tienda()
    assert T.hecho == ["parar_presta", "parar_motor", "reabrir_por_si_acaso", "instalar"]


def rueda(d, nombre, pide=""):
    p = d / f"{nombre}-1.0.dist-info"; p.mkdir()
    (p / "METADATA").write_text(f"Metadata-Version: 2.1\nName: {nombre}\nVersion: 1.0\n" + (f"Requires-Dist: {pide}\n" if pide else ""))


def test_avisa_de_la_libreria_que_falta(tmp_path):
    rueda(tmp_path, "winrt-runtime", "typing_extensions>=1.0")
    assert list(comprobar_ruedas.faltan(tmp_path)) == ["typing_extensions>=1.0"]
    rueda(tmp_path, "typing-extensions")
    assert comprobar_ruedas.faltan(tmp_path) == {}


def test_lo_de_otros_sistemas_no_cuenta(tmp_path):
    rueda(tmp_path, "cffi", 'pycparser; implementation_name == "PyPy"')
    assert comprobar_ruedas.faltan(tmp_path) == {}
