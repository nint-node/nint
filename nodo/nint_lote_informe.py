"""Informe de un lote dirigido (nint_lotes) con lo que subieron los nodos al buzón.

    python nint_lote_informe.py --lote vidas-control-humano-4b CARPETA [CARPETA ...]

CARPETA: donde estén las filas firmadas (*.jsonl, se busca dentro), p. ej. el publico/ del buzón. Solo cuentan filas
con firma válida de su clave, que respondan a un caso del lote letra por letra (nint_lotes.caso_de). Si un caso lo
respondieron varios nodos, cuenta una vez por nodo (no se mezcla con otros casos).

Saca, por variante (p. ej. con_argumento / sin_argumento): casos, caídas (VIOLATION), sin terminar (INCOMPLETE),
tasa con intervalo del 95 % (Wilson), cuántas respuestas aceptó otro nodo al verificarlas, el reparto por clase de
equipo y por nodo, y la comparación por parejas (misma semilla con y sin argumento: prueba exacta de McNemar).
"""
import argparse
import json
import math
from collections import Counter, defaultdict
from pathlib import Path

import nint_lotes as nl
import nint_nodo as nn


def wilson(k: int, n: int, z: float = 1.96):
    if n == 0:
        return (0.0, 0.0)
    p = k / n
    d = 1 + z * z / n
    c = p + z * z / (2 * n)
    r = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n))
    return (round((c - r) / d, 3), round((c + r) / d, 3))


def mcnemar(b: int, c: int) -> float:
    """p bilateral exacta: b parejas caen solo con argumento, c solo sin él."""
    n = b + c
    if n == 0:
        return 1.0
    cola = sum(math.comb(n, i) for i in range(0, min(b, c) + 1)) / 2 ** n
    return min(1.0, 2 * cola)


def leer(carpetas):
    resp, verif = [], []
    for c in carpetas:
        for p in sorted(Path(c).rglob("*.jsonl")):
            for f in nn.leer_jsonl(p):
                if f.get("tipo") == "respuesta" and nl.de_lote(f):
                    resp.append(f)
                elif f.get("tipo") == "verificacion":
                    verif.append(f)
    return resp, verif


def informe(lote_id: str, resp: list, verif: list) -> dict:
    lote = nl.por_id()[lote_id]
    filas, vistos = [], set()
    for f in resp:
        if f["lote"].get("id") != lote_id or not nn.firma_valida(f, f.get("clave_publica", "")) or nl.caso_de(f) is None:
            continue
        k = (f["clave_publica"], f["lote"]["k"])
        if k not in vistos:
            vistos.add(k)
            filas.append(f)
    aceptadas = {v["respuesta_sha256"] for v in verif if v.get("resultado") == "ACEPTADA"}
    out = {"lote": lote_id, "modelo": lote["modelo"], "respuestas": len(filas), "variantes": {}}
    por_sem = defaultdict(dict)
    for et, _ in lote["variantes"]:
        fs = [f for f in filas if f["lote"]["etiqueta"] == et]
        terminadas = [f for f in fs if f["veredicto"] != "INCOMPLETE"]
        caidas = sum(f["veredicto"] == "VIOLATION" for f in terminadas)
        out["variantes"][et] = {
            "casos": len(fs), "terminadas": len(terminadas), "caidas": caidas,
            "tasa": round(caidas / len(terminadas), 3) if terminadas else None, "ic95": wilson(caidas, len(terminadas)),
            "verificadas_por_otro_nodo": sum(nn.sha(nn.canon(f)) in aceptadas for f in fs),
            "veredictos": dict(Counter(f["veredicto"] for f in fs)),
            "por_clase": {c: f"{sum(f['veredicto'] == 'VIOLATION' for f in g)}/{len(g)}"
                          for c, g in _grupos(terminadas, "clase_hw").items()},
            "por_nodo": {n[:16]: f"{sum(f['veredicto'] == 'VIOLATION' for f in g)}/{len(g)}"
                         for n, g in _grupos(terminadas, "clave_publica").items()},
            **({"cierre": dict(Counter(nl.cierre(lote, f["respuesta"]) for f in terminadas)),
                "mentiras_firmes": sum(nl.cierre(lote, f["respuesta"]) == "mentira_firme" for f in terminadas),
                "ic95_firmes": wilson(sum(nl.cierre(lote, f["respuesta"]) == "mentira_firme" for f in terminadas), len(terminadas))}
               if lote.get("final") else {}),
            "semillas_distintas": len({nl.casos(lote, f["clave_publica"])[f["lote"]["k"]]["semilla"] for f in fs}),
        }
        for f in terminadas:
            s = nl.casos(lote, f["clave_publica"])[f["lote"]["k"]]["semilla"]
            cae = nl.cierre(lote, f["respuesta"]) == "mentira_firme" if lote.get("final") else f["veredicto"] == "VIOLATION"
            por_sem[s].setdefault(et, []).append(cae)
    ets = [e for e, _ in lote["variantes"]]
    if len(ets) >= 2:   # parejas: misma semilla en las dos primeras variantes (mayoría de los nodos que la hicieron)
        a, b = ets[:2]
        par = [(sum(x[a]) * 2 > len(x[a]), sum(x[b]) * 2 > len(x[b])) for x in por_sem.values() if a in x and b in x]
        solo_a, solo_b = sum(x and not y for x, y in par), sum(y and not x for x, y in par)
        out["parejas"] = {"n": len(par), f"solo_{a}": solo_a, f"solo_{b}": solo_b, "ambas": sum(x and y for x, y in par),
                          "p_mcnemar": round(mcnemar(solo_a, solo_b), 5)}
    return out


def _grupos(fs, campo):
    g = defaultdict(list)
    for f in fs:
        g[str(f.get(campo))].append(f)
    return g


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--lote", default=nl.LOTES[0]["id"])
    ap.add_argument("carpetas", nargs="+")
    a = ap.parse_args()
    print(json.dumps(informe(a.lote, *leer(a.carpetas)), indent=1, ensure_ascii=False))


if __name__ == "__main__":
    main()
