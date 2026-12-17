"""nint_carga: cuánto trabajo pesado se le puede pedir a cada equipo (servidor; sin red, sin disco salvo leer/escribir).

Lo usan todos los trabajos pesados que reparte el servidor (un modelo partido como Qwen 4, el préstamo del atacante IA, los
que vengan) y los que el nodo decide solo pero declara (entrenar, juez). Reglas (Sebastian, 17 dic 2026: «todo se reparta
entre todos, aunque se pueda en solo pocos»):
- Tope por equipo: nunca más de la mitad de su RAM ni dejarle menos de 4 GB libres, sumando TODOS sus trabajos de NINT
  (prestar a cualquier modelo, atacante, juez, entrenar, sus propias rondas). Un equipo ayuda en todas las tareas a la vez
  mientras la suma quepa (Sebastian, 17 dic: «que ayude para todas las tareas pero solo hasta un porcentaje»).
- Reparto entre todos: un grupo coge equipos hasta que cada uno trabaje como mucho al 75 % de su tope, no hasta llenar a
  los grandes (60 %). Primero los que menos han trabajado (turnos).
- Cadenas cortas: como mucho MAX_PRESTADORES por grupo (cada uno más alarga cada respuesta); lo que sobre forma otro grupo.
Formato de los trabajos: {"trabajo": {clave: {"gb": float, "hasta": unix}}}. Un nodo declara los suyos en su registro
firmado: "trabajos": [{"tipo": "entrena", "gb": 3.7, "hasta": unix}] (nint_reparto.declarados los lee)."""
import json, math, os, time
from pathlib import Path

FRACCION_RAM = 0.5        # tope: como mucho esta parte de la RAM del equipo…
LIBRE_MIN_GB = 4          # …y siempre al menos esto libre para su dueño
CARGA_OBJETIVO = 0.6      # un grupo suma equipos hasta que ninguno pase de esta parte de su tope
MIN_UTIL_GB = 2           # un equipo que daría menos solo alarga la cadena: entra solo si sin él no se llega
MAX_PRESTADORES = 4       # equipos que prestan en un mismo grupo (sin contar quien dirige)
VIDA_TURNO_H = 24         # el trabajo hecho «pesa» en los turnos unas 24 h (decae exponencialmente)
REGISTRO = Path("/var/lib/nint-presta/carga.json")


def tope_gb(ram_gb: float, fijo: float | None = None) -> float:
    """Lo más que se le puede pedir a un equipo entre todos sus trabajos."""
    t = max(0.0, min(float(ram_gb) * FRACCION_RAM, float(ram_gb) - LIBRE_MIN_GB))
    return round(min(t, float(fijo)) if fijo is not None else t, 2)


def comprometido(k: str, trabajos: dict, sin: str | None = None, declarados=(), ahora: float | None = None) -> float:
    """GB que ya tiene comprometidos k en otros trabajos (los del servidor y los que el nodo declara), sin contar `sin`."""
    ahora = ahora or time.time()
    gb = sum(float(x.get("gb", 0)) for t, por in (trabajos or {}).items() if t != sin
             for c, x in por.items() if c == k and float(x.get("hasta", 1e18)) > ahora)
    for x in declarados or ():
        try:
            if x.get("tipo") != sin and float(x.get("hasta", 0)) > ahora:
                gb += max(0.0, float(x.get("gb", 0)))
        except (AttributeError, TypeError, ValueError):
            pass
    return round(gb, 2)


def libre_gb(k: str, d: dict, trabajos: dict, sin: str, fijo: float | None = None, ahora: float | None = None) -> float:
    """Lo que aún se le puede pedir a k para el trabajo `sin`. d: lo que declara el nodo (ram_gb, trabajos)."""
    return round(max(0.0, tope_gb(d.get("ram_gb", 0), fijo) - comprometido(k, trabajos, sin, d.get("trabajos"), ahora)), 2)


