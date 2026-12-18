"""Préstamo de memoria propio del atacante IA (lo usa nint_reparto.auto, en el servidor, como root).

El atacante tiene que ser al menos del tamaño del mayor modelo auditado y va partido entre nodos (reglas de la
red). Es pequeño (el 4B: ~3 GB), así que no espera a que haya memoria para el modelo grande (Qwen 4): mientras
el modelo partido no está publicado, el reparto publica papeles SOLO de prestamista (sin coordinador) para unos
pocos nodos que sumen la memoria del atacante. Quien dirige es el propio servidor (llama-server del atacante con
--rpc a 127.0.0.1:PUERTO, los túneles -R de los prestamistas). Deja los puertos en un fichero que puede leer el
usuario del atacante (nintnodo), en una carpeta de root (no en la del atacante: un enlace allí le haría escribir
a root en otro sitio): /var/lib/nint-presta/atacante.json = {"hasta", "trozos": [{"puerto", "memoria_gb"}]}, 644;
rsi.json del atacante apunta a él con "prestamo_json".

/etc/nint-presta.json, clave "atacante":
  {"gb": 3.3, "salida": "/var/lib/nint-presta/atacante.json", "min_ram_gb": 4, "horas": 3,
   "excluir": ["<clave hex>", ...]}
Cuando el modelo partido se publica, tiene prioridad: el fichero del atacante se vacía (hasta 0)."""
import json, os, time
from pathlib import Path

MIN_TUNEL_S, HORAS_CAIDO = 600, 1    # un trozo del atacante que no responde a los 10 min queda fuera 1 h
RESERVA_GB = 5                     # como nint_reparto: se le deja al dueño ram − 5 (mínimo 1 GB prestado)


def elegir(conf: dict, nodos: dict, caidos=frozenset(), ahora: float | None = None, viejos: dict | None = None,
           puertos_ocupados=frozenset(), previos: dict | None = None) -> dict | None:
    """{clave: {"puerto", "memoria_gb", "hasta", "min_ram_gb"}} con los que más prestan hasta sumar "gb", o None
    si no llega. Solo nodos que declaran poder prestar (presta.rpc) y no están excluidos ni caídos."""
    a = conf.get("atacante") or {}
    if not a.get("gb"):
        return None
    ahora = ahora or time.time()
    excluir = set(a.get("excluir") or []) | set(caidos)
    min_ram = float(a.get("min_ram_gb", 4))
    cands = []
    for k, d in nodos.items():
        if any(k.startswith(x) or x.startswith(k) for x in excluir) or not (d.get("presta") or {}).get("rpc"):
            continue
        if float(d.get("ram_gb", 0)) < min_ram:
            continue
        cands.append((max(1, int(d["ram_gb"]) - RESERVA_GB), k))
    cands.sort(key=lambda x: (-x[0], x[1]))
    viejos = viejos or {}
    usados = {int(p["puerto"]) for p in viejos.values()} | {int(x) for x in puertos_ocupados}
    # Un puerto fijo por nodo, haga lo que haga: un nint_presta que ya presta no nota un cambio de puerto (sigue con su
    # túnel viejo hasta reiniciar, y sshd se lo niega). Si el nodo tuvo antes un puerto (del modelo partido o del
    # atacante) y está libre, se le da ese; si no, uno nuevo de 50800-50899.
    previos = {k: int(x) for k, x in (previos or {}).items() if 50100 <= int(x) <= 50999}
    elegidos, total = {}, 0.0
    for gb, k in cands:
        if total >= float(a["gb"]):
            break
        if k in viejos and int(viejos[k]["puerto"]) not in puertos_ocupados:
            puerto = int(viejos[k]["puerto"])
        elif k in previos and previos[k] not in usados and previos[k] not in puertos_ocupados:
            puerto = previos[k]
        else:
            puerto = next(x for x in range(50800, 50900) if x not in usados)   # 50800-50899: del atacante (hilo Qwen 4)
        usados.add(puerto)
        elegidos[k] = {"puerto": puerto, "memoria_gb": gb, "hasta": int(ahora + float(a.get("horas", 3)) * 3600),
                       "min_ram_gb": min_ram}
        total += gb
    return elegidos if total >= float(a["gb"]) else None


