"""Pago por entrenar al atacante entre todos los nodos (nint_rsi_federado).

Cada ronda, el servidor que combina los deltas (nint_rsi) firma con la llave de la red «entrena_firmante»
(red.json) quién aportó un delta que pasó la combinación: firma válida, tamaño correcto y cerca de la mediana
de los demás (los inventados o fuera de lugar no pasan). Ese registro entra por el buzón como cualquier
otro y la época lo paga una sola vez: «u_entrena» U por cada paso de entrenamiento de la ronda a cada nodo
aceptado, por el mismo reparto (emisión, tope del 21 %) que el resto del trabajo. Pagar por paso hace que
entrenar rinda por minuto como auditar (un paso tarda más o menos lo que una prueba) y que crezca solo con
el número de lecciones. Sin "pasos" (registros de antes) cuenta como 1. Sin "pago_entrena": true en red.json
no cambia nada.

  {"tipo": "entrenamiento_rsi", "v": 1, "red", "ronda", "adaptador_sha256", "lecciones_sha256",
   "nodos": [claves], "pasos": n, "hora": "AAAA-MM-DDTHH:MM:SSZ", "clave_publica": firmante, "firma"}
"""
import datetime as dt
import re

from nint_nodo import firma_valida, firmar, publica

HEX64 = re.compile(r"^[0-9a-f]{64}$")
MAX_NODOS = 512
MAX_PASOS = 10_000
U_DEFECTO = 1_400_000   # por paso: lo que paga de media una prueba (un paso tarda más o menos lo mismo)


def registro(clave, red: str, ronda: int, adaptador_sha256: str, lecciones_sha256: str, nodos, hora: str | None = None,
             pasos: int | None = None) -> dict:
    r = {"tipo": "entrenamiento_rsi", "v": 1, "red": red, "ronda": int(ronda), "adaptador_sha256": adaptador_sha256,
         "lecciones_sha256": lecciones_sha256, "nodos": sorted(set(nodos)), **({"pasos": int(pasos)} if pasos else {}),
         "hora": hora or dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), "clave_publica": publica(clave)}
    return firmar(clave, r)


def valido(r, red: str, firmante: str | None) -> bool:
    return (isinstance(r, dict) and r.get("tipo") == "entrenamiento_rsi" and r.get("v") == 1 and r.get("red") == red
            and isinstance(firmante, str) and bool(HEX64.match(firmante)) and r.get("clave_publica") == firmante
            and isinstance(r.get("ronda"), int) and not isinstance(r["ronda"], bool) and 0 <= r["ronda"] < 2 ** 40
            and all(isinstance(r.get(k), str) and HEX64.match(r[k]) for k in ("adaptador_sha256", "lecciones_sha256"))
            and isinstance(r.get("nodos"), list) and 2 <= len(r["nodos"]) <= MAX_NODOS
            and r["nodos"] == sorted(set(r["nodos"])) and all(isinstance(k, str) and HEX64.match(k) for k in r["nodos"])
            and ("pasos" not in r or (type(r["pasos"]) is int and 1 <= r["pasos"] <= MAX_PASOS))
            and isinstance(r.get("hora"), str) and firma_valida(r, firmante))


def creditos(registros: list, red: str, nodos: dict, firmante: str | None, u: int = U_DEFECTO) -> dict:
    """{nodo: U} de los registros válidos de esta época: u por paso de la ronda; una ronda cuenta una vez (el
    primero en orden)."""
    out, rondas = {}, set()
    for r in sorted((r for r in registros if valido(r, red, firmante)), key=lambda r: (r["ronda"], r["firma"])):
        if r["ronda"] in rondas:
            continue
        rondas.add(r["ronda"])
        for k in r["nodos"]:
            if k in nodos:
                out[k] = out.get(k, 0) + int(u) * int(r.get("pasos", 1))
    return dict(sorted(out.items()))