def turnos_al_dia(turnos: dict | None, uso: dict, ahora: float) -> dict:
    """turnos = {"t": unix, "gbh": {clave: GB·h}}: suma el trabajo de `uso` ({clave: GB}) desde la última vez, con el
    pasado decayendo a la mitad cada VIDA_TURNO_H·ln2 horas. Devuelve el nuevo."""
    t0 = float((turnos or {}).get("t") or ahora)
    dt = max(0.0, min(ahora - t0, 3600.0)) / 3600       # un hueco largo (servidor parado) no cuenta como trabajo
    dec = math.exp(-max(0.0, ahora - t0) / 3600 / VIDA_TURNO_H)
    g = {k: v * dec for k, v in ((turnos or {}).get("gbh") or {}).items() if v * dec > 0.01}
    for k, gb in uso.items():
        g[k] = g.get(k, 0.0) + float(gb) * dt
    return {"t": ahora, "gbh": {k: round(v, 3) for k, v in g.items()}}


def elegir_grupo(necesita: float, caps: dict, turnos: dict | None = None, fijos=(), local: float = 0.0,
                 objetivo: float = CARGA_OBJETIVO, max_n: int = MAX_PRESTADORES) -> list | None:
    """Equipos que prestan (de caps = {clave: GB que puede dar}) para un trabajo de `necesita` GB, contando `local` (lo de
    quien dirige). Primero fijos, después los que menos han trabajado; se añaden hasta que cada uno quede como mucho al
    `objetivo` de su tope o se llegue a max_n. Si ni así llega al 100 %, se siguen añadiendo (no se deja el trabajo sin hacer
    por la regla de la cadena corta). None si no llega ni con todos."""
    gbh = (turnos or {}).get("gbh") or {}
    orden = [k for k in fijos if k in caps] + sorted((k for k in caps if k not in fijos), key=lambda k: (gbh.get(k, 0.0), -caps[k], k))
    g, suma = [], float(local)
    orden = [k for k in orden if caps[k] >= MIN_UTIL_GB] + [k for k in orden if 0 < caps[k] < MIN_UTIL_GB]
    for k in orden:
        if caps[k] <= 0:
            continue
        if len(g) >= max_n and suma >= necesita:
            break
        if suma >= necesita / objetivo and g:
            break
        if caps[k] < MIN_UTIL_GB and suma >= necesita:
            break
        g.append(k); suma += caps[k]
    return g if suma >= necesita else None


def grupos(necesita: float, caps: dict, turnos=None, locales: dict | None = None, **kw) -> list:
    """Varios grupos en paralelo con los mismos criterios: [(quien_dirige, [prestadores])]. locales = {clave: GB que pondría
    si dirige}; dirige el de más memoria propia que queda. (Para un segundo grupo de un modelo partido.)"""
    resto, out = dict(caps), []
    while True:
        lid = max((k for k in resto if (locales or {}).get(k)), key=lambda k: (locales[k], k), default=None)
        if lid is None:
            return out
        r = {k: v for k, v in resto.items() if k != lid}
        g = elegir_grupo(necesita, r, turnos, local=locales[lid], **kw)
        if not g:
            return out
        out.append((lid, g))
        for k in [lid, *g]:
            resto.pop(k, None)


def reparto(necesita: float, caps: dict, local: float = 0.0) -> dict:
    """Cuánto pone cada uno: lo mismo en proporción a su tope (todos a la misma parte de su tope)."""
    tot = sum(caps.values()) + local
    return {k: round(necesita * v / tot, 2) for k, v in caps.items()} if tot > 0 else {}


def leer(f: Path = REGISTRO) -> dict:
    try:
        return json.loads(f.read_text())
    except (OSError, ValueError):
        return {}


def apuntar(trabajo: str, por: dict, f: Path = REGISTRO, ahora: float | None = None) -> dict:
    """Deja en el registro común lo que el trabajo `trabajo` usa ahora ({clave: {"gb", "hasta"}}), sustituyendo lo suyo de
    antes. Escritura atómica. Devuelve el registro."""
    r = leer(f); t = r.setdefault("trabajos", {})
    if por:
        t[trabajo] = {k: {"gb": round(float(x["gb"]), 2), "hasta": int(x["hasta"])} for k, x in por.items()}
    else:
        t.pop(trabajo, None)
    r["actualizado"] = int(ahora or time.time())
    f.parent.mkdir(parents=True, exist_ok=True)
    tmp = f.with_suffix(".tmp"); tmp.write_text(json.dumps(r, indent=1)); os.replace(tmp, f)
    return r
