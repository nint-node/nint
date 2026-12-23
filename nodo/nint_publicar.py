"""Publicar el código de los nodos sin depender de un solo equipo (firma M de N, 2026-12-23).

Antes: alguien con acceso al servidor subía los ficheros y luego firmaba SHA256SUMS en su Mac con la única llave
de código. Si ese Mac estaba apagado, no se publicaba nada.

Ahora, en tres pasos y sin que nadie entre al servidor:
  1. preparar (lo hace el servidor solo, cada pocos minutos): copia de GitHub (nint-node/nint, rama main) los
     ficheros que nombra nodo/DISTRIBUCION.json en ese commit, hace la lista de huellas SHA256SUMS y la deja
     «pendiente» con un SHA256SUMS.firma todavía sin firmas. El servidor no tiene ninguna llave.
  2. firmar (cada persona con llave de código, desde su app; ver nint_cofirma.py): su app vuelve a bajar esos
     ficheros de GitHub por su cuenta, comprueba que la lista pendiente es exactamente ese commit de main y
     firma. La firma llega al buzón (POST /v1/codigo/firma), que solo la guarda si es válida.
  3. publicar (el servidor, en cuanto hay firmas suficientes): pasa los ficheros pendientes a la carpeta de
     descargas (los ficheros primero, SHA256SUMS y su firma al final).

Los nodos no se fían del servidor: solo instalan una lista firmada con peso UMBRAL (la llave histórica sola, o dos de las otras)
(nint_codigo_firmado.py). Mientras queden apps con el verificador viejo (una sola llave), el servidor espera
además la firma de la llave histórica ("exigir_historica" en la configuración del buzón), que es la única que
esas apps leen; así ningún nodo deja de recibir código durante el cambio.

Configuración (en /etc/nint-buzon.json): "archivos" (carpeta de descargas, la de siempre), "codigo" (carpeta de
trabajo: pendiente/ y publicado.json), "exigir_historica" (true hasta que no queden apps viejas).

Uso en el servidor:
  python3 nint_publicar.py preparar  --conf /etc/nint-buzon.json [--commit SHA]   (temporizador cada 10 min)
  python3 nint_publicar.py estado    --conf /etc/nint-buzon.json
"""
import argparse
import base64
import datetime as dt
import hashlib
import json
import os
import re
import shutil
import time
import urllib.request
from pathlib import Path

import nint_codigo_firmado as F

REPO = "nint-node/nint"
RAMA = "main"
MANIFIESTO = "nodo/DISTRIBUCION.json"
NOMBRE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,80}$")
RUTA = re.compile(r"^[A-Za-z0-9._/-]{1,200}$")
COMMIT = re.compile(r"^[0-9a-f]{40}$")


def _pedir(url: str, timeout: int = 60) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": "nint-publicar"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


def crudo(repo: str, commit: str, ruta: str, pedir=_pedir) -> bytes:
    return pedir(f"https://raw.githubusercontent.com/{repo}/{commit}/{ruta}")


def ultimo_commit(repo: str = REPO, rama: str = RAMA, pedir=_pedir) -> str:
    sha = json.loads(pedir(f"https://api.github.com/repos/{repo}/commits/{rama}"))["sha"]
    if not COMMIT.match(sha):
        raise ValueError("commit raro")
    return sha


def datos_servidor(datos: bytes) -> list:
    """Ficheros de DATOS de la red que no pueden ir en GitHub (red.json lleva direcciones de servidores): los
    pone el servidor. Quien firma los ve aparte, con lo que cambia en ellos, y los acepta a sabiendas."""
    m = json.loads(datos)
    out = [n for n in m.get("datos_servidor", []) if isinstance(n, str) and NOMBRE.match(n) and n.endswith(".json")]
    if set(out) & set(m.get("archivos", {})):
        raise ValueError("un fichero no puede venir de GitHub y del servidor a la vez")
    return out


def leer_manifiesto(datos: bytes) -> dict:
    """{nombre servido: ruta en el repo}. Lanza ValueError si no es válido."""
    m = json.loads(datos)
    if m.get("formato") != "nint-distribucion-1" or not isinstance(m.get("archivos"), dict) or not m["archivos"]:
        raise ValueError("DISTRIBUCION.json no válido")
    out = {}
    for nombre, ruta in m["archivos"].items():
        if not (isinstance(nombre, str) and NOMBRE.match(nombre) and isinstance(ruta, str) and RUTA.match(ruta)
                and ".." not in ruta and not ruta.startswith("/")):
            raise ValueError(f"entrada no válida en DISTRIBUCION.json: {nombre!r}")
        if nombre in ("SHA256SUMS", "SHA256SUMS.firma"):
            raise ValueError("DISTRIBUCION.json no puede nombrar SHA256SUMS")
        out[nombre] = ruta
    return out


