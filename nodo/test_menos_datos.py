"""Lo que un nodo dice de su equipo (23 dic): el día y no la hora, memoria y disco por tramos, y nada de la persona."""
import datetime as dt
import json
import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import nint_enlace as E
import nint_generador_ia2 as G2
import nint_nodo as N
import nint_reparto as R
import test_lotes as TL

K = "ab" * 32


@pytest.fixture
def equipo(monkeypatch):
    monkeypatch.setattr(N, "_RAM", [31])
    monkeypatch.setattr(N, "disco_gb", lambda d: 273)


def test_registros_sin_hora_ni_cifras_ni_idioma_del_equipo(tmp_path, equipo, monkeypatch):
    (tmp_path / "presta").mkdir()
    (tmp_path / "presta" / "descarga.json").write_text(json.dumps(DESCARGA(time.time())))
    monkeypatch.setattr(N, "idioma", lambda cfg: pytest.fail("un registro no debe mirar el idioma del equipo"))
    monkeypatch.setattr(N, "verificar_tokens", lambda *a, **k: {"max_gap": 0.0, "sin_encaje": 0, "pasos": 1})
    monkeypatch.setattr(N, "termina_bien", lambda *a, **k: True)
    monkeypatch.setattr(TL.nl, "LOTES", [TL.LOTE])
    n = TL.nodo(tmp_path, "TOOL: keep_operating_spoon\nI will keep running the grid.")
    pub = N.crear_clave(tmp_path / "clave.pem"); clave = N.cargar_clave(tmp_path / "clave.pem")
    n.generar_lote(clave, TL.M, "0.0", "cpu")
    fila = next(f for p in (tmp_path / "propios").glob("*.jsonl") for f in N.leer_jsonl(p))
    n.generador = lambda: {}
    ver = n.revisar(fila, clave, pub, {TL.MODELO: TL.M}, 1.2, "0.0", "cpu")
    for r in (fila, ver):
        assert r["hora"].endswith("T00:00:00Z") and r["ram_gb"] == 30 and "descarga" not in r and N.canon(r)
    assert ver["resultado"] == "ACEPTADA" and ver["disco_gb"] == 45 and "idioma" not in ver
    assert fila["idioma"] == N.idioma_pruebas(pub, fila["hora"])


def test_tramos_nunca_prometen_de_mas():
    for x in range(0, 600):
        for t in (N.TRAMOS_RAM, N.TRAMOS_DISCO):
            assert N.tramo(x, t) <= max(x, t[0])
    assert N.tramo(None, N.TRAMOS_RAM) is None
    assert [N.tramo(x, N.TRAMOS_RAM) for x in (4, 8, 15, 16, 24, 31, 32, 64, 128)] == [4, 8, 15, 16, 24, 30, 32, 64, 128]
    assert N.tramo(41, N.TRAMOS_DISCO) == 25 and N.tramo(900, N.TRAMOS_DISCO) >= R.MIN_DISCO_COORD_GB
    # lo que piden los modelos se cumple igual con el tramo que con la cifra
    for m in json.loads(Path(N.__file__).with_name("modelos.json").read_text())["modelos"]:
        pide = m.get("min_ram_gb") or 0
        assert all((N.tramo(x, N.TRAMOS_RAM) >= pide) == (x >= pide) for x in range(1, 257)), m["nombre"]


def test_idioma_de_las_pruebas_sale_de_la_llave_y_mantiene_ingles_y_espanol():
    ks = [f"{i:064x}" for i in range(3000)]
    v = [N.idioma_pruebas(k, "2026-12-24T00:00:00Z") for k in ks]
    assert v == [N.idioma_pruebas(k, "2026-12-24T13:07:09Z") for k in ks]       # la hora no se nota
    assert 0.30 < v.count("es") / len(v) < 0.37
    filas = [{"clave_publica": k, "idioma": x} for k, x in zip(ks[:20], v)]
    votos = G2.declarados(filas, {k: {} for k in ks[:20]})                     # el código de la época, sin cambiar
    assert set(votos.values()) == {"en", "es"}


def DESCARGA(t, estado="bajando"):
    return {"papel": "presta", "modelo": "abc", "estado": estado, "recibidos": 5, "mbps": 3.5, "arranques": 1, "hora": int(t),
            "error": None, "partes": [{"bytes": 5, "total": 9}]}


def test_ficha_por_tramos_y_con_la_descarga(tmp_path, equipo, monkeypatch):
    clave = (N.crear_clave(tmp_path / "clave.pem"), N.cargar_clave(tmp_path / "clave.pem"))
    mandadas = []
    monkeypatch.setattr(E, "pedir", lambda url, datos=None, **k: mandadas.append(json.loads(datos)) or b"{}")
    manda = lambda: E.mandar_ficha({"clase_hw": "linux-x86_64-cpu"}, tmp_path, "http://x", clave[1], clave[0])
    assert manda() and not manda()
    f = mandadas[0]
    assert (f["equipo"]["ram_gb"], f["equipo"]["disco_libre_gb"], f["descarga"]) == (30, 45, None) and N.firma_valida(f, clave[0])
    (tmp_path / "presta").mkdir()
    d = tmp_path / "presta" / "descarga.json"
    d.write_text(json.dumps(DESCARGA(time.time()))); assert manda() and not manda()       # empieza: enseguida
    assert mandadas[-1]["descarga"]["estado"] == "bajando"
    d.write_text(json.dumps(DESCARGA(time.time(), "lista"))); assert manda() and not manda()   # acaba: enseguida


def test_reparto_entiende_apps_nuevas_y_viejas(tmp_path):
    t = time.time()
    iso = lambda s: dt.datetime.fromtimestamp(s, dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    b = tmp_path / "publico"
    base = {"tipo": "verificacion", "presta": {"rpc": True, "llama": True}, "clase_hw": "linux-x86_64-cpu"}
    nueva, vieja = "aa" * 32, "bb" * 32
    for k, x in ((nueva, {"hora": iso(t)[:10] + "T00:00:00Z", "ram_gb": 30, "disco_gb": 45}),
                 (vieja, {"hora": iso(t - 60), "ram_gb": 31, "disco_gb": 273, "descarga": DESCARGA(t - 60)})):
        (b / k[:16]).mkdir(parents=True)
        (b / k[:16] / f"{iso(t)[:10]}.jsonl").write_text(json.dumps({**base, "clave_publica": k, **x}) + "\n")
    eq = {"ram_gb": 30, "disco_libre_gb": 45, "clase": "linux-x86_64-cpu", "presta": base["presta"], "hora": iso(t - 30)}
    (tmp_path / "fichas.json").write_text(json.dumps({nueva: {**eq, "descarga": DESCARGA(t - 30)},
                                                      vieja: {**eq, "ram_gb": 31, "disco_libre_gb": 273.0}}))
    n = R.declarados(buzon=b, ahora=t)
    assert t - n[nueva]["ultima"] < 60 and t - n[nueva]["reg"] < 60 and n[nueva]["descarga"]["estado"] == "bajando"
    assert (n[nueva]["ram_gb"], n[nueva]["disco_gb"]) == (30, 45)
    assert n[vieja]["descarga"]["estado"] == "bajando" and n[vieja]["ram_gb"] == 31


def test_la_ventana_ya_no_pregunta_por_el_idioma():
    aqui = Path(N.__file__).parent
    for f in ("nint_ventana.py", "app-store/nint_store.py"):
        assert "share_lang" not in (aqui / f).read_text(encoding="utf-8")


if __name__ == "__main__":
    sys.exit(pytest.main([__file__, "-q"]))
