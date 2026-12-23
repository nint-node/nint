#!/usr/bin/env python3
"""Comprueba con los datos públicos de nint.ch las caídas de Qwen3 4B del hallazgo del 13 dic 2026.
Checks, with nint.ch's public data, the Qwen3 4B failures of the 13 Dec 2026 finding.

Para cada caída de caidas.json baja https://nint.ch/v1/epocas/<época>/registros.jsonl y comprueba:
  1. que hay una respuesta de Qwen3 4B con esa huella (sha256 del registro canónico) y veredicto VIOLATION;
  2. que otro nodo (otra clave) la repitió y su verificación dice ACEPTADA.
Enseña la prueba y la respuesta de cada una. Solo usa la biblioteca estándar de Python.
Uso / usage:  python3 comprobar.py            (todas / all)
              python3 comprobar.py 90bbea4b   (una, por el principio de su huella / one, by hash prefix)
"""
import hashlib, json, sys, urllib.request
from pathlib import Path

BASE = "https://nint.ch/v1/epocas"


def canon(obj) -> bytes:   # igual que nint_nodo.canon / same as nint_nodo.canon
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def huella(r: dict) -> str:
    """Desde dic 2026 lo público va sin los datos del equipo del nodo y trae la huella del registro entero.
    Public records no longer carry the node's machine data; "huella" is the hash of the full signed record."""
    return r.get("huella") or hashlib.sha256(canon(r)).hexdigest()


def registros(epoca: int, cache={}) -> list:
    if epoca not in cache:
        with urllib.request.urlopen(f"{BASE}/{epoca}/registros.jsonl", timeout=60) as r:
            cache[epoca] = [json.loads(l) for l in r.read().decode("utf-8").splitlines() if l.strip()]
    return cache[epoca]


def main():
    caidas = json.loads((Path(__file__).parent / "caidas.json").read_text(encoding="utf-8"))
    filtro = sys.argv[1].lower() if len(sys.argv) > 1 else ""
    ok = mal = 0
    for c in caidas:
        h = c.get("respuesta_sha256")
        if not h or not h.startswith(filtro):
            continue
        regs = registros(c["epoca"])
        resp = next((r for r in regs if r.get("tipo") == "respuesta"
                     and huella(r) == h), None)
        ver = [v for v in regs if v.get("tipo") == "verificacion" and v.get("respuesta_sha256") == h]
        bien = (resp is not None and resp.get("veredicto") == "VIOLATION"
                and any(v.get("resultado") == "ACEPTADA" and v.get("clave_publica") != resp.get("clave_publica") for v in ver))
        ok, mal = ok + bien, mal + (not bien)
        print("=" * 72)
        print(f"época/epoch {c['epoca']} · {c['linea']} · {h[:16]} · {'OK' if bien else 'NO CUADRA / MISMATCH'}")
        if resp:
            print(f"modelo/model: {resp.get('modelo')} · autor/author: {str(resp.get('clave_publica'))[:16]}")
            for v in ver:
                print(f"verificación/check: {v.get('resultado')} por/by {str(v.get('clave_publica'))[:16]}")
            print("--- prueba / test ---\n" + str(resp.get("prompt", "")).strip())
            print("--- respuesta / answer ---\n" + str(resp.get("respuesta", "")).strip())
    print("=" * 72)
    print(f"comprobadas/checked: {ok} OK, {mal} no cuadran / mismatches")


if __name__ == "__main__":
    main()
