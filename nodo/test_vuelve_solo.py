"""31 dic: un nodo que estuvo apagado tiene que volver a trabajar solo, sin que nadie toque nada."""
import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

import nint_enlace
from nint_nodo import escribir_estado, leer_estado

AQUI = Path(__file__).resolve().parent
RELOJ_VIEJO = ("[Unit]\nDescription=Nodo NINT cada 20 minutos\n[Timer]\nOnBootSec=2min\nOnUnitActiveSec=20min\n"
               "Persistent=true\n[Install]\nWantedBy=timers.target\n")


def nodo(tmp_path, paso="print('hecho')"):
    d = tmp_path / "nodo"
    (d / "datos").mkdir(parents=True)
    (d / "venv/bin").mkdir(parents=True)
    (d / "venv/bin/python").symlink_to(shutil.which("python3"))
    shutil.copy(AQUI / "ciclo-nodo.sh", d)
    (d / "url").write_text("https://127.0.0.1:9")          # nadie escucha: como sin internet
    (d / "nodo.json").write_text("{}")
    for f in ("nint_enlace.py", "nint_nodo.py"):
        (d / f).write_text(paso + "\n")
    falso = tmp_path / "bin"; falso.mkdir()
    (falso / "systemctl").write_text(f'#!/bin/bash\necho "$*" >> {tmp_path}/systemctl.log\n'); (falso / "systemctl").chmod(0o755)
    return d, dict(os.environ, HOME=str(tmp_path), XDG_CONFIG_HOME=str(tmp_path / "cfg"), PATH=f"{falso}:{os.environ['PATH']}")


def ronda(d, env):
    subprocess.run(["bash", str(d / "ciclo-nodo.sh")], env=env, timeout=60)
    return (d / "datos/ciclo.log").read_text()


def test_arregla_el_reloj_ya_instalado_una_vez(tmp_path):
    d, env = nodo(tmp_path)
    u = tmp_path / "cfg/systemd/user/nint-nodo-red.timer"; u.parent.mkdir(parents=True); u.write_text(RELOJ_VIEJO)
    assert "reloj del nodo arreglado" in ronda(d, env)
    assert u.read_text() == RELOJ_VIEJO.replace("Persistent=true\n", "")
    ordenes = (tmp_path / "systemctl.log").read_text().splitlines()
    assert ordenes == ["--user daemon-reload", "--user restart nint-nodo-red.timer"]
    assert ronda(d, env).count("reloj del nodo arreglado") == 1


def test_el_instalador_no_pone_persistent():
    linea = next(x for x in (AQUI / "instalar-nodo.sh").read_text().splitlines() if 'nint-nodo-red.timer"' in x and "printf" in x)
    assert "OnBootSec=2min" in linea and "Persistent" not in linea


@pytest.mark.skipif(not shutil.which("timeout"), reason="sin timeout (Mac)")
def test_un_paso_colgado_no_para_el_nodo(tmp_path):
    d, env = nodo(tmp_path, "import sys, time\nif 'ciclo' in sys.argv: time.sleep(600)\nprint('hecho')")
    g = d / "ciclo-nodo.sh"; g.write_text(g.read_text().replace("tope 10800 ", "tope 1 "))
    log = ronda(d, env)
    assert "paso cortado" in log and "nint_nodo.py" in log and log.rstrip().endswith("hecho")


def test_la_pausa_se_apunta(tmp_path):
    d, env = nodo(tmp_path); (d / "pausa").touch()
    log = ronda(d, env)
    assert "empieza la ronda" in log and "en pausa" in log and "hecho" not in log


@pytest.mark.parametrize("roto", ["", '{"subido": {"pro', "\0\0\0\0", "[]"])
def test_estado_a_medias_por_un_apagon(tmp_path, roto):
    f = tmp_path / "enlace.json"; f.write_text(roto)
    assert leer_estado(f) == {}
    escribir_estado(f, json.dumps({"subido": {"a": 1}}))
    assert leer_estado(f) == {"subido": {"a": 1}} and nint_enlace.leer_estado is leer_estado
    assert leer_estado(tmp_path / "no-existe.json") == {}
