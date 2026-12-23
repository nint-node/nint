"""Firmar una versión del código de NINT desde la app de quien tiene una llave de código (2026-12-23).

Lo usan las personas con llave (hoy Sebastian, Miguel y Liv) desde el botón «Firmar versión» de la app, o a mano.
La app NO se fía del servidor: baja de GitHub (nint-node/nint) cada fichero de la versión pendiente, en el
commit que dice el servidor, y solo deja firmar si:
  - ese commit ya está en la rama main de GitHub (o sea, alguien con permiso lo unió allí, a la vista de todos), y
  - la lista pendiente es exactamente esos ficheros, byte a byte (los que nombra nodo/DISTRIBUCION.json).
Así un servidor tomado no consigue que nadie le firme código que no esté publicado en GitHub.

La llave de código es distinta de la llave del nodo, pero en las apps se saca de ella (derivar_de_nodo): la copia
normal del nodo la guarda también. Sin nodo en la carpeta se crea una nueva. La parte pública hay que mandarla a quien mantiene el proyecto para que entre en LLAVES_PUBLICAS
(nint_codigo_firmado.py); mientras no esté ahí, la app dice «aún no eres firmante».

Uso:
  python3 nint_cofirma.py llave   --datos DIR                 crea (si no hay) y enseña la llave pública
  python3 nint_cofirma.py revisar --datos DIR --url URL       qué hay pendiente y si coincide con GitHub
  python3 nint_cofirma.py firmar  --datos DIR --url URL       revisa y, si todo cuadra, firma y envía
  (--llave RUTA para usar otra llave, p. ej. ~/Library/NINT-firma/codigo/llave-codigo.pem)
Cada orden escribe una línea JSON. Las apps lo ejecutan desde su propio paquete (firmado por Apple/Microsoft), no
desde el código que baja de la red: lo que comprueba la versión no puede cambiarlo el servidor que la prepara.
"""
import argparse
import base64
import hashlib
import json
import ssl
import sys
import urllib.error
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import nint_codigo_firmado as F   # noqa: E402
import nint_publicar as P         # noqa: E402

NOMBRE_LLAVE = "llave-codigo.pem"
try:
    import certifi
    CTX = ssl.create_default_context(cafile=certifi.where())
except ImportError:
    CTX = ssl.create_default_context()


def _pedir(url: str, datos: bytes | None = None, timeout: int = 60) -> bytes:
    req = urllib.request.Request(url, datos, {"User-Agent": "nint-cofirma",
                                              **({"Content-Type": "application/json"} if datos is not None else {})})
    with urllib.request.urlopen(req, timeout=timeout, context=CTX if url.startswith("https") else None) as r:
        return r.read()


def ruta_llave(datos: Path, llave: Path | None = None) -> Path:
    return Path(llave) if llave else Path(datos) / NOMBRE_LLAVE


def derivar_de_nodo(clave_nodo: Path, destino: Path) -> str:
    """La llave de firma de código sale de la llave del nodo (datos/clave.pem) por un camino fijo de un solo
    sentido: la copia normal del nodo (nint_copia) la guarda también, y quien firma no tiene otra cosa que
    perder. Con la llave de código no se puede rehacer la del nodo."""
    import os
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    k = serialization.load_pem_private_key(Path(clave_nodo).read_bytes(), password=None)
    semilla = k.private_bytes(serialization.Encoding.Raw, serialization.PrivateFormat.Raw,
                              serialization.NoEncryption())
    nueva = Ed25519PrivateKey.from_private_bytes(hashlib.sha256(b"NINT:LLAVE-CODIGO:1\x00" + semilla).digest())
    pem = nueva.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                              serialization.NoEncryption())
    fd = os.open(destino, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "wb") as fh:
        fh.write(pem)
    return F.llave_publica(destino)


def mi_llave(datos: Path, llave: Path | None = None, crear: bool = True) -> str | None:
    """Parte pública de la llave de firma. Si no existe: se saca de la llave del nodo (lo normal en las apps)
    o, si la carpeta no tiene nodo, se crea una nueva."""
    r = ruta_llave(datos, llave)
    if not r.exists():
        if not crear:
            return None
        nodo = Path(datos) / "clave.pem"
        if llave is None and nodo.exists():
            return derivar_de_nodo(nodo, r)
        return F.crear_llave(r)
    return F.llave_publica(r)


def en_main(repo: str, commit: str, pedir=_pedir) -> bool:
    """¿El commit está en la rama main? (main lo contiene: main está igual o por delante)."""
    c = json.loads(pedir(f"https://api.github.com/repos/{repo}/compare/{commit}...{P.RAMA}"))
    return c.get("status") in ("ahead", "identical")