def escribir(conf: dict, prest: dict | None, dueno: str = "nintnodo"):
    """BASE/atacante/presta.json para el atacante (644; vacío = hasta 0)."""
    a = conf.get("atacante") or {}
    if not a.get("salida"):
        return
    f = Path(a["salida"])
    datos = {"hasta": max((p["hasta"] for p in (prest or {}).values()), default=0),
             "trozos": [{"puerto": p["puerto"], "memoria_gb": p["memoria_gb"]}
                        for _, p in sorted((prest or {}).items(), key=lambda x: x[1]["puerto"])]}
    try:
        if json.loads(f.read_text()) == datos:
            return                                   # sin cambios: no se reescribe (auto corre cada 2 min)
    except (OSError, ValueError):
        pass
    f.parent.mkdir(parents=True, exist_ok=True)
    tmp = f.with_suffix(".tmp")
    tmp.write_text(json.dumps(datos, indent=1))
    tmp.chmod(0o644)
    tmp.replace(f)


def paso(conf: dict, nodos: dict, grande: dict | None, caidos, publicar_fn, estado: dict,
         ahora: float | None = None, vivo_fn=None) -> dict:
    """Llamar desde nint_reparto.auto (no en simulacro, dentro de try) al final de la pasada. grande = lo que
    está en vigor para el modelo partido tras esta pasada: {"prestamistas", "coordinador"} (lo recién publicado,
    o lo publicado antes si la acción fue «nada» con Qwen 4 trabajando), o {} si no hay nada publicado.
    - Los papeles del atacante se AÑADEN a los del modelo partido (nunca los sustituyen), solo con nodos y
      puertos que no están en él, marcados "atacante": true (nint_reparto.trozos() los salta).
    - Solo publica si cambia el grupo del atacante o le queda menos de 1 h de papel.
    - Relevo: un trozo del atacante que no responde tras MIN_TUNEL_S queda fuera HORAS_CAIDO y entra el siguiente.
    - Sin la clave "atacante" en la conf, retira los papeles que quedaran publicados (para «volver»)."""
    ahora = ahora or time.time()
    grande = grande or {}
    gp = dict(grande.get("prestamistas") or {})
    gc = grande.get("coordinador") or {}
    antes = estado.get("atacante") or {}
    base = {k: v for k, v in conf.items() if k not in ("prestamistas", "coordinador", "atacante")}

    def publicar(nuevo):
        orden = base | {"activo": bool(nuevo or gp), "prestamistas": {**nuevo, **gp}}
        if gc.get("clave"):
            orden["coordinador"] = gc
        publicar_fn(orden)

    if not conf.get("atacante"):
        if antes:
            publicar({})
            estado["atacante"] = {}
            return {"atacante": "retirado"}
        return {}
    cc = {k: t for k, t in (estado.get("atacante_caidos") or {}).items() if t > ahora}
    if vivo_fn:
        for k, p in antes.items():
            if ahora - float(p.get("desde", ahora)) > MIN_TUNEL_S and not vivo_fn(int(p["puerto"])):
                cc[k] = ahora + HORAS_CAIDO * 3600
    estado["atacante_caidos"] = cc
    ocupados = set(gp) | ({gc["clave"]} if gc.get("clave") else set())
    vigentes = {k: p for k, p in antes.items() if k not in cc}
    prest = elegir(conf, nodos, set(caidos) | ocupados | set(cc), ahora, vigentes,
                   {int(p["puerto"]) for p in gp.values() if "puerto" in p})
    nuevo = {k: dict(v, atacante=True, desde=float(antes.get(k, {}).get("desde", ahora)))
             for k, v in (prest or {}).items()}
    vence = min((float(p["hasta"]) for p in antes.values()), default=0)
    if set(nuevo) == set(antes) and (not nuevo or vence - ahora > 3600):
        escribir(conf, antes or None)
        return {"atacante": sorted(k[:16] for k in antes) or "sin préstamo"}      # nada que cambiar
    publicar(nuevo)
    estado["atacante"] = nuevo
    escribir(conf, nuevo or None)
    if not nuevo:
        return {"atacante": "no hay memoria suficiente fuera del modelo partido"}
    return {"atacante": sorted(k[:16] for k in nuevo), "atacante_gb": sum(p["memoria_gb"] for p in nuevo.values())}
