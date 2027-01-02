#!/usr/bin/env python3
"""Hace el freno de nint_rarezas o nint_diario a partir del fichero SERVIDO ese día: cambia solo la línea FRENO_DESDE y enseña la diferencia.
No publica ni firma nada.   python3 freno.py SERVIDO N SALIDA     N: la época siguiente a la última propuesta (el número, no la cuenta)."""
import difflib
import hashlib
import re
import sys


def frena(texto: str, n: int) -> str:
    nuevo, veces = re.subn(r"(?m)^FRENO_DESDE = (?:None|\d+)(?=\s)", f"FRENO_DESDE = {n}", texto)
    if veces != 1:
        raise SystemExit(f"esperaba una línea FRENO_DESDE y hay {veces}: no es el fichero que toca")
    if nuevo == texto:
        raise SystemExit("ese fichero ya frena desde esa época")
    return nuevo


def main(servido: str, n: str, salida: str) -> None:
    if not re.fullmatch(r"[1-9][0-9]*", n):
        raise SystemExit("N tiene que ser el número de una época")
    with open(servido, encoding="utf-8", newline="") as f:
        antes = f.read()
    despues = frena(antes, int(n))
    compile(despues, salida, "exec")
    with open(salida, "x", encoding="utf-8", newline="") as f:   # "x": nunca encima de otro
        f.write(despues)
    print("\n".join(difflib.unified_diff(antes.splitlines(), despues.splitlines(), servido, salida, lineterm="", n=0)))
    for que, t in (("servido", antes), ("freno", despues)):
        print(que, hashlib.sha256(t.encode()).hexdigest())


if __name__ == "__main__":
    if len(sys.argv) != 4:
        raise SystemExit(__doc__)
    main(*sys.argv[1:])