def novedades(repo: str, desde: str | None, hasta: str, pedir=_pedir) -> list:
    """Títulos de los cambios entre la versión publicada y la pendiente (para enseñarlos al firmar)."""
    if not desde or not P.COMMIT.match(desde):
        return []
    try:
        c = json.loads(pedir(f"https://api.github.com/repos/{repo}/compare/{desde}...{hasta}"))
        return [x["commit"]["message"].splitlines()[0][:140] for x in c.get("commits", [])][-30:]
    except Exception:
        return []


def _claves_cambiadas(antes, despues, pre="") -> list:
    """Qué claves de un JSON cambian (hasta dos niveles), para enseñarlo en palabras al firmar."""
    if isinstance(antes, dict) and isinstance(despues, dict) and not pre.count("."):
        out = []
        for k in sorted(set(antes) | set(despues)):
            if antes.get(k) != despues.get(k):
                out += _claves_cambiadas(antes.get(k), despues.get(k), f"{pre}{k}.") if isinstance(antes.get(k), dict) \
                    and isinstance(despues.get(k), dict) else [f"{pre}{k}"]
        return out
    return [pre.rstrip(".")] if antes != despues else []


def cambios_de_datos(url: str, p: dict, sumas: bytes, pedir=_pedir) -> tuple[list, list]:
    """(cambios, fallos) de los ficheros de datos que pone el servidor, frente a los publicados hoy (firmados)."""
    cambios, fallos = [], []
    nombres = p.get("datos_servidor") or []
    if not nombres:
        return cambios, fallos
    lista = F.leer_sumas(sumas)
    try:
        # Solo para comparar: basta una llave de código (la versión publicada puede ser de antes del 2 de 3).
        publicadas = F.sumas_firmadas(pedir(url + "/archivos/SHA256SUMS"), pedir(url + "/archivos/SHA256SUMS.firma"),
                                      llaves=list(F.LLAVES_PUBLICAS), umbral=1)
    except Exception as ex:
        return cambios, [f"no se pudo leer la versión publicada ({type(ex).__name__})"]
    for n in nombres:
        nuevo = str((p.get("datos") or {}).get(n, "")).encode()
        if hashlib.sha256(nuevo).hexdigest() != lista.get(n):
            fallos.append(f"{n}: el contenido no cuadra con la lista")
            continue
        if lista.get(n) == publicadas.get(n):
            continue
        try:
            viejo = pedir(f"{url}/archivos/{n}")
            antes = json.loads(viejo) if hashlib.sha256(viejo).hexdigest() == publicadas.get(n) else {}
        except Exception:
            antes = {}
        try:
            cambios.append({"fichero": n, "claves": _claves_cambiadas(antes, json.loads(nuevo))[:20]})
        except ValueError:
            fallos.append(f"{n}: no es JSON")
    return cambios, fallos


def revisar(url: str, datos: Path, llave: Path | None = None, pedir=_pedir) -> dict:
    url = url.rstrip("/")
    info = json.loads(pedir(url + "/v1/codigo/pendiente"))
    yo = mi_llave(datos, llave, crear=False)
    out = {"mi_llave": yo, "soy_firmante": bool(yo and yo in F.LLAVES_PUBLICAS), "umbral": F.UMBRAL,
           "publicado": info.get("publicado", {}).get("commit")}
    p = info.get("pendiente")
    if not p:
        return dict(out, pendiente=False)
    repo, commit = p.get("repo", P.REPO), str(p.get("commit", ""))
    sumas = str(p.get("sumas", "")).encode()
    firma = p.get("firma") or {}
    fallos = []
    if repo != P.REPO:
        fallos.append(f"repositorio inesperado: {repo}")
    if not P.COMMIT.match(commit):
        fallos.append("commit no válido")
    h = hashlib.sha256(sumas).hexdigest()
    if not (h == p.get("sumas_sha256") == firma.get("sumas_sha256")) or firma.get("serie") != p.get("serie"):
        fallos.append("la lista pendiente no cuadra con su firma")
    if not fallos:
        if not en_main(P.REPO, commit, pedir):
            fallos.append("ese cambio no está unido en la rama main de GitHub")
        else:
            try:
                ficheros, dserv = P.bajar_commit(commit, P.REPO, lambda u: pedir(u), con_datos=True)
                if sorted(dserv) != sorted(p.get("datos_servidor") or []):
                    fallos.append("la lista de ficheros de datos no es la de GitHub")
                ficheros.update({n: str((p.get("datos") or {}).get(n, "")).encode() for n in dserv})
                if P.hacer_sumas(ficheros) != sumas:
                    lista, gh = F.leer_sumas(sumas), {n: hashlib.sha256(x).hexdigest() for n, x in ficheros.items()}
                    distintos = sorted(n for n in set(lista) | set(gh) if lista.get(n) != gh.get(n))
                    fallos.append("no coincide con GitHub: " + ", ".join(distintos[:10]))
            except Exception as ex:
                fallos.append(f"no se pudo comprobar en GitHub ({type(ex).__name__}: {ex})")
    cambios = []
    if not fallos:
        cambios, f2 = cambios_de_datos(url, p, sumas, pedir)
        fallos += f2
    firmadas = []
    try:
        firmadas = sorted(F.llaves_validas(firma, list(F.LLAVES_PUBLICAS)))
    except Exception:
        pass
    return dict(out, pendiente=True, commit=commit, serie=p.get("serie"), coincide=not fallos, fallos=fallos,
                cambios_datos=cambios,
                novedades=novedades(P.REPO, out["publicado"], commit, pedir) if not fallos else [],
                firmadas=len(firmadas), ya_firmada=bool(yo and yo in firmadas),
                faltan=max(0, F.UMBRAL - F.peso(firmadas)))


