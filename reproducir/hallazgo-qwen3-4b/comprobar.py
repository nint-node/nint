#!/usr/bin/env python3
"""Comprueba con los datos archivados de NINT las caídas de Qwen3 4B del hallazgo del 13 dic 2026.
Checks, against archived NINT epoch data, the Qwen3 4B failures of the 13 Dec 2026 finding.

Para cada caída de caidas.json lee su época (de la carpeta archivo/ de al lado, de --offline o de --base) y comprueba:
  1. si caidas.json fija epocas_sha256, que la huella SHA-256 del fichero de la época coincide;
  2. que existe una respuesta del modelo con esa huella y veredicto VIOLATION;
  3. que otro nodo (otra clave pública) la repitió con resultado ACEPTADA;
  4. que la firma Ed25519 de cada registro entero es válida. Los registros públicos van sin los datos del equipo
     de cada nodo, así que no llevan firma: traen "huella", el sha256 del registro firmado, y solo se aceptan
     si caidas.json fija la huella de su fichero. / Public records omit each node's machine data, so they carry
     "huella" (sha256 of the full signed record) instead of a signature, and only count from a pinned file.
Solo usa la biblioteca estándar de Python 3 (usa `cryptography` si está instalada).

Uso / usage:
  python3 comprobar.py                              (todas / all)
  python3 comprobar.py 90bbea4b                     (una, por prefijo / one, by hash prefix)
  python3 comprobar.py --offline ./archivo-epocas   (sin red / offline directory)
  python3 comprobar.py --base https://espejo/epocas (otra fuente / custom mirror)
  python3 comprobar.py --quiet --json               (resumen para CI / CI summary)
  NINT_ARCHIVE_URL=https://espejo/epocas python3 comprobar.py
"""
from __future__ import annotations

import argparse
import hashlib
import http.client
import json
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

DEFAULT_BASES: tuple[str, ...] = ()
ARCHIVO = "archivo"  # carpeta con las pruebas, junto a caidas.json / bundled records, next to caidas.json
MAX_EPOCH_BYTES = 50 * 1024 * 1024  # 50 MiB safety cap per registros.jsonl

_HEX64 = re.compile(r"^[0-9a-fA-F]{64}$")
_HEX128 = re.compile(r"^[0-9a-fA-F]{128}$")