def hacer_sumas(ficheros: dict) -> bytes:
    """{nombre: bytes} -> SHA256SUMS (orden por nombre, dos espacios, como sha256sum)."""
    return "".join(f"{hashlib.sha256(ficheros[n]).hexdigest()}  {n}\n" for n in sorted(ficheros)).encode()


def bajar_commit(commit: str, repo: str = REPO, pedir=_pedir, con_datos: bool = False):
    """{nombre: bytes} de todo lo que el manifiesto toma de GitHub en ese commit (y, con con_datos, también la
    lista de ficheros de datos que pone el servidor)."""
    raw = crudo(repo, commit, MANIFIESTO, pedir)
    man = leer_manifiesto(raw)
    fich = {n: crudo(repo, commit, r, pedir) for n, r in man.items()}
    return (fich, datos_servidor(raw)) if con_datos else fich


def dato_actual(conf: dict, nombre: str) -> bytes:
    """El fichero de datos que el servidor quiere publicar: el preparado en <codigo>/datos/ si lo hay; si no, el
    que se sirve hoy (sin cambios)."""
    for d in (Path(conf["codigo"]) / "datos", Path(conf["archivos"])):
        if (d / nombre).is_file():
            return (d / nombre).read_bytes()
    raise FileNotFoundError(f"falta el fichero de datos {nombre}")


def _escribir(p: Path, datos: bytes) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(p.name + ".tmp")
    tmp.write_bytes(datos)
    tmp.replace(p)


