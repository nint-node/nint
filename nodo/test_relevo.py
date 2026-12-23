"""Relevo tras actualizar en Windows: el fondo dice su versión, sale si se lo pide una versión más nueva y no
sale por una igual o más vieja. Y la ventana de Mac se reabre si la app cambió debajo.
python3 -m pytest test_relevo.py"""
import os
import socket
import sys
import threading
import time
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
    s = socket.socket(); s.bind(("127.0.0.1", 0)); puerto = s.getsockname()[1]; s.close()
    monkeypatch.setattr(nint_store, "PUERTO_UNICO", puerto)
    monkeypatch.setattr(nint_store, "log", lambda t: None)
    return nint_store


def servidor(puerto, version, pedido):
    """Un fondo de mentira: con version=None hace como los de antes de la 0.1.22 (acepta y cierra)."""
    u = socket.socket(); u.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    u.bind(("127.0.0.1", puerto)); u.listen(8)

    def bucle():
        while True:
            try:
                c, _ = u.accept()
            except OSError:
                return
            if version:
                c.settimeout(2); c.sendall(f"NINT {version}\n".encode())
                try:
                    if (c.recv(16) or b"").startswith(b"salir"):
                        pedido.set(); c.close(); u.close(); return
                except OSError:
                    pass
            c.close()
    threading.Thread(target=bucle, daemon=True).start()
    return u


def test_sin_fondo(S):
    assert S.preguntar_fondo() is None
    assert S.retirar_fondo_viejo(espera=1) is True


def test_dice_su_version_y_el_viejo_sale(S, monkeypatch):
    monkeypatch.setattr(S, "VERSION", "0.1.22.0")
    pedido = threading.Event()
    servidor(S.PUERTO_UNICO, "0.1.21.0", pedido)
    assert S.preguntar_fondo() == "0.1.21.0"
    assert S.retirar_fondo_viejo(espera=10) is True
    assert pedido.is_set()


@pytest.mark.parametrize("corre", ["0.1.22.0", "0.1.23.0"])
def test_igual_o_mas_nuevo_no_sale(S, monkeypatch, corre):
    monkeypatch.setattr(S, "VERSION", "0.1.22.0")
    pedido = threading.Event()
    u = servidor(S.PUERTO_UNICO, corre, pedido)
    try:
        assert S.retirar_fondo_viejo(espera=1) is False
        assert not pedido.is_set()
    finally:
        u.close()


def test_fondo_de_antes_no_dice_version(S, monkeypatch):
    monkeypatch.setattr(S, "VERSION", "0.1.22.0")
    u = servidor(S.PUERTO_UNICO, None, threading.Event())
    try:
        assert S.preguntar_fondo() == ""
    finally:
        u.close()


def test_dev_no_retira(S):
    u = servidor(S.PUERTO_UNICO, "0.1.21.0", threading.Event())
    try:
        assert S.VERSION == "dev"
        assert S.retirar_fondo_viejo(espera=1) is False
    finally:
        u.close()


def test_hay_version_nueva(S, monkeypatch):
    monkeypatch.setattr(S, "VERSION", "0.1.22.0")
    monkeypatch.setattr(S, "version_instalada", lambda: "0.1.23.0")
    assert S.hay_version_nueva() == "0.1.23.0"
    assert S.hay_version_nueva() is None                # como mucho una mirada cada 30 min
    S.poner_estado(relevo_mirada=0)
    monkeypatch.setattr(S, "version_instalada", lambda: "0.1.22.0")
    assert S.hay_version_nueva() is None


def test_argumento_del_protocolo():
    fuente = (AQUI / "app-store" / "nint_store.py").read_text(encoding="utf-8")
    assert 'os.startfile("nint:fondo")' in fuente
    assert 'startswith("nint:") and "fondo"' in fuente


def test_ventana_mac_se_reabre(tmp_path, monkeypatch):
    import plistlib
    import subprocess
    monkeypatch.syspath_prepend(str(AQUI))
    monkeypatch.syspath_prepend(str(AQUI / "app-mac"))
    import nint_ventana_mac as M
    app = tmp_path / "NINT.app"; (app / "Contents" / "Resources").mkdir(parents=True)
    plist = app / "Contents" / "Info.plist"
    plist.write_bytes(plistlib.dumps({"CFBundleShortVersionString": "0.7.9"}))
    monkeypatch.setattr(M, "R", app / "Contents" / "Resources")
    monkeypatch.setattr(M, "VERSION", "0.7.9"); monkeypatch.setattr(M, "PRUEBA", False)
    monkeypatch.setattr(M, "log", lambda t: None)
    monkeypatch.setattr(M.time, "sleep", lambda s: None)
    abiertos = []
    monkeypatch.setattr(subprocess, "Popen", lambda args, **k: abiertos.append(args))

    class Salir(Exception):
        pass

    def salir(code):
        raise Salir()
    monkeypatch.setattr(M.os, "_exit", salir)
    assert M.version_en_disco() == "0.7.9"
    plist.write_bytes(plistlib.dumps({"CFBundleShortVersionString": "0.8.0"}))
    with pytest.raises(Salir):
        M.vigilar_version(cada=0)
    assert abiertos == [["open", "-n", str(app)]]
