"""«Trabajo máximo» (25 dic): ajuste apagado por defecto que vive en nodo.json.
python3 -m pytest test_trabajo_maximo.py"""
import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

from test_procesador import S  # noqa: F401  (la app de Windows con 6 núcleos y 12 hilos)

AQUI = Path(__file__).resolve().parent


# ---------- Windows: procesador

@pytest.mark.parametrize("nucleos,logicos,normal,maximo,tope", [(6, 12, 3, 6, 60), (4, 8, 2, 4, 60), (8, 8, 4, 6, 80), (4, 4, 2, 3, 80),
                                                                (2, 4, 2, 2, 60), (2, 2, 1, 1, 60)])
def test_hilos_y_tope(S, nucleos, logicos, normal, maximo, tope):  # noqa: F811
    assert S.hilos_motor(nucleos, logicos, False) == normal
    assert S.hilos_motor(nucleos, logicos, False, True) == maximo
    assert S.hilos_motor(nucleos, logicos, True, True) >= S.hilos_motor(nucleos, logicos, True)
    assert S.tope_cpu(maximo, logicos, True) == tope <= S.CPU_MAX_MAXIMO


def test_encender_y_apagar_reabre_el_motor_una_vez(S, monkeypatch):  # noqa: F811
    paradas = []
    monkeypatch.setattr(S, "parar_motor", lambda: paradas.append(1))
    S.escribir_json(S.CONF, {"nodo": "x"})
    S.ajustar_procesador(arranque=True)
    S.poner_conf("trabajo_maximo", True)
    S.ajustar_procesador(); S.ajustar_procesador()
    assert S.env_hilos()["LLAMA_ARG_THREADS"] == "6" and len(paradas) == 2
    S.poner_conf("trabajo_maximo", False)
    S.ajustar_procesador(); S.ajustar_procesador()
    assert S.env_hilos()["LLAMA_ARG_THREADS"] == "3" and len(paradas) == 3
    assert S.leer_json(S.CONF, None) == {"nodo": "x"}


# ---------- Mac y Linux: una ronda tras otra. Se corre el final de verdad de cada guion, con un trabajo de mentira delante.

def final(guion: str) -> str:
    t = (AQUI / guion).read_text(encoding="utf-8")
    return t[t.index('if [ "$SECONDS" -ge "${NINT_RONDA_MIN'):]


@pytest.mark.parametrize("guion,var,nombre", [("app-mac/ciclo.sh", "R", "ciclo.sh"), ("ciclo-nodo.sh", "DIR", "ciclo-nodo.sh")])
@pytest.mark.parametrize("maximo,minimo,rondas", [(False, 0, 1), (True, 0, 3), (True, 300, 1)])
def test_encadena_rondas_hasta_la_pausa(tmp_path, guion, var, nombre, maximo, minimo, rondas):
    (tmp_path / "nodo.json").write_text(json.dumps({"nodo": "x", **({"trabajo_maximo": True} if maximo else {})}, indent=1))
    p = tmp_path / nombre                               # a la tercera ronda alguien pulsa Pausar
    p.write_text(f'{var}="{tmp_path}"; DATA="{tmp_path}"\n[ -f "{tmp_path}/pausa" ] && exit 0\necho x >> "{tmp_path}/rondas"\n'
                 f'[ "$(wc -l < "{tmp_path}/rondas")" -ge 3 ] && touch "{tmp_path}/pausa"\n' + final(guion))
    subprocess.run(["/bin/bash", str(p)], timeout=30, check=False,
                   env={**os.environ, "NINT_RONDA_MIN": str(minimo), "NINT_RONDA_PAUSA": "0"})
    assert len((tmp_path / "rondas").read_text().split()) == rondas


@pytest.mark.skipif(not shutil.which("bash"), reason="sin bash")
@pytest.mark.parametrize("guion", ["app-mac/ciclo.sh", "ciclo-nodo.sh"])
def test_los_guiones_se_leen(guion):
    subprocess.run(["bash", "-n", str(AQUI / guion)], check=True)
