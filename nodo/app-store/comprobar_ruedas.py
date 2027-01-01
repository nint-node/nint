#!/usr/bin/env python3
"""Comprueba que cada librería de Python del paquete lleva las que ella misma pide (Requires-Dist de sus METADATA).
construir.sh las instala con --no-deps. Hasta la 0.1.33 faltaba typing_extensions, que pide winrt-runtime: la app no podía
preguntar a la Store si había versión nueva y no se actualizaba nunca sola.
Uso: comprobar_ruedas.py SITE-PACKAGES   (sale con 1 y dice cuáles faltan)"""
import re
import sys
from email.parser import HeaderParser
from pathlib import Path

from pip._vendor.packaging.requirements import Requirement

WINDOWS = {"os_name": "nt", "sys_platform": "win32", "platform_system": "Windows", "platform_machine": "AMD64",
           "python_version": "3.12", "python_full_version": "3.12.16", "implementation_name": "cpython",
           "platform_python_implementation": "CPython", "extra": ""}


def norma(nombre: str) -> str:
    return re.sub(r"[-_.]+", "-", nombre).lower()


def faltan(carpeta: Path) -> dict:
    metas = [HeaderParser().parsestr(f.read_text(encoding="utf-8")) for f in sorted(carpeta.glob("*.dist-info/METADATA"))]
    hay = {norma(m["Name"]): m["Version"] for m in metas}
    out = {}
    for m in metas:
        for texto in m.get_all("Requires-Dist") or []:
            r = Requirement(texto)
            if r.marker and not r.marker.evaluate(WINDOWS):
                continue
            v = hay.get(norma(r.name))
            if v is None or not r.specifier.contains(v, prereleases=True):
                out.setdefault(texto, set()).add(m["Name"])
    if not metas:
        out["(ninguna librería encontrada)"] = {str(carpeta)}
    return out


if __name__ == "__main__":
    f = faltan(Path(sys.argv[1]))
    for r, quien in sorted(f.items()):
        print(f"falta {r} en el paquete (lo pide {', '.join(sorted(quien))})", file=sys.stderr)
    sys.exit(1 if f else 0)
