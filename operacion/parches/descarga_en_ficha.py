"""Enganche del buzón SERVIDO (no es el de main) para las apps que mandan el avance de su descarga en la ficha y no en
los registros firmados (nint_enlace.mandar_ficha). Imprime el buzón ya cambiado; no toca el original.

  python3 descarga_en_ficha.py nint_buzon.py > nint_buzon.nuevo.py

Va antes que las apps nuevas. Sin él no se rompe nada: el reparto no sabe cuánto lleva cada equipo de su parte y, en
vez de esperarle, se la manda quien dirige. Vale antes o después de privacidad_en_buzon.py.
"""
import hashlib
import sys
from pathlib import Path

CAMBIOS = [
    ('            self.fichas[k] = {**e, "hora": hora, **sal}\n',
     '            baja = descarga_limpia(d.get("descarga")) if "descarga" in d else None\n'
     '            self.fichas[k] = {**e, "hora": hora, **sal, **({"descarga": baja} if "descarga" in d else {})}\n'),
    ('            tmp.write_text(json.dumps(self.fichas)); tmp.replace(self.datos / "fichas.json")\n',
     '            tmp.write_text(json.dumps(self.fichas)); tmp.replace(self.datos / "fichas.json")\n'
     '        if baja:\n'
     '            self.guardar_descargas({k: baja})\n'),
]


def cambiar(t: str) -> str:
    for a, b in CAMBIOS:
        if t.count(a) != 1:
            raise SystemExit(f"no cuadra ({t.count(a)} veces), no se cambia nada: {a.strip()[:80]}")
        t = t.replace(a, b)
    compile(t, "nint_buzon.py", "exec")
    return t


if __name__ == "__main__":
    nuevo = cambiar(Path(sys.argv[1]).read_text(encoding="utf-8"))
    sys.stdout.write(nuevo)
    print("sha256", hashlib.sha256(nuevo.encode()).hexdigest(), file=sys.stderr)
