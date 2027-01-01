"""Las apps de Windows y Mac solo esperan una descarga si no tienen ningún modelo; los demás los baja nint_nodo mientras
trabaja (1 ene). python3 -m pytest test_apps_bajada.py"""
import json
import subprocess
import sys
from pathlib import Path
from unittest import mock

import pytest

AQUI = Path(__file__).parent
LISTA = [{"nombre": "uno"}, {"nombre": "dos"}, {"nombre": "grande", "min_ram_gb": 999}]


@pytest.fixture
def S(tmp_path, monkeypatch):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    monkeypatch.syspath_prepend(str(AQUI))
    monkeypatch.syspath_prepend(str(AQUI / "app-store"))
    sys.modules.pop("nint_store", None)
    import nint_store
    nint_store.DATOS.mkdir(parents=True, exist_ok=True)
    nint_store.MODELOS.write_text(json.dumps({"modelos": LISTA}))
    nint_store.poner_estado(espera_hecha="ya")
    for k, v in {"motor_vivo": lambda: True, "poner_al_dia_modelos": lambda: None, "ram_total_gb": lambda: 16,
                 "disco_libre": lambda: 10 ** 11, "hay_internet": lambda: True}.items():
        monkeypatch.setattr(nint_store, k, v)
    return nint_store


def ollama(S, monkeypatch, tiene, falla=False):
    bajados = []

    def run(args, **k):
        if args[1] == "pull":
            bajados.append(args[2])
            if not falla:
                tiene.add(args[2])
            return mock.Mock(returncode=int(falla), stdout="", stderr="cortado")
        return mock.Mock(returncode=0 if args[2] in tiene else 1)
    monkeypatch.setattr(S.subprocess, "run", run)
    return bajados


@pytest.mark.parametrize("tiene,baja", [(set(), ["uno"]), ({"uno"}, []), ({"dos"}, []), ({"uno", "dos"}, [])])
def test_windows_solo_espera_si_no_hay_ninguno(S, monkeypatch, tiene, baja):
    bajados = ollama(S, monkeypatch, set(tiene))
    S.motor()
    assert bajados == baja


def test_windows_sin_ninguno_y_sin_poder_bajar_avisa(S, monkeypatch):
    ollama(S, monkeypatch, set(), falla=True)
    with pytest.raises(S.Fallo) as e:
        S.motor()
    assert e.value.codigo == "download"


def test_windows_prueba_la_tarjeta_con_un_modelo_que_ya_esta(S, monkeypatch):
    """Con el primero de la lista aún sin bajar, la prueba daba error y apagaba la tarjeta gráfica sin motivo."""
    ollama(S, monkeypatch, {"dos"})
    pedidos = []

    def urlopen(req, timeout=0):
        pedidos.append(json.loads(req.data)["model"])
        return mock.MagicMock(__enter__=lambda s: mock.Mock(read=lambda: b"{}"))
    monkeypatch.setattr(S, "gpu_activa", lambda: True)
    monkeypatch.setattr(S, "medir_acelerador", lambda: None)
    monkeypatch.setattr(S, "desactivar_gpu", lambda m: pytest.fail(m))
    monkeypatch.setattr(S.urllib.request, "urlopen", urlopen)
    S.probar_gpu()
    assert pedidos == ["dos"]


@pytest.mark.skipif(sys.platform == "win32", reason="guion del Mac")
@pytest.mark.parametrize("tiene,falla,baja", [("", "", ["uno"]), ("uno", "", []), ("dos", "", []), ("", "uno", ["uno", "dos"])])
def test_mac_solo_espera_si_no_hay_ninguno(tmp_path, tiene, falla, baja):
    g = (AQUI / "app-mac/ciclo.sh").read_text(encoding="utf-8")
    g = g[g.index('if [ ! -f "$R/motor_local" ]; then\n  MODELOS='):g.index("# 3. Trabajo del nodo")]
    (tmp_path / "motor").mkdir()
    (tmp_path / "modelos.json").write_text(json.dumps({"modelos": LISTA}))
    o = tmp_path / "motor/ollama"
    o.write_text('#!/bin/bash\nif [ "$1" = show ]; then [ "$2" = "$TIENE" ]; exit; fi\necho "$2" >> "$R/bajados"; [ "$2" != "$FALLA" ]\n')
    o.chmod(0o755)
    (tmp_path / "bajados").touch()
    cab = f'set -u; export R="{tmp_path}"; C="$R"; PY="{sys.executable}"; log() {{ :; }}; sysctl() {{ echo 17179869184; }}\n'
    r = subprocess.run(["bash", "-c", cab + g], capture_output=True, text=True, env={"PATH": "/usr/bin:/bin", "TIENE": tiene, "FALLA": falla})
    assert not r.stderr
    assert (tmp_path / "bajados").read_text().split() == baja