def preparar(conf: dict, commit: str | None = None, pedir=_pedir, ahora=None) -> dict:
    """Deja pendiente la versión de ese commit (por defecto, el último de main). No hace nada si ya está
    publicada o ya está pendiente. Una versión nueva sustituye a la pendiente (sus firmas eran de otra lista)."""
    archivos, trabajo = Path(conf["archivos"]), Path(conf["codigo"])
    commit = commit or ultimo_commit(conf.get("repo", REPO), pedir=pedir)
    if not COMMIT.match(commit):
        raise ValueError("commit no válido")
    pend = trabajo / "pendiente"
    prop = _leer(pend / "propuesta.json")
    ficheros, datos = bajar_commit(commit, conf.get("repo", REPO), pedir, con_datos=True)
    for n in datos:
        ficheros[n] = dato_actual(conf, n)
    sumas = hacer_sumas(ficheros)
    if prop.get("sumas_sha256") == hashlib.sha256(sumas).hexdigest():
        return {"estado": "ya pendiente", "commit": commit}
    actual = archivos / "SHA256SUMS"
    if actual.exists() and actual.read_bytes() == sumas:
        _escribir(trabajo / "publicado.json", json.dumps(dict(_leer(trabajo / "publicado.json"), commit=commit)).encode())
        return {"estado": "ya publicada", "commit": commit}
    serie = int(ahora or time.time())
    try:
        serie = max(serie, int(json.loads((archivos / "SHA256SUMS.firma").read_text())["serie"]) + 1)
    except Exception:
        pass
    nuevo = trabajo / "pendiente.nuevo"
    shutil.rmtree(nuevo, ignore_errors=True)
    for n, x in ficheros.items():
        _escribir(nuevo / "ficheros" / n, x)
    h = hashlib.sha256(sumas).hexdigest()
    _escribir(nuevo / "SHA256SUMS", sumas)
    _escribir(nuevo / "SHA256SUMS.firma", json.dumps(
        {"formato": F.FORMATO, "serie": serie,
         "fecha": dt.datetime.fromtimestamp(serie, dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
         "sumas_sha256": h, "firmas": []}, indent=1).encode())
    _escribir(nuevo / "propuesta.json", json.dumps({"commit": commit, "serie": serie, "sumas_sha256": h,
                                                    "repo": conf.get("repo", REPO), "datos_servidor": datos}).encode())
    shutil.rmtree(pend, ignore_errors=True)
    nuevo.replace(pend)
    return {"estado": "pendiente", "commit": commit, "serie": serie, "ficheros": len(ficheros)}


def _leer(p: Path) -> dict:
    try:
        return json.loads(p.read_text())
    except Exception:
        return {}


def pendiente(conf: dict) -> dict:
    """Lo que enseña el buzón en GET /v1/codigo/pendiente (sin los ficheros: cada app los baja de GitHub)."""
    trabajo = Path(conf["codigo"])
    pend = trabajo / "pendiente"
    out = {"publicado": _leer(trabajo / "publicado.json"), "llaves": list(F.LLAVES_PUBLICAS), "umbral": F.UMBRAL,
           "exigir_historica": bool(conf.get("exigir_historica", True)), "historica": F.LLAVE_HISTORICA}
    prop = _leer(pend / "propuesta.json")
    if prop:
        out["pendiente"] = dict(prop, sumas=(pend / "SHA256SUMS").read_text(),
                                firma=_leer(pend / "SHA256SUMS.firma"),
                                datos={n: (pend / "ficheros" / n).read_text() for n in prop.get("datos_servidor", [])})
    return out


def listo(conf: dict, sumas: bytes, firma: dict) -> bool:
    """¿Bastan las firmas? Peso UMBRAL (ver F.peso) y, mientras haga falta, la histórica en el campo de siempre."""
    try:
        F.comprobar(sumas, json.dumps(firma).encode())
        if conf.get("exigir_historica", True):
            F.comprobar(sumas, json.dumps({k: firma[k] for k in ("formato", "serie", "sumas_sha256", "firma")}).encode(),
                        [F.LLAVE_HISTORICA], 1)
        return True
    except (F.FirmaInvalida, KeyError):
        return False


def recibir_firma(conf: dict, d: dict) -> tuple[int, dict]:
    """POST /v1/codigo/firma {"llave","firma","serie","sumas_sha256"}: guarda una firma válida de una llave de
    código y publica si ya hay bastantes."""
    pend = Path(conf["codigo"]) / "pendiente"
    prop = _leer(pend / "propuesta.json")
    if not prop:
        return 404, {"error": "no hay ninguna versión pendiente"}
    llave = str(d.get("llave", "")).lower()
    if d.get("serie") != prop["serie"] or d.get("sumas_sha256") != prop["sumas_sha256"]:
        return 409, {"error": "la firma es de otra versión", "pendiente": prop["commit"]}
    if llave not in F.LLAVES_PUBLICAS:
        return 403, {"error": "esa llave no es una de las llaves de código"}
    try:
        firma = base64.b64decode(str(d.get("firma", "")), validate=True)
    except Exception:
        return 400, {"error": "firma ilegible"}
    if not F._verificar_firma(llave, firma, F.mensaje(prop["serie"], prop["sumas_sha256"])):
        return 400, {"error": "firma no válida"}
    f = _leer(pend / "SHA256SUMS.firma")
    b64 = base64.b64encode(firma).decode()
    f["firmas"] = [x for x in f.get("firmas", []) if x.get("llave") != llave] + [{"llave": llave, "firma": b64}]
    if llave == F.LLAVE_HISTORICA:
        f["firma"] = b64     # el campo que leen las apps con el verificador viejo
    _escribir(pend / "SHA256SUMS.firma", (json.dumps(f, indent=1) + "\n").encode())
    st = F.estado_firmas((pend / "SHA256SUMS").read_bytes(), json.dumps(f).encode())
    out = {"estado": "guardada", "firmadas": len(st["firmadas"]), "faltan": st["faltan"]}
    if publicar_si_listo(conf):
        out["estado"] = "publicada"
    elif st["faltan"] == 0:
        out["falta_historica"] = True
    return 200, out


def publicar_si_listo(conf: dict) -> bool:
    trabajo, archivos = Path(conf["codigo"]), Path(conf["archivos"])
    pend = trabajo / "pendiente"
    prop = _leer(pend / "propuesta.json")
    if not prop:
        return False
    sumas = (pend / "SHA256SUMS").read_bytes()
    firma = _leer(pend / "SHA256SUMS.firma")
    if not listo(conf, sumas, firma):
        return False
    lista = F.leer_sumas(sumas)
    for n, h in lista.items():          # nada se mueve si algún fichero apartado no cuadra
        if hashlib.sha256((pend / "ficheros" / n).read_bytes()).hexdigest() != h:
            return False
    copia = trabajo / "anteriores" / str(_leer(trabajo / "publicado.json").get("serie", "inicial"))
    for n in [*lista, "SHA256SUMS", "SHA256SUMS.firma"]:
        if (archivos / n).exists() and not (copia / n).exists():
            _escribir(copia / n, (archivos / n).read_bytes())
    for n in lista:
        _escribir(archivos / n, (pend / "ficheros" / n).read_bytes())
    _escribir(archivos / "SHA256SUMS", sumas)
    _escribir(archivos / "SHA256SUMS.firma", (json.dumps(firma, indent=1) + "\n").encode())
    _escribir(trabajo / "publicado.json", json.dumps(
        {"commit": prop["commit"], "serie": prop["serie"], "sumas_sha256": prop["sumas_sha256"],
         "firmas": [x["llave"] for x in firma.get("firmas", [])],
         "hora": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")}).encode())
    shutil.rmtree(pend, ignore_errors=True)
    return True


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("orden", choices=("preparar", "estado"))
    ap.add_argument("--conf", type=Path, default=Path("/etc/nint-buzon.json"))
    ap.add_argument("--commit")
    a = ap.parse_args()
    conf = json.loads(a.conf.read_text())
    if "codigo" not in conf:
        raise SystemExit("falta \"codigo\" (carpeta de trabajo) en la configuración del buzón")
    os.umask(0o022)
    if a.orden == "preparar":
        print(json.dumps(preparar(conf, a.commit), ensure_ascii=False))
    else:
        out = pendiente(conf)
        if "pendiente" in out:
            out["pendiente"].pop("sumas", None)
        print(json.dumps(out, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