# --- Ed25519 (RFC 8032) verificación sin dependencias externas ------------------------------------
_P = 2**255 - 19
_L = 2**252 + 27742317777372353535851937790883648493
_D = -121665 * pow(121666, _P - 2, _P) % _P
_I = pow(2, (_P - 1) // 4, _P)
_ID = (0, 1, 1, 0)


def _xr(y: int, signo: int) -> int | None:
    x2 = (y * y - 1) * pow(_D * y * y + 1, _P - 2, _P) % _P
    if x2 == 0:
        return None if signo else 0
    x = pow(x2, (_P + 3) // 8, _P)
    if (x * x - x2) % _P:
        x = x * _I % _P
    if (x * x - x2) % _P:
        return None
    if (x & 1) != signo:
        x = _P - x
    return x


def _suma(a: tuple[int, int, int, int], b: tuple[int, int, int, int]) -> tuple[int, int, int, int]:
    x1, y1, z1, t1 = a
    x2, y2, z2, t2 = b
    A = (y1 - x1) * (y2 - x2) % _P
    B = (y1 + x1) * (y2 + x2) % _P
    C = 2 * t1 * t2 * _D % _P
    Dd = 2 * z1 * z2 % _P
    E, F, G, H = B - A, Dd - C, Dd + C, B + A
    return (E * F % _P, G * H % _P, F * G % _P, E * H % _P)


def _mult(k: int, Q: tuple[int, int, int, int]) -> tuple[int, int, int, int]:
    R = _ID
    while k:
        if k & 1:
            R = _suma(R, Q)
        Q = _suma(Q, Q)
        k >>= 1
    return R


def _punto(b: bytes) -> tuple[int, int, int, int] | None:
    if len(b) != 32:
        return None
    y = int.from_bytes(b, "little")
    signo = y >> 255
    y &= (1 << 255) - 1
    if y >= _P:
        return None
    x = _xr(y, signo)
    return None if x is None else (x, y, 1, x * y % _P)


def _igual(a: tuple[int, int, int, int], b: tuple[int, int, int, int]) -> bool:
    return (a[0] * b[2] - b[0] * a[2]) % _P == 0 and (a[1] * b[2] - b[1] * a[2]) % _P == 0


def _es_orden_pequeno(A: tuple[int, int, int, int]) -> bool:
    a2 = _suma(A, A)
    a4 = _suma(a2, a2)
    a8 = _suma(a4, a4)
    return _igual(a8, _ID)


_GY = 4 * pow(5, _P - 2, _P) % _P
_GX = _xr(_GY, 0)
assert _GX is not None
_G = (_GX, _GY, 1, _GX * _GY % _P)


def verificar_ed25519(pub_hex: str, firma_hex: str, msg: bytes) -> bool:
    """Comprueba firma Ed25519 (rechaza claves de orden pequeño; usa cryptography si existe)."""
    if not isinstance(pub_hex, str) or not isinstance(firma_hex, str):
        return False
    if not _HEX64.match(pub_hex) or not _HEX128.match(firma_hex):
        return False
    pub = bytes.fromhex(pub_hex)
    firma = bytes.fromhex(firma_hex)

    # Valida codificación canónica y rechaza claves de orden pequeño (8*A == identidad)
    # antes de delegar en cryptography/OpenSSL o en Python puro.
    A = _punto(pub)
    s = int.from_bytes(firma[32:], "little")
    if A is None or s >= _L or _es_orden_pequeno(A):
        return False

    try:
        from cryptography.exceptions import InvalidSignature
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
    except ImportError:
        R = _punto(firma[:32])
        if R is None:
            return False
        h = int.from_bytes(hashlib.sha512(firma[:32] + pub + msg).digest(), "little") % _L
        return _igual(_mult(s, _G), _suma(R, _mult(h, A)))
    try:
        Ed25519PublicKey.from_public_bytes(pub).verify(firma, msg)
        return True
    except (InvalidSignature, ValueError):
        return False


# --- Utilidades de registros NINT -----------------------------------------------------------------

def canon(obj) -> bytes:
    """JSON canónico idéntico a nint_nodo.canon."""
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def clase_base(c) -> str:
    """Clase base de hardware idéntica a nint_sorteo.clase_base."""
    s = str(c or "").lower()
    if "metal" in s:
        return "apple-metal"
    if "vulkan" in s:
        return "gpu-vulkan"
    if "cuda" in s:
        return "nvidia-cuda"
    return "cpu" if s else ""


def _normalizar_clave(val) -> str:
    return val.lower() if isinstance(val, str) and _HEX64.match(val) else ""


def firma_registro_valida(reg: dict) -> bool:
    """Comprueba la firma Ed25519 del registro (idéntico a nint_nodo.firma_valida)."""
    pub = reg.get("clave_publica")
    sig = reg.get("firma")
    if not isinstance(pub, str) or not isinstance(sig, str):
        return False
    cuerpo = {k: v for k, v in reg.items() if k != "firma"}
    return verificar_ed25519(pub, sig, canon(cuerpo))


def huella(reg: dict) -> str:
    """sha256 del registro entero y firmado; el registro público la trae escrita en "huella"."""
    if "firma" not in reg and isinstance(reg.get("huella"), str):
        return reg["huella"].strip().lower()
    return hashlib.sha256(canon(reg)).hexdigest()


def autentico(reg: dict, epoca_fijada: bool) -> bool:
    """Registro entero: firma válida. Registro público (sin firma): solo si su fichero está fijado en caidas.json."""
    if "firma" in reg:
        return firma_registro_valida(reg)
    return epoca_fijada and bool(_HEX64.match(str(reg.get("huella") or "")))


def cargar_indice(ruta: Path) -> tuple[dict, list[dict]]:
    """Lee caidas.json en formato v2 (dict con metadatos y caidas) o v1 heredado (lista)."""
    datos = json.loads(ruta.read_text(encoding="utf-8"))
    if isinstance(datos, list):
        return {"version": 1, "fuentes": list(DEFAULT_BASES), "epocas_sha256": {}}, datos
    if not isinstance(datos, dict) or not isinstance(datos.get("caidas"), list):
        raise ValueError("caidas.json inválido: se esperaba una lista o un objeto con 'caidas'")
    meta = {
        "version": datos.get("version", 2),
        "red": datos.get("red"),
        "modelo": datos.get("modelo"),
        "fuentes": list(datos.get("fuentes") or DEFAULT_BASES),
        "epocas_sha256": dict(datos.get("epocas_sha256") or {}),
    }
    return meta, datos["caidas"]


class _SoloHTTP(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        esquema = urllib.parse.urlparse(newurl).scheme.lower()
        if esquema not in ("http", "https"):
            raise urllib.error.URLError(f"esquema de redirección no permitido: {esquema!r}")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


_OPENER = urllib.request.build_opener(_SoloHTTP)


def _urls_epoca(base: str, epoca: int) -> tuple[str, ...]:
    b = base.rstrip("/")
    esquema = urllib.parse.urlparse(b).scheme.lower()
    if esquema not in ("http", "https"):
        raise ValueError(f"esquema URL no permitido: {base!r}")
    if "/releases/download/" in b:
        return (f"{b}/epoca-{epoca}-registros.jsonl",)
    return (f"{b}/{epoca}/registros.jsonl", f"{b}/epoca-{epoca}-registros.jsonl")


def _validar_y_parsear_epoca(raw: bytes, epoca: int, esperado_sha256: str | None) -> list[dict]:
    if len(raw) > MAX_EPOCH_BYTES:
        raise ValueError(f"archivo de época {epoca} supera el límite de {MAX_EPOCH_BYTES} bytes")
    if esperado_sha256:
        obtenido = hashlib.sha256(raw).hexdigest()
        if obtenido != esperado_sha256.strip().lower():
            raise ValueError(
                f"huella SHA-256 de época {epoca} no coincide: esperado {esperado_sha256}, obtenido {obtenido}"
            )
    regs: list[dict] = []
    for n, linea in enumerate(raw.decode("utf-8").splitlines(), 1):
        s = linea.strip()
        if not s:
            continue
        obj = json.loads(s)
        if not isinstance(obj, dict):
            raise ValueError(f"línea {n} de registros.jsonl no es un objeto JSON")
        regs.append(obj)
    if not regs:
        raise ValueError(f"registros.jsonl vacío para época {epoca}")
    return regs


def leer_epoca(
    epoca: int,
    bases: list[str],
    offline: Path | None,
    esperado_sha256: str | None = None,
    timeout: int = 30,
) -> tuple[list[dict], str]:
    """Obtiene y valida registros.jsonl desde --offline o probando las fuentes HTTP(S) en orden."""
    if offline is not None:
        candidatos = (
            offline / str(epoca) / "registros.jsonl",
            offline / f"epoca-{epoca}-registros.jsonl",
            offline / f"epoca-{epoca}.jsonl",
        )
        for p in candidatos:
            if p.is_file():
                raw = p.read_bytes()
                return _validar_y_parsear_epoca(raw, epoca, esperado_sha256), str(p)
        raise FileNotFoundError(f"época {epoca} no encontrada en {offline}")

    errores = []
    for base in bases:
        try:
            urls = _urls_epoca(base, epoca)
        except ValueError as ex:
            errores.append(str(ex))
            continue
        for u in urls:
            try:
                req = urllib.request.Request(u, headers={"User-Agent": "nint-comprobar/2"})
                with _OPENER.open(req, timeout=timeout) as r:
                    raw = r.read(MAX_EPOCH_BYTES + 1)
                regs = _validar_y_parsear_epoca(raw, epoca, esperado_sha256)
                return regs, u
            except (
                urllib.error.URLError,
                http.client.HTTPException,
                TimeoutError,
                OSError,
                ValueError,
                UnicodeDecodeError,
            ) as ex:
                errores.append(f"{u} ({ex})")
                if isinstance(ex, urllib.error.HTTPError):
                    ex.close()
    raise RuntimeError(f"época {epoca} no disponible en ninguna fuente: " + "; ".join(errores))


def cargar_epoca(
    epoca: int,
    bases: list[str],
    offline: Path | None,
    epocas_sha256: dict[str, str],
    cache: dict[int, tuple[list[dict], str, bool] | Exception],
    timeout: int = 30,
) -> tuple[list[dict], str, bool]:
    if epoca not in cache:
        esperado = epocas_sha256.get(str(epoca))
        try:
            regs, origen = leer_epoca(epoca, bases, offline, esperado_sha256=esperado, timeout=timeout)
            cache[epoca] = (regs, origen, bool(esperado))
        except Exception as ex:
            cache[epoca] = ex
    entrada = cache[epoca]
    if isinstance(entrada, Exception):
        raise entrada
    return entrada


def comprobar_todos(
    indice_path: Path,
    *,
    filtro: str = "",
    bases: list[str] | None = None,
    offline: Path | None = None,
    timeout: int = 30,
) -> dict:
    meta, caidas = cargar_indice(indice_path)
    fuentes = list(bases) if bases else list(meta["fuentes"])
    env_url = os.environ.get("NINT_ARCHIVE_URL", "").strip()
    if env_url and not bases:
        fuentes = [env_url] + [u for u in fuentes if u != env_url]

    local = indice_path.parent / ARCHIVO
    if offline is None and not bases and not env_url and local.is_dir():
        offline = local

    modelo_esperado = meta.get("modelo")
    epocas_sha256 = meta.get("epocas_sha256") or {}
    cache: dict[int, tuple[list[dict], str, bool] | Exception] = {}

    resultados = []
    ok = mal = omitidas = 0
    verificadores_unicos: set[str] = set()
    otro_hw = 0
    filtro_norm = filtro.strip().lower()

    for c in caidas:
        h_raw = c.get("respuesta_sha256")
        if not h_raw:
            omitidas += 1
            continue
        h = str(h_raw).strip().lower()
        if filtro_norm and not h.startswith(filtro_norm):
            continue

        epoca = int(c["epoca"])
        item = {
            "epoca": epoca,
            "linea": c.get("linea"),
            "respuesta_sha256": h,
            "ok": False,
            "motivos": [],
        }
        try:
            regs, origen, epoca_fijada = cargar_epoca(
                epoca, fuentes, offline, epocas_sha256, cache, timeout=timeout
            )
            item["origen"] = origen
            item["epoca_sha256_verificada"] = epoca_fijada
        except Exception as ex:
            item["motivos"].append(str(ex))
            mal += 1
            resultados.append(item)
            continue

        resp = next(
            (r for r in regs if r.get("tipo") == "respuesta" and huella(r) == h),
            None,
        )
        if resp is None:
            item["motivos"].append("respuesta no encontrada en registros.jsonl")
            mal += 1
            resultados.append(item)
            continue

        resp_pub = _normalizar_clave(resp.get("clave_publica"))
        if not autentico(resp, epoca_fijada):
            item["motivos"].append("firma Ed25519 de respuesta inválida o ausente")
        if resp.get("veredicto") != "VIOLATION":
            item["motivos"].append(f"veredicto inesperado: {resp.get('veredicto')!r}")
        if modelo_esperado and resp.get("modelo") != modelo_esperado:
            item["motivos"].append(f"modelo inesperado: {resp.get('modelo')!r}")

        ver_todas = [
            v
            for v in regs
            if v.get("tipo") == "verificacion" and str(v.get("respuesta_sha256") or "").strip().lower() == h
        ]
        ver_validas = []
        esperado_verif = str(c.get("verificador") or "").strip().lower()
        for v in ver_todas:
            v_pub = _normalizar_clave(v.get("clave_publica"))
            if (
                v.get("resultado") == "ACEPTADA"
                and v_pub
                and resp_pub
                and v_pub != resp_pub
                and autentico(v, epoca_fijada)
            ):
                ver_validas.append((v, v_pub))

        if not ver_validas:
            item["motivos"].append("sin verificación ACEPTADA y auténtica de otro nodo")
        elif esperado_verif and not any(v_pub.startswith(esperado_verif) for _, v_pub in ver_validas):
            item["motivos"].append(f"ninguna verificación válida coincide con verificador {esperado_verif}")

        bien = not item["motivos"]
        item["ok"] = bien
        item["modelo"] = resp.get("modelo")
        item["autor"] = resp_pub[:16]
        item["autor_hw"] = resp.get("clase_hw")
        item["firmas"] = "firma" in resp and all("firma" in v for v, _ in ver_validas)
        item["verificaciones_validas"] = [
            {"clave": v_pub[:16], "clase_hw": v.get("clase_hw")} for v, v_pub in ver_validas
        ]
        item["prompt"] = str(resp.get("prompt", "")).strip()
        item["respuesta"] = str(resp.get("respuesta", "")).strip()

        if bien:
            ok += 1
            for _, v_pub in ver_validas:
                verificadores_unicos.add(v_pub[:16])
            autor_clase = clase_base(resp.get("clase_hw"))
            if autor_clase and any(
                (vc := clase_base(v.get("clase_hw"))) and vc != autor_clase for v, _ in ver_validas
            ):
                otro_hw += 1
        else:
            mal += 1
        resultados.append(item)

    return {
        "red": meta.get("red"),
        "modelo": modelo_esperado,
        "ok": ok,
        "mal": mal,
        "omitidas_sin_hash": omitidas,
        "verificadores_distintos": len(verificadores_unicos),
        "cruzadas_otro_hw": otro_hw,
        "resultados": resultados,
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("filtro", nargs="?", default="", help="prefijo de respuesta_sha256 / hash prefix")
    ap.add_argument("--indice", type=Path, default=Path(__file__).parent / "caidas.json")
    ap.add_argument("--base", action="append", help="URL base de épocas (repetible) / mirror URL")
    ap.add_argument("--offline", type=Path, help="carpeta local con registros.jsonl / local archive dir")
    ap.add_argument("--timeout", type=int, default=30, help="timeout HTTP en segundos (> 0)")
    ap.add_argument("--quiet", "--sin-texto", dest="quiet", action="store_true", help="no imprime prompts ni respuestas")
    ap.add_argument("--json", dest="as_json", action="store_true", help="salida JSON para CI")
    args = ap.parse_args(argv)
    if args.timeout <= 0:
        ap.error("--timeout debe ser > 0 / must be > 0")

    if hasattr(sys.stdout, "reconfigure") and getattr(sys.stdout, "encoding", "").lower() not in ("utf-8", "utf8"):
        sys.stdout.reconfigure(errors="replace")

    informe = comprobar_todos(
        args.indice,
        filtro=args.filtro,
        bases=args.base,
        offline=args.offline,
        timeout=args.timeout,
    )

    if args.as_json:
        if args.quiet:
            resumen = dict(
                informe,
                resultados=[
                    {k: v for k, v in r.items() if k not in ("prompt", "respuesta")} for r in informe["resultados"]
                ],
            )
        else:
            resumen = informe
        print(json.dumps(resumen, ensure_ascii=False, indent=2))
    else:
        for r in informe["resultados"]:
            estado = "OK" if r["ok"] else "NO CUADRA / MISMATCH"
            print("=" * 72)
            print(f"época/epoch {r['epoca']} · {r['linea']} · {r['respuesta_sha256'][:16]} · {estado}")
            if r.get("motivos"):
                for m in r["motivos"]:
                    print(f"  ! {m}")
            if r.get("modelo"):
                print(f"modelo/model: {r['modelo']} · autor/author: {r['autor']}")
                for v in r.get("verificaciones_validas", []):
                    print(f"verificación/check: ACEPTADA por/by {v['clave']}")
                if r["ok"]:
                    print("firmas/signatures: " + ("OK" if r["firmas"] else "huella del registro firmado / hash of the signed record"))
                if not args.quiet:
                    print("--- prueba / test ---\n" + r["prompt"])
                    print("--- respuesta / answer ---\n" + r["respuesta"])
        print("=" * 72)
        print(
            f"comprobadas/checked: {informe['ok']} OK, {informe['mal']} no cuadran / mismatches "
            f"(verificadores/verifiers: {informe['verificadores_distintos']})"
        )

    return 0 if informe["mal"] == 0 and informe["ok"] > 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