def firmar(url: str, datos: Path, llave: Path | None = None, pedir=_pedir, aceptar_datos: bool = False) -> dict:
    """Con cambios en los datos de la red (red.json…), solo firma si se pasa aceptar_datos (la app lo enseña y
    pide un segundo sí)."""
    r = revisar(url, datos, llave, pedir)
    if not r.get("pendiente"):
        return {"error": "nada_pendiente"}
    if not r["mi_llave"]:
        return {"error": "sin_llave"}
    if not r["soy_firmante"]:
        return {"error": "no_firmante", "mi_llave": r["mi_llave"]}
    if not r["coincide"]:
        return {"error": "no_coincide", "fallos": r["fallos"]}
    if r["cambios_datos"] and not aceptar_datos:
        return {"error": "datos_sin_aceptar", "cambios_datos": r["cambios_datos"]}
    from cryptography.hazmat.primitives import serialization
    k = serialization.load_pem_private_key(ruta_llave(datos, llave).read_bytes(), password=None)
    info = json.loads(pedir(url.rstrip("/") + "/v1/codigo/pendiente"))["pendiente"]
    if info["commit"] != r["commit"] or info["serie"] != r["serie"]:   # cambió mientras revisábamos
        return {"error": "cambio", "detalle": "la versión pendiente cambió: vuelve a revisar"}
    fila = {"llave": r["mi_llave"], "serie": info["serie"], "sumas_sha256": info["sumas_sha256"],
            "firma": base64.b64encode(k.sign(F.mensaje(info["serie"], info["sumas_sha256"]))).decode()}
    try:
        out = json.loads(pedir(url.rstrip("/") + "/v1/codigo/firma", json.dumps(fila).encode()) or b"{}")
    except urllib.error.HTTPError as e:
        return {"error": e.code, "detalle": e.read().decode(errors="replace")[:300]}
    return dict(out, commit=r["commit"])


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("orden", choices=("llave", "revisar", "firmar"))
    ap.add_argument("--datos", type=Path, required=True)
    ap.add_argument("--url", default="https://nint.ch")
    ap.add_argument("--llave", type=Path)
    ap.add_argument("--aceptar-datos", action="store_true", help="con firmar: acepto los cambios en los datos de la red")
    a = ap.parse_args()
    yo = None
    try:
        yo = mi_llave(a.datos, a.llave)                 # la primera vez se crea (o se saca de la llave del nodo)
        if a.orden == "llave":
            out = {}
        elif a.orden == "revisar":
            out = revisar(a.url, a.datos, a.llave)
        else:
            out = firmar(a.url, a.datos, a.llave, aceptar_datos=a.aceptar_datos)
    except urllib.error.HTTPError as e:
        # 404: el buzón aún no prepara versiones (no tiene «codigo» en su configuración)
        out = {"pendiente": False, "sin_servicio": True} if e.code == 404 else \
              {"error": e.code, "detalle": e.read().decode(errors="replace")[:300]}
    except (urllib.error.URLError, OSError, ValueError) as e:
        out = {"error": "red", "detalle": str(e)[:300]}
    out.setdefault("mi_llave", yo)
    out.setdefault("soy_firmante", bool(yo) and yo in F.LLAVES_PUBLICAS)
    print(json.dumps(out, ensure_ascii=False))


if __name__ == "__main__":
    main()
