#!/usr/bin/env python3
"""Comprueba que una carpeta de código del nodo lleva todos los nint_*.py que ella misma importa.
Uso: comprobar_imports.py CARPETA   (sale con 1 y dice cuáles faltan)"""
import ast
import sys
from pathlib import Path

# Solo se usan en otro sistema, dentro de un try o tras mirar la plataforma: en Windows no hacen falta.
SOLO_OTROS = {"nint_ollama_propio", "nint_puente_mac"}
# Solo lo tiene el servidor que prepara la época; nint_epoca lo importa dentro de un try y el firmante trabaja sin él.
SOLO_SERVIDOR = {"nint_forma"}


def faltan(carpeta: Path) -> dict:
    hay = {f.stem for f in carpeta.glob("*.py")}
    out = {}
    for f in sorted(carpeta.glob("*.py")):
        for n in ast.walk(ast.parse(f.read_text(encoding="utf-8"))):
            mods = [a.name for a in n.names] if isinstance(n, ast.Import) else \
                [n.module or ""] if isinstance(n, ast.ImportFrom) and not n.level else []
            for m in mods:
                if m.startswith("nint_") and m not in hay and m not in SOLO_OTROS | SOLO_SERVIDOR:
                    out.setdefault(m, set()).add(f.name)
    return out


if __name__ == "__main__":
    f = faltan(Path(sys.argv[1]))
    for m, quien in sorted(f.items()):
        print(f"falta {m}.py en el paquete (lo importa {', '.join(sorted(quien))})", file=sys.stderr)
    sys.exit(1 if f else 0)
