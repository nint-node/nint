"""Novedades de cada versión y «Revisar los cambios antes de actualizar».

Por defecto el nodo se pone al día solo, como siempre. Quien marca «Revisar los cambios antes de actualizar»
(fichero «revisar-actualizaciones» en su carpeta de datos) ya no recibe código nuevo sin su permiso:
  1. El ciclo baja la versión nueva y la comprueba (firma de NINT y huellas), pero la deja aparte en
     «codigo.pendiente/» sin usarla.
  2. Aviso del sistema (una vez por versión) y, en Ajustes de la ventana (nunca en la pantalla principal), qué cambia en palabras sencillas, el enlace
     a GitHub y el botón «Aceptar».
  3. Mientras no acepta, el nodo sigue trabajando y cobrando con su versión: la red admite la anterior
     durante PLAZO_DIAS (14) desde que se publicó la nueva (PLAZO_SEGURIDAD, 3, si cierra un agujero de
     seguridad, y el aviso lo dice). Pasado el plazo el nodo se pone en pausa: no trabaja ni cobra, pero no
     pierde nada ni recibe multas. Al aceptar vuelve a trabajar en el siguiente ciclo. Nunca se instala nada
     a la fuerza.

NOVEDADES.json se publica en el buzón junto al código y va dentro de SHA256SUMS, así que lo cubre la firma
de código de NINT (SHA256SUMS.firma): un servidor tomado no puede enseñar un resumen falso.
    {"formato": "nint-novedades-1", "entradas": [
        {"fecha": "2026-12-14T13:00:00Z", "es": "Qué cambia, en sencillo.", "en": "What changes, in plain words.",
         "enlace": "https://github.com/nint-node/nint/pull/45", "seguridad": false,
         "mac": "0.8", "windows": "0.1.16"}]}        # mac/windows: solo si la entrada trae app nueva
Una entrada está pendiente si es posterior a la firma del código que el nodo tiene instalado.

Regla para quien publica: toda versión lleva su entrada (resumen sencillo + enlace a GitHub). Sin ella no se
firma: «nint_novedades.py comprobar SHA256SUMS [SHA256SUMS.firma anterior]» falla y firmar-sumas.sh para.

Uso:
  nodo:      nint_novedades.py estado  --datos D --codigo C [--idioma es]   JSON para la ventana
             nint_novedades.py decidir --datos D --codigo C                 0 instalar · 1 esperar · 2 plazo vencido
             nint_novedades.py aviso   --datos D --codigo C [--idioma es]   texto del aviso (una vez por versión)
             nint_novedades.py aceptar --datos D                            acepta lo pendiente (código y app)
             nint_novedades.py revisar --datos D si|no
  publicar:  nint_novedades.py nueva NOVEDADES.json --es "…" --en "…" --enlace URL [--seguridad] [--mac V] [--windows V]
             nint_novedades.py comprobar SHA256SUMS [SHA256SUMS.firma de la versión anterior]
"""
import argparse
import datetime as dt
import hashlib
import json
import re
import sys
from pathlib import Path

FORMATO = "nint-novedades-1"
NOMBRE = "NOVEDADES.json"
PLAZO_DIAS = 14
PLAZO_SEGURIDAD = 3
ENLACE_OK = re.compile(r"^https://github\.com/nint-node/nint/[A-Za-z0-9_./#?=&-]*$")
ENLACE_GENERICO = "https://github.com/nint-node/nint/commits/main"
MAX_ENTRADAS = 40
MAX_TEXTO = 600
GENERICO = {"es": "Mejoras del programa del nodo. El detalle está en GitHub.",
            "en": "Improvements to the node software. The details are on GitHub."}

