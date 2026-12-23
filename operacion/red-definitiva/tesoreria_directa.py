#!/usr/bin/env python3
"""Tesorería directa (19 dic, decisión de Sebastian): el 7 % va a la tesorería desde ya.

La deuda del fondo de arranque (70.000 NINT, "bridge_debt_unint" del génesis) se guarda en el almacén
"nint", clave 0x09. Mientras queda deuda, treasuryCut (cadena/referrals.go) la salda con el 7 % y no
paga nada a la tesorería. Este script quita esa deuda de un estado exportado con `nintred exportar`
(y pone bridge_debt_unint = 0 en la política guardada, clave 0x07), para seguir la cadena desde ahí
como en el cambio de prefijo. El fondo ya lo devuelve el 29 % de cada nodo, y los 70.000 se restan
al final de la emisión (nint_emision: sin tramos desde el 48).

uso: tesoreria_directa.py estado-N.json estado-N-tesoreria.json
"""
import json
import sys

ALMACEN, DEUDA, POLITICA = "nint", "09", "07"


def quitar_deuda(estado: dict) -> tuple[dict, int]:
    pares = estado["almacenes"][ALMACEN]
    deuda = 0
    nuevos = []
    for k, v in pares:
        if k == DEUDA:
            deuda = int(v, 16)
            continue
        if k == POLITICA:
            p = json.loads(bytes.fromhex(v))
            p["bridge_debt_unint"] = 0
            v = json.dumps(p, separators=(",", ":")).encode().hex()
        nuevos.append([k, v])
    estado = dict(estado, almacenes=dict(estado["almacenes"], **{ALMACEN: nuevos}))
    return estado, deuda


if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit(__doc__)
    e = json.load(open(sys.argv[1]))
    nuevo, deuda = quitar_deuda(e)
    json.dump(nuevo, open(sys.argv[2], "w"), separators=(",", ":"))
    print(f"deuda quitada: {deuda / 1e6:.6f} NINT (quedaban por saldar de 70.000)")
