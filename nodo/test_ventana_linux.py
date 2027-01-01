"""Pruebas de la capa Linux de la ventana (nint_ventana_linux.py), sin abrir ventana ni tocar systemd."""
import importlib
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))


def cargar(tmp_path, monkeypatch, lang="es_ES.UTF-8"):
    (tmp_path / "datos" / "propios").mkdir(parents=True, exist_ok=True)
    (tmp_path / "nodo.json").write_text(json.dumps({"nodo": "x", "dir": "datos"}))
    (tmp_path / "modelos.json").write_text(json.dumps({"modelos": [{"nombre": "chico", "min_ram_gb": 1},
                                                                   {"nombre": "enorme", "min_ram_gb": 100000}]}))
    monkeypatch.setenv("NINT_DATOS", str(tmp_path))
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "xdg"))
    for v in ("LANGUAGE", "LC_ALL", "LC_MESSAGES"):
        monkeypatch.delenv(v, raising=False)
    monkeypatch.setenv("LANG", lang)
    import nint_ventana_linux
    return importlib.reload(nint_ventana_linux)


def test_idioma(tmp_path, monkeypatch):
    assert cargar(tmp_path, monkeypatch).ajustes()["idioma"] == "es"
    assert cargar(tmp_path, monkeypatch, "en_US.UTF-8").ajustes()["idioma"] == "en"


def test_pausa_y_ajustes_son_los_ficheros_del_ciclo(tmp_path, monkeypatch):
    L = cargar(tmp_path, monkeypatch)
    L.alternar_pausa()
    assert (tmp_path / "pausa").exists() and L.pausado()
    L.alternar_pausa()
    assert not (tmp_path / "pausa").exists()
    L.poner_ajuste(solo_enchufado=True, prestar=False)
    assert (tmp_path / "solo-enchufado").exists() and (tmp_path / "no-prestar").exists()
    a = L.ajustes()
    assert a["solo_enchufado"] is True and a["prestar"] is False


def test_modelos_segun_memoria(tmp_path, monkeypatch):
    assert cargar(tmp_path, monkeypatch).modelos() == ["chico"]


def test_estado(tmp_path, monkeypatch):
    L = cargar(tmp_path, monkeypatch)
    assert L.leer_estado()["fase"] == "preparing"            # sin clave todavía
    L.poner_estado(clave="a" * 64)
    (tmp_path / "datos" / "ciclo.log").write_text("2026-12-19T09:00:00Z ciclo\n2026-12-19T09:30:00Z ventana: nodo en pausa\n")
    e = L.leer_estado()
    assert e["fase"] in ("waiting", "paused_battery") and e["ultimo_ciclo"] == "2026-12-19T09:00:00Z"


def test_menu(tmp_path, monkeypatch):
    L = cargar(tmp_path, monkeypatch)
    if not L.tk_disponible():
        return
    L.instalar_menu()
    txt = (tmp_path / "xdg" / "applications" / "nint.desktop").read_text()
    assert "nint_ventana_linux.py" in txt and "Icon=" in txt and (tmp_path / "datos" / "icono-nint.png").exists()
    L.quitar_menu()
    assert not (tmp_path / "xdg" / "applications" / "nint.desktop").exists()


def test_descargando_solo_si_no_puede_trabajar(tmp_path, monkeypatch):
    L = cargar(tmp_path, monkeypatch)
    (tmp_path / "datos/clave.pem").write_text("x"); L.poner_estado(clave="k")
    monkeypatch.setattr(L, "_ciclo_en_marcha", lambda: True); monkeypatch.setattr(L, "_bateria", lambda: (False, None))
    for marca, fase in (({"modelo": "m", "espera": True}, "downloading"), ({"modelo": "m", "espera": False}, "working"), (None, "working")):
        f = tmp_path / "datos/bajando.json"
        f.write_text(json.dumps(marca)) if marca else f.unlink()
        L._cache["t"] = 0
        assert L.leer_estado()["fase"] == fase