# Ficheros de estado en la carpeta de datos del nodo (Mac: …/Application Support/NINT; Linux: nint-nodo/datos).
REVISAR = "revisar-actualizaciones"        # existe = la persona quiere revisar antes de actualizar
PENDIENTE = "codigo.pendiente"             # versión nueva comprobada y apartada, sin usar
ACEPTADA = "actualizacion-aceptada"        # serie de la firma que aceptó
AVISADA = "actualizacion-avisada"          # serie de la que ya se avisó (una notificación por versión)
APP_PENDIENTE = "app-pendiente"            # versión de la app Mac nueva esperando permiso (la deja actualizar.sh)
APP_ACEPTADA = "app-aceptada"              # versión de la app Mac aceptada
PAUSA = "pausa-actualizacion"              # existe = plazo vencido sin aceptar: el nodo no trabaja


def _fecha(s) -> dt.datetime | None:
    try:
        d = dt.datetime.strptime(str(s), "%Y-%m-%dT%H:%M:%SZ")
        return d.replace(tzinfo=dt.timezone.utc)
    except (TypeError, ValueError):
        return None


def _iso(d: dt.datetime) -> str:
    return d.astimezone(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _version(v) -> str | None:
    return v if isinstance(v, str) and re.fullmatch(r"\d+(\.\d+){0,3}", v) else None


def _num(v: str) -> list:
    return [int(x) for x in re.findall(r"\d+", v or "0")]


def leer(datos: bytes | str | None) -> list:
    """Entradas válidas de NOVEDADES.json, de la más vieja a la más nueva. Lo que no cuadra se ignora."""
    try:
        d = json.loads(datos) if datos else {}
    except ValueError:
        return []
    if not isinstance(d, dict) or d.get("formato") != FORMATO or not isinstance(d.get("entradas"), list):
        return []
    out = []
    for e in d["entradas"][-MAX_ENTRADAS:]:
        if not isinstance(e, dict):
            continue
        f = _fecha(e.get("fecha"))
        es, en = e.get("es"), e.get("en")
        if not f or not isinstance(es, str) or not isinstance(en, str) or not es.strip() or not en.strip():
            continue
        enlace = e.get("enlace") if isinstance(e.get("enlace"), str) and ENLACE_OK.match(e["enlace"]) else ENLACE_GENERICO
        x = {"fecha": _iso(f), "es": es.strip()[:MAX_TEXTO], "en": en.strip()[:MAX_TEXTO], "enlace": enlace,
             "seguridad": e.get("seguridad") is True}
        for k in ("mac", "windows"):
            if _version(e.get(k)):
                x[k] = e[k]
        out.append(x)
    return sorted(out, key=lambda x: x["fecha"])


def fecha_firma(firma: bytes | str | None) -> dt.datetime | None:
    """Hora de la firma de código (SHA256SUMS.firma): «fecha», o la serie (hora unix) si falta."""
    try:
        f = json.loads(firma)
    except (TypeError, ValueError):
        return None
    if not isinstance(f, dict):
        return None
    d = _fecha(f.get("fecha"))
    if d is None and isinstance(f.get("serie"), int):
        d = dt.datetime.fromtimestamp(f["serie"], dt.timezone.utc)
    return d


def serie_firma(firma: bytes | str | None) -> int | None:
    try:
        s = json.loads(firma).get("serie")
        return s if isinstance(s, int) else None
    except (TypeError, ValueError, AttributeError):
        return None


def pendientes(entradas: list, instalada: dt.datetime | None, nueva: dt.datetime | None = None) -> list:
    """Entradas posteriores a la firma instalada (y no posteriores a la firma nueva, si se da)."""
    return [e for e in entradas
            if (instalada is None or _fecha(e["fecha"]) > instalada) and (nueva is None or _fecha(e["fecha"]) <= nueva)]


def limite(pend: list, publicada: dt.datetime | None) -> dt.datetime | None:
    """Hasta cuándo vale la versión instalada: el plazo más corto de lo pendiente, contado desde que se publicó.
    Sin entradas (versión publicada sin resumen) cuenta el plazo normal desde la firma nueva."""
    fechas = [_fecha(e["fecha"]) + dt.timedelta(days=PLAZO_SEGURIDAD if e["seguridad"] else PLAZO_DIAS) for e in pend]
    if not fechas and publicada is not None:
        fechas = [publicada + dt.timedelta(days=PLAZO_DIAS)]
    return min(fechas) if fechas else None


def _leer(p: Path) -> bytes | None:
    try:
        return p.read_bytes()
    except OSError:
        return None


def _texto(p: Path) -> str:
    try:
        return p.read_text().strip()
    except OSError:
        return ""


def estado(datos: Path, codigo: Path, idioma: str = "es", ahora: dt.datetime | None = None) -> dict:
    """Lo que necesitan el ciclo y la ventana: si hay algo pendiente, qué cambia, enlace, plazo y si venció."""
    ahora = ahora or dt.datetime.now(dt.timezone.utc)
    idioma = "es" if idioma == "es" else "en"
    datos, codigo = Path(datos), Path(codigo)
    pdir = datos / PENDIENTE
    revisar = (datos / REVISAR).exists()
    d = {"revisar": revisar, "pendiente": False, "app": None, "entradas": [], "texto": "", "enlace": None,
         "limite": None, "vencido": False, "seguridad": False, "serie": None, "aceptada": False}
    firma_nueva = _leer(pdir / "SHA256SUMS.firma") if (pdir / "SHA256SUMS").exists() else None
    serie = serie_firma(firma_nueva)
    if serie is not None:
        instalada, publicada = fecha_firma(_leer(codigo / "SHA256SUMS.firma")), fecha_firma(firma_nueva)
        pend = pendientes(leer(_leer(pdir / NOMBRE)), instalada, publicada)
        lim = limite(pend, publicada)
        d.update(pendiente=True, serie=serie, entradas=pend, limite=_iso(lim) if lim else None,
                 aceptada=_texto(datos / ACEPTADA) == str(serie), seguridad=any(e["seguridad"] for e in pend))
        d["vencido"] = bool(revisar and lim and ahora >= lim and not d["aceptada"])
    app = _version(_texto(datos / APP_PENDIENTE))
    if app and _texto(datos / APP_ACEPTADA) != app:
        d["app"] = app
        todas = leer(_leer(pdir / NOMBRE)) or leer(_leer(codigo / NOMBRE))
        extra = [e for e in todas if e.get("mac") == app and e not in d["entradas"]]
        d["entradas"] = sorted(d["entradas"] + extra, key=lambda x: x["fecha"])
    if d["pendiente"] or d["app"]:
        ents = d["entradas"]
        d["texto"] = "\n".join("• " + e[idioma] for e in ents[-3:]) if ents else GENERICO[idioma]
        d["enlace"] = ents[-1]["enlace"] if ents else ENLACE_GENERICO
    return d


def decidir(datos: Path, codigo: Path, ahora: dt.datetime | None = None) -> int:
    """Para el ciclo: 0 = instalar lo pendiente (modo automático o ya aceptado), 1 = esperar, 2 = plazo vencido."""
    e = estado(datos, codigo, ahora=ahora)
    if not e["pendiente"]:
        return 1 if e["revisar"] else 0
    if not e["revisar"] or e["aceptada"]:
        return 0
    return 2 if e["vencido"] else 1


def aviso(datos: Path, codigo: Path, idioma: str = "es", ahora: dt.datetime | None = None) -> str:
    """Texto de la notificación, solo la primera vez para cada versión pendiente (y otra vez si vence)."""
    e = estado(datos, codigo, idioma, ahora)
    if not e["revisar"] or not (e["pendiente"] and not e["aceptada"] or e["app"]):
        return ""
    clave = f"{e['serie']}|{e['app']}|{'vencido' if e['vencido'] else ''}"
    if _texto(Path(datos) / AVISADA) == clave:
        return ""
    (Path(datos) / AVISADA).write_text(clave)
    es = idioma == "es"
    if e["vencido"]:
        return ("Tu nodo de NINT está en pausa hasta que aceptes la actualización. Mira qué cambia en NINT → Ajustes."
                if es else "Your NINT node is paused until you accept the update. See what changes in NINT → Settings.")
    t = ("Hay una actualización de NINT. Mira qué cambia en NINT → Ajustes." if es
         else "There is a NINT update. See what changes in NINT → Settings.")
    if e["seguridad"]:
        t += (" Cierra un agujero de seguridad: tu versión vale 3 días." if es
              else " It closes a security hole: your version is valid for 3 days.")
    return t


def aceptar(datos: Path) -> dict:
    """Acepta lo pendiente: la versión de código apartada y, si la hay, la app Mac nueva."""
    datos = Path(datos)
    serie = serie_firma(_leer(datos / PENDIENTE / "SHA256SUMS.firma"))
    hecho = {}
    if serie is not None:
        (datos / ACEPTADA).write_text(str(serie)); hecho["codigo"] = serie
    app = _version(_texto(datos / APP_PENDIENTE))
    if app:
        (datos / APP_ACEPTADA).write_text(app); hecho["app"] = app
    return hecho


def poner_revisar(datos: Path, si: bool):
    p = Path(datos) / REVISAR
    if si:
        p.parent.mkdir(parents=True, exist_ok=True); p.touch()
    else:
        p.unlink(missing_ok=True)
        (Path(datos) / PAUSA).unlink(missing_ok=True)


def app_permitida(datos: Path, version: str) -> bool:
    """actualizar.sh (Mac): ¿se puede instalar esta versión de la app? Sí en modo automático o si se aceptó."""
    datos = Path(datos)
    if not (datos / REVISAR).exists() or _texto(datos / APP_ACEPTADA) == version:
        return True
    (datos / APP_PENDIENTE).write_text(version)
    return False


def windows_pendiente(novedades: bytes | None, instalada: str, ahora: dt.datetime | None = None,
                      espera_h: int = 24) -> dict | None:
    """App de la Store: la entrada más nueva con una versión de Windows mayor que la instalada, publicada hace más
    de `espera_h` horas (si la Store actualiza sola, para entonces ya lo hizo y no se molesta a nadie)."""
    ahora = ahora or dt.datetime.now(dt.timezone.utc)
    nuevas = [e for e in leer(novedades) if e.get("windows") and _num(e["windows"]) > _num(instalada)
              and ahora - _fecha(e["fecha"]) >= dt.timedelta(hours=espera_h)]
    if not nuevas:
        return None
    e = nuevas[-1]
    return dict(e, limite=_iso(_fecha(nuevas[0]["fecha"]) + dt.timedelta(
        days=PLAZO_SEGURIDAD if any(x["seguridad"] for x in nuevas) else PLAZO_DIAS)))


# ---------------------------------------------------------------- lado de quien publica

def nueva(ruta: Path, es: str, en: str, enlace: str, seguridad=False, mac=None, windows=None,
          ahora: dt.datetime | None = None) -> dict:
    if not ENLACE_OK.match(enlace or ""):
        raise SystemExit("el enlace debe ser de https://github.com/nint-node/nint/ (pull request o commit)")
    if not es.strip() or not en.strip():
        raise SystemExit("falta el resumen en español o en inglés")
    ruta = Path(ruta)
    d = json.loads(ruta.read_text()) if ruta.exists() else {"formato": FORMATO, "entradas": []}
    e = {"fecha": _iso(ahora or dt.datetime.now(dt.timezone.utc)), "es": es.strip(), "en": en.strip(),
         "enlace": enlace, "seguridad": bool(seguridad)}
    for k, v in (("mac", mac), ("windows", windows)):
        if v:
            if not _version(v):
                raise SystemExit(f"versión de {k} ilegible: {v}")
            e[k] = v
    d["entradas"] = (d.get("entradas") or [])[-(MAX_ENTRADAS - 1):] + [e]
    tmp = ruta.with_suffix(".nuevo"); tmp.write_text(json.dumps(d, ensure_ascii=False, indent=1) + "\n"); tmp.replace(ruta)
    return e


def comprobar(sumas: Path, firma_anterior: Path | None = None) -> str:
    """Antes de firmar: NOVEDADES.json está en SHA256SUMS, su huella cuadra y trae una entrada nueva
    (posterior a la firma anterior, si se da). Devuelve "" si todo vale o el motivo si no."""
    sumas = Path(sumas)
    lista = {}
    for linea in sumas.read_text().splitlines():
        p = linea.split()
        if len(p) >= 2 and len(p[0]) == 64:
            lista[p[1].lstrip("*")] = p[0].lower()
    if NOMBRE not in lista:
        return f"{NOMBRE} no está en SHA256SUMS: toda versión lleva su resumen sencillo y su enlace a GitHub"
    nov = sumas.parent / NOMBRE
    if not nov.exists() or hashlib.sha256(nov.read_bytes()).hexdigest() != lista[NOMBRE]:
        return f"la huella de {NOMBRE} no cuadra con SHA256SUMS"
    ents = leer(nov.read_bytes())
    if not ents:
        return f"{NOMBRE} no tiene ninguna entrada válida"
    antes = fecha_firma(_leer(Path(firma_anterior))) if firma_anterior else None
    if antes and _fecha(ents[-1]["fecha"]) <= antes:
        return f"{NOMBRE} no trae ninguna entrada nueva desde la versión anterior: añade una con «nueva»"
    return ""


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="orden", required=True)
    for n in ("estado", "decidir", "aviso"):
        s = sub.add_parser(n); s.add_argument("--datos", type=Path, required=True); s.add_argument("--codigo", type=Path, required=True)
        s.add_argument("--idioma", default="es")
    s = sub.add_parser("aceptar"); s.add_argument("--datos", type=Path, required=True)
    s = sub.add_parser("revisar"); s.add_argument("--datos", type=Path, required=True); s.add_argument("valor", choices=("si", "no"))
    s = sub.add_parser("app-permitida"); s.add_argument("--datos", type=Path, required=True); s.add_argument("version")
    s = sub.add_parser("nueva"); s.add_argument("fichero", type=Path); s.add_argument("--es", required=True); s.add_argument("--en", required=True)
    s.add_argument("--enlace", required=True); s.add_argument("--seguridad", action="store_true")
    s.add_argument("--mac"); s.add_argument("--windows")
    s = sub.add_parser("comprobar"); s.add_argument("sumas", type=Path); s.add_argument("firma_anterior", type=Path, nargs="?")
    a = ap.parse_args()
    if a.orden == "estado":
        print(json.dumps(estado(a.datos, a.codigo, a.idioma), ensure_ascii=False))
    elif a.orden == "decidir":
        sys.exit(decidir(a.datos, a.codigo))
    elif a.orden == "aviso":
        t = aviso(a.datos, a.codigo, a.idioma)
        if t:
            print(t)
    elif a.orden == "aceptar":
        print(json.dumps(aceptar(a.datos)))
    elif a.orden == "revisar":
        poner_revisar(a.datos, a.valor == "si")
    elif a.orden == "app-permitida":
        sys.exit(0 if app_permitida(a.datos, a.version) else 1)
    elif a.orden == "nueva":
        print(json.dumps(nueva(a.fichero, a.es, a.en, a.enlace, a.seguridad, a.mac, a.windows), ensure_ascii=False))
    else:
        motivo = comprobar(a.sumas, a.firma_anterior)
        if motivo:
            print(motivo, file=sys.stderr); sys.exit(1)
        print("ok")


if __name__ == "__main__":
    main()
