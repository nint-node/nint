"""Procesador y calor en Windows (23 dic: un i5 de 6 núcleos al 77 % sin parar): el motor usa la mitad de los núcleos,
salvo en equipos tan lentos que perderían trabajo. python3 -m pytest test_procesador.py"""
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
    monkeypatch.setattr(nint_store, "nucleos_fisicos", lambda: 6)
    monkeypatch.setattr(nint_store.os, "cpu_count", lambda: 12)
    return nint_store


def revisiones(S, ms, dia="2026-12-23", n=6, modelo="m"):
    p = S.DATOS / "verificaciones" / f"{dia}.jsonl"
    p.parent.mkdir(exist_ok=True)
    with p.open("a") as f:
        for _ in range(n):
            f.write(json.dumps({"hora": dia, "modelo": modelo, "pasos": 9, "segundos": ms / 100}) + "\n")


@pytest.mark.parametrize("nucleos,logicos,todos,hilos", [
    (6, 12, False, 3), (4, 8, False, 2), (8, 16, False, 4), (4, 4, False, 2), (2, 4, False, 2), (2, 2, False, 1),
    (6, 12, True, 6), (4, 4, True, 2), (None, 12, False, None), (6, None, False, None)])
def test_mitad_de_los_nucleos(S, nucleos, logicos, todos, hilos):
    assert S.hilos_motor(nucleos, logicos, todos) == hilos


@pytest.mark.parametrize("hilos,logicos,tope", [(3, 12, 35), (2, 8, 35), (2, 4, 50), (3, 6, 50), (None, 12, 50), (3, None, 50)])
def test_tope(S, hilos, logicos, tope):
    assert S.tope_cpu(hilos, logicos) == tope


def test_equipo_normal_usa_la_mitad(S):
    revisiones(S, 150)
    S.ajustar_procesador(arranque=True)
    assert S.env_hilos() == {"LLAMA_ARG_THREADS": "3", "LLAMA_ARG_THREADS_BATCH": "3"}


def test_nodo_nuevo_sin_medidas_usa_la_mitad(S):
    assert S.hilos_todos() is False


def test_equipo_lento_sigue_con_todos(S):
    revisiones(S, 150); revisiones(S, 900, modelo="grande")      # cuenta el modelo en que va más lento
    S.ajustar_procesador(arranque=True)
    assert S.env_hilos()["LLAMA_ARG_THREADS"] == "6"


def test_vuelve_a_todos_si_con_la_mitad_va_muy_lento(S, monkeypatch):
    paradas = []
    monkeypatch.setattr(S, "parar_motor", lambda: paradas.append(1))
    monkeypatch.setattr(S, "ahora", lambda: "2026-12-23T10:00:00Z")
    S.ajustar_procesador(arranque=True)
    revisiones(S, 5000, dia="2026-12-22")                        # de antes del cambio: no cuenta
    S.ajustar_procesador()
    assert S.env_hilos()["LLAMA_ARG_THREADS"] == "3" and len(paradas) == 1
    revisiones(S, 900, dia="2026-12-24")
    S.ajustar_procesador()
    assert S.env_hilos()["LLAMA_ARG_THREADS"] == "6" and len(paradas) == 2             # el motor se reabre con todos
    S.ajustar_procesador()
    assert len(paradas) == 2
