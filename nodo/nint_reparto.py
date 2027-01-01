"""Coordinador del modelo partido (en el servidor de NINT: solo punto de encuentro y reparto de papeles).

/etc/nint-presta.json (lo edita el operador):
  {"activo": true, "min_ram_gb": 8, "cache_max_gb": 30,
   "ssh": {"host": "nint.ch", "puerto": 22, "usuario": "nint-presta", "usuario_coordinador": "nint-coord",
           "clave_host": "ssh-ed25519 AAAA…"},
   "motor": <manifiesto llama.cpp aprobado por la red, p. ej. llamacpp-b12977.json>,
   "modelo": {"nombre", "gguf_url" (Hugging Face u Ollama), "sha256", "tamaño" (bytes)}
             o, si el GGUF viene partido, {"nombre", "partes": [{"gguf_url", "sha256", "tamaño"}, …]},
   "prestamistas": {"<clave del nodo, hex>": {"puerto": 50101, "memoria_gb": 9, "hasta": <unix>, "min_ram_gb": 8?}},
   "coordinador": {"clave": "<hex>", "hasta": <unix>, "memoria_local_gb": 2?, "contexto": 4096?, "max_mbps": 0?}}

  publicar  escribe las llaves que pueden abrir túnel: cada prestamista SOLO su puerto con -R (usuario
            nint-presta) y el coordinador SOLO los puertos de los trozos con -L (usuario nint-coord, otro
            fichero de llaves), y la orden pública https://nint.ch/descargas/presta.json que leen los nodos
  elegir    propone coordinador y prestamistas con lo que declararon los nodos en el buzón (ram_gb,
            disco_gb, últimas 24 h) y lo deja en /etc/nint-presta.propuesta.json SIN publicarlo
  vivos     qué trozos responden ahora por su túnel
  probar    un modelo GGUF entero y partido (capas en los trozos vivos), compara palabra a palabra con
            la regla de verificación de la red y mide la velocidad
"""
import argparse, base64, datetime as dt, hashlib, json, re, socket, struct, subprocess, sys, time, urllib.request
from pathlib import Path

CONF = Path("/etc/nint-presta.json")
LLAVES = Path("/etc/nint-presta/authorized_keys")
LLAVES_COORD = Path("/etc/nint-presta/coordinador_keys")
PUBLICO = Path("/var/www/nint-descargas/presta.json")
PROPUESTA = Path("/etc/nint-presta.propuesta.json")
BUZON_PUBLICO = Path("/var/lib/nint-buzon-def/publico")   # red definitiva (nint-1); el piloto está parado
# El nodo del Mac de Sebastian sube por SSH, no por el buzón: sus registros están aquí, sueltos (<día>.jsonl).
NODOS_SSH = (Path("/var/lib/nint-nodo/ajenos/mac"),)
MIN_DISCO_COORD_GB = 40
RESERVA_GB = 5          # memoria que se le deja al dueño: presta ram − 5
# Prestar desde el disco (20 dic): conf["disco"] = {"max_gb", "margen_gb"} y conf["rpc_disco"] (el programa, ver
# nint_presta.disco_valido). Un Mac o Linux con trozos guarda sus capas en el disco y solo usa ~1,5 GB de memoria.
DISCO_MAX_GB = 12       # capas que se le piden como mucho a un equipo que presta desde el disco
DISCO_MARGEN_GB = 10    # disco que se le deja libre además de sus capas
DISCO_RAM_GB = 1.5      # memoria que de verdad usa mientras presta desde el disco (para nint_carga)


def es_disco(conf: dict, d: dict) -> bool:
    """¿Este equipo presta desde el disco? Encendido en conf, programa publicado, por trozos, no es la app de Windows, y su
    nint_presta dice que sabe ("presta": {"disco": true}): a un equipo con el código de antes se le pedirían en memoria las
    capas que solo caben en su disco."""
    return bool(conf.get("disco") and (conf.get("rpc_disco") or {}).get("binarios") and conf.get("por_trozos")
                and not d.get("win") and (d.get("presta") or {}).get("rpc") and (d.get("presta") or {}).get("disco"))


def usa_disco(conf: dict, d: dict) -> bool:
    """Presta desde el disco solo si así aporta más que con su memoria."""
    return es_disco(conf, d) and disco_gb(conf, d) > max(1, int(d.get("ram_gb", 0)) - RESERVA_GB)


def disco_gb(conf: dict, d: dict) -> int:
    c = conf["disco"] if isinstance(conf.get("disco"), dict) else {}
    # como mucho su RAM − 1: el trozo reserva de golpe un hueco del tamaño de sus capas, y Linux (overcommit heurístico)
    # rechaza una reserva mayor que su memoria
    return int(max(0, min(float(c.get("max_gb", DISCO_MAX_GB)), d.get("ram_gb", 0) - 1,
                          d.get("disco_gb", 0) - float(c.get("margen_gb", DISCO_MARGEN_GB)))))
# Ficheros del modelo que NO ocupan memoria: solo traen la tabla per_layer_token_embd, que llama.cpp b12977 lee
# del disco a trozos (lazy read: tabla > 4 GB y mmap). Comprobado en la cabecera del GGUF: 1 tensor en el fichero.
# Medido el 12-12-2026 en un Windows de 32 GB: con 19,2 GB de capas llegó a 30 GB, y el programa del nodo se apaga al 93 %.
# Quien dirige un modelo con tabla en disco lleva como mucho ram − 14 GB de capas: así se queda cerca del 88 %.
RESERVA_DIRIGE_GB = 14
TABLA_EN_DISCO = {"419b93856e79a6f2338160d98d3b6b75042c57786af92c3010405b7b808dc4b4"}   # Qwen4-35B-A3B UD-Q4_K_M, parte 2


def ssh_de_hex(pub_hex: str) -> str:
    raw = bytes.fromhex(pub_hex)
    assert len(raw) == 32
    t = b"ssh-ed25519"
    blob = struct.pack(">I", len(t)) + t + struct.pack(">I", 32) + raw
    return "ssh-ed25519 " + base64.b64encode(blob).decode()


def _escribir(f: Path, texto: str):
    f.parent.mkdir(parents=True, exist_ok=True)
    tmp = f.with_suffix(".tmp"); tmp.write_text(texto); tmp.chmod(0o644); tmp.replace(f)


def trozos(conf: dict) -> list:
    """Los prestamistas vigentes, como los ve el coordinador: [{"puerto", "memoria_gb"}] por puerto."""
    ahora = time.time()
    con = (conf.get("coordinador") or {}).get("con")   # con quién cuenta quien dirige (ver auto); sin «con», todos
    return [{"puerto": int(p["puerto"]), "memoria_gb": float(p.get("memoria_gb", 1))}
            for k, p in sorted(conf.get("prestamistas", {}).items(), key=lambda x: int(x[1]["puerto"]))
            if float(p.get("hasta", 0)) > ahora and (con is None or k in con) and not p.get("repuesto")]


def en_proporcion(modelo: dict, tz: list, local: float) -> tuple[list, float]:
    """Modelo con tabla en disco: el nodo que dirige exige trozos + memoria propia ≥ modelo entero × 1,1, aunque la tabla
    no vaya a la memoria, y reparte las capas en proporción. Se multiplican todos por lo mismo: las capas quedan según la
    memoria de verdad y, si falta uno de los trozos, la suma no llega y no lo carga a medias con la RAM al límite."""
    if not any(p.get("sha256") in TABLA_EN_DISCO for p in partes_modelo(modelo)):
        return tz, local
    f = (sum(p["tamaño"] for p in partes_modelo(modelo)) / 2 ** 30 * 1.1 + 0.2) / (sum(x["memoria_gb"] for x in tz) + local)
    return [dict(x, memoria_gb=round(x["memoria_gb"] * f, 2)) for x in tz], round(local * f, 2)


def capas_por_trozo(n: int, tz: list, local: float) -> dict:
    """puerto -> [ini, fin): las capas que llama.cpp da a cada trozo con -ngl 999 y -ts en proporción (llama-model.cpp:
    la capa i va al primer dispositivo cuya suma acumulada pasa de i/(n+1); los trozos van antes que quien dirige)."""
    total, ac, out = sum(x["memoria_gb"] for x in tz) + local, 0.0, {}
    for x in tz:
        ini = ac; ac += x["memoria_gb"]
        c = [i for i in range(n) if ini / total <= i / (n + 1) < ac / total]
        if c:
            out[x["puerto"]] = [c[0], c[-1] + 1]
    return out


def con_precarga(conf: dict, orden: dict, tz: list, local: float):
    """conf["precarga"] = {"url", "fichero"}: manifiesto con huellas reales. A cada prestamista se le dice qué capas puede
    bajar él. Si algo no cuadra no se pone: la carga va como siempre."""
    try:
        pre = conf["precarga"]
        datos = Path(pre["fichero"]).read_bytes(); man = json.loads(datos)
        if [p["sha256"] for p in man["partes"]] != [p["sha256"] for p in partes_modelo(conf["modelo"])]:
            return
        ref = {"url": pre["url"], "sha256": hashlib.sha256(datos).hexdigest()}
        cp = capas_por_trozo(man["capas"], tz, local)
        for k in conf.get("prestamistas", {}):
            o = orden["prestamistas"][k]
            capas = conf["prestamistas"][k].get("capas_pre") or cp.get(o["puerto"])   # capas_pre: las del próximo reparto
            if capas:
                o["precarga"] = {"manifiesto": ref, "capas": capas}
    except (OSError, ValueError, KeyError, TypeError):
        pass


MARGEN_DISCO_TROZOS_GB = 10    # disco libre que se le deja a quien dirige por trozos además de su parte


def manifiesto_trozos(conf: dict):
    """(manifiesto, {"url", "sha256"}) de conf["precarga"] si conf["por_trozos"] y es de este modelo; si no, None."""
    if not conf.get("por_trozos"):
        return None
    try:
        pre = conf["precarga"]; datos = Path(pre["fichero"]).read_bytes(); man = json.loads(datos)
        if [p["sha256"] for p in man["partes"]] != [p["sha256"] for p in partes_modelo(conf["modelo"])]:
            return None
        return man, {"url": pre["url"], "sha256": hashlib.sha256(datos).hexdigest()}
    except (OSError, ValueError, KeyError, TypeError):
        return None


def gb_dirigir_trozos(man: dict, local_gb: float) -> float:
    """Disco que pide dirigir por trozos con local_gb de capas propias: cabecera, pesos generales y piezas pequeñas de
    todas las capas, más sus capas (estimadas por memoria) y el margen."""
    fijo = sum(p.get("cabecera_b", 0) for p in man["partes"]) + sum(
        x["b"] for x in man["tensores"] if not re.match(r"blk\.\d+\.", x["n"]) or x["b"] <= UMBRAL_HUELLA_B)
    capas = [x["b"] for x in man["tensores"] if re.match(r"blk\.\d+\.", x["n"]) and x["b"] > UMBRAL_HUELLA_B]
    por_gb = sum(capas) / max(1, sum(p["tamaño"] for p in man["partes"]) - fijo)
    return fijo / 2 ** 30 + local_gb * 1.1 * por_gb + MARGEN_DISCO_TROZOS_GB


UMBRAL_HUELLA_B = 10 * 1024 * 1024   # nint_trozos.UMBRAL_HUELLA: las piezas pequeñas las manda siempre quien dirige


def sabe_trozos(d: dict) -> bool:
    """¿Su app sabe trabajar por trozos? En Windows solo la que ya lo dice (0.1.14 o más); el Mac va por la distribución."""
    return not (d.get("win") and not d.get("app_nueva"))


def con_trozos(conf: dict, orden: dict, tz: list, local: float, coord: dict):
    """Órdenes por trozos: capas a quien dirige y a cada trozo, y manifiesto + capas a cada prestamista (en vez de
    "precarga"). Las capas son las mismas que llama.cpp daría con -ts en proporción (capas_por_trozo); a quien dirige, el resto."""
    mt = manifiesto_trozos(conf)
    if not mt:
        raise ValueError("por_trozos sin manifiesto válido")
    man, ref = mt
    n = int(man["capas"])
    cp = capas_por_trozo(n, tz, local)
    fin, out = 0, []
    for x in tz:
        ca = cp.get(int(x["puerto"])) or [fin, fin]
        out.append(dict(x, capas=list(ca))); fin = max(fin, ca[1])
    propio = [fin, n]
    for k, p in conf.get("prestamistas", {}).items():
        o = orden["prestamistas"][k]
        o.pop("precarga", None)
        ca = p.get("capas_pre") if p.get("repuesto") else next((x["capas"] for x in out if int(x["puerto"]) == int(p["puerto"])), None)
        if ca:
            o["manifiesto"], o["capas"] = ref, list(ca)
    return out, propio, ref


class CambiaGrande(Exception):
    """Publicar solo lo del atacante habría cambiado los papeles del modelo partido."""


ASIGNACION_PENDIENTE = Path("/var/lib/nint-presta/asignacion-pendiente.json")


def asignacion_de_orden(orden: dict, coord: str, clave, red: str) -> dict | None:
    """Quién presta cuánto en este reparto, firmado por la red (nint_prestamo.asignacion). Sale de la misma orden que
    se publica: solo los trozos de quien dirige (ni el atacante ni la reserva). None si no hay nada que asignar
    (quien dirige aún espera las descargas: su único trozo es el de la reserva)."""
    import nint_prestamo as pr
    c = orden["prestamistas"][coord]
    gb = {int(x["puerto"]): int(x["memoria_gb"]) for x in c["trozos"] if int(x["puerto"]) != PUERTO_RESERVA}
    mem = {k: gb[int(p["puerto"])] for k, p in orden["prestamistas"].items()
           if k != coord and "puerto" in p and not p.get("atacante") and int(p["puerto"]) in gb and gb[int(p["puerto"])] > 0}
    if not mem:
        return None
    sh = [p["sha256"] for p in partes_modelo(c["modelo"])]
    pesos = sh[0] if len(sh) == 1 else hashlib.sha256(":".join(sh).encode()).hexdigest()
    hasta = int(min([float(c["hasta"])] + [float(orden["prestamistas"][k]["hasta"]) for k in mem]))
    return pr.asignacion(clave, red, coord, pesos, mem, int(c.get("memoria_local_gb", 0)), orden["publicado"], hasta)


def subir_asignacion(pago: dict, pendiente: Path = ASIGNACION_PENDIENTE, abrir=None) -> bool:
    """Manda al buzón la asignación apuntada. Si falla, queda apuntada y se reintenta en la pasada siguiente (es la
    misma, con la misma firma: mandarla dos veces no cambia nada). Nunca rompe la publicación."""
    try:
        a = json.loads(pendiente.read_text())
    except (OSError, ValueError):
        return True
    try:
        req = urllib.request.Request(pago["buzon"].rstrip("/") + "/v1/registros", data=json.dumps(a).encode(),
                                     headers={"Content-Type": "application/x-ndjson", "User-Agent": "nint-reparto"})
        with (abrir or urllib.request.urlopen)(req, timeout=30) as r:
            res = json.loads(r.read())
        if res.get("guardados") == 1 or res.get("repetidos") == 1:
            pendiente.unlink(missing_ok=True)
            return True
    except Exception as e:        # buzón caído, red, respuesta rara: otra vez en la pasada siguiente
        sys.stderr.write(f"asignación sin subir: {type(e).__name__}\n")
    return False


def _papeles_coordinador(conf: dict, orden: dict, filas_c: list, grupo: int | None = None):
    """Las órdenes de quien dirige (y de su reserva) en `orden`, y su llave en filas_c. grupo=2: el grupo que revisa."""
    marca = {"grupo": grupo} if grupo else {}
    coord = conf.get("coordinador") or {}
    if coord.get("clave"):
        tz = trozos(conf)
        assert tz, "coordinador sin trozos vigentes"
        m = conf["modelo"]
        assert "nombre" in m and all(all(k in p for k in ("gguf_url", "sha256", "tamaño")) for p in partes_modelo(m)), "falta el modelo"
        abiertos = ",".join(f'permitopen="127.0.0.1:{x["puerto"]}"' for x in tz)
        filas_c.append(f'restrict,port-forwarding,{abiertos},command="/bin/false" '
                       f'{ssh_de_hex(coord["clave"])} nint-coord-{coord["clave"][:8]}')
        tz, local = en_proporcion(m, tz, float(coord.get("memoria_local_gb", 0)))
        con_precarga(conf, orden, tz, local)
        tro = con_trozos(conf, orden, tz, local, coord) if coord.get("por_trozos") else None
        if tro:
            tz = tro[0]
        if coord.get("espera"):     # como la reserva: tiene su papel, pero no arranca hasta que los demás tengan su parte
            filas_c[-1] = (f'restrict,port-forwarding,permitopen="127.0.0.1:{PUERTO_RESERVA}",command="/bin/false" '
                           f'{ssh_de_hex(coord["clave"])} nint-coord-{coord["clave"][:8]}')
            tz, local = [{"puerto": PUERTO_RESERVA, "memoria_gb": 1, **({"capas": [0, 0]} if tro else {})}], 0   # (por trozos: ya baja su parte)
        orden["prestamistas"][coord["clave"]] = {
            "papel": "coordinador", "hasta": coord["hasta"], "modelo": m, "trozos": tz,
            **({"memoria_local_gb": local} if "memoria_local_gb" in coord else {}),
            **({"manifiesto": tro[2], "capas": tro[1]} if tro else {}),
            **{k: coord[k] for k in ("contexto", "max_mbps", "carga_max_s") if k in coord}, **marca}
    # Reserva: otro equipo que baja el modelo a la vez. Para el nodo es un coordinador más, pero con un solo trozo
    # en un puerto donde nunca hay nadie y 0 GB propios: baja y comprueba el modelo, y no llega a arrancarlo.
    res = conf.get("reserva") or {}
    if res.get("clave") and coord.get("clave"):
        assert res["clave"] != coord["clave"] and res["clave"] not in conf.get("prestamistas", {}), "la reserva ya tiene papel"
        assert res["clave"] not in orden["prestamistas"], "la reserva ya tiene papel en el otro grupo"
        filas_c.append(f'restrict,port-forwarding,permitopen="127.0.0.1:{PUERTO_RESERVA}",command="/bin/false" '
                       f'{ssh_de_hex(res["clave"])} nint-coord-{res["clave"][:8]}')
        orden["prestamistas"][res["clave"]] = {"papel": "coordinador", "hasta": res["hasta"], "modelo": conf["modelo"],
                                               "trozos": [{"puerto": PUERTO_RESERVA, "memoria_gb": 1}], "memoria_local_gb": 0, **marca}


def _fila_prestamista(pub: str, puerto: int) -> str:
    assert 50100 <= puerto <= 50999, puerto
    return (f'restrict,port-forwarding,permitlisten="127.0.0.1:{puerto}",command="/bin/false" '
            f'{ssh_de_hex(pub)} nint-{pub[:8]}')


def _pagar(conf: dict, orden: dict, coord: str | None, pendiente: Path):
    pago = conf.get("pago_partido")   # {"red", "firmante": llave .pem, "buzon": url[, "pendiente"]}; solo en la red definitiva
    if pago and coord and coord in orden["prestamistas"]:
        try:
            from nint_nodo import cargar_clave
            a = asignacion_de_orden(orden, coord, cargar_clave(Path(pago["firmante"])), pago["red"])
            if a:
                _escribir(pendiente, json.dumps(a))
                subir_asignacion(pago, pendiente, pago.get("_abrir"))
        except Exception as e:       # la orden ya está publicada: un fallo aquí no la deshace
            sys.stderr.write(f"asignación: {type(e).__name__}: {e}\n")


def publicar(conf: dict, llaves: Path = LLAVES, publico: Path = PUBLICO, llaves_coord: Path = LLAVES_COORD):
    """conf["_atacante"]: papeles del atacante IA (prestamistas aparte, que quien dirige el modelo partido no ve).
    conf["_revisa"]: {"coordinador", "prestamistas"[, "reserva"]} del segundo grupo del modelo partido, el que revisa las
    respuestas del primero (24 dic). Sus papeles llevan "grupo": 2; con nadie en común con el primero ni con el atacante.
    conf["_solo_atacante"] / conf["_solo_revisa"]: no escribe nada si los papeles del primer grupo no quedan como están."""
    filas = []
    coord = conf.get("coordinador") or {}
    for pub, p in sorted(conf.get("prestamistas", {}).items()):
        assert pub != coord.get("clave"), "el coordinador no puede ser también prestamista"
        filas.append(_fila_prestamista(pub, int(p["puerto"])))
    grandes = set(conf.get("prestamistas", {})) | {x.get("clave") for x in (coord, conf.get("reserva") or {})}
    rev = conf.get("_revisa") or {}
    rev = rev if (rev.get("coordinador") or {}).get("clave") else {}
    if rev:
        del2 = set(rev.get("prestamistas") or {}) | {x.get("clave") for x in (rev["coordinador"], rev.get("reserva") or {})}
        assert not (del2 - {None}) & (grandes - {None}), "un equipo no puede estar en los dos grupos"
        puertos1 = {int(p["puerto"]) for p in conf.get("prestamistas", {}).values()}
        for pub, p in sorted((rev.get("prestamistas") or {}).items()):
            assert pub != rev["coordinador"]["clave"] and int(p["puerto"]) not in puertos1, "puerto o papel repetido"
            filas.append(_fila_prestamista(pub, int(p["puerto"])))
        grandes |= del2
    atac = {k: p for k, p in sorted((conf.get("_atacante") or {}).items()) if k not in grandes}   # el grande manda
    for pub, p in atac.items():
        filas.append(_fila_prestamista(pub, int(p["puerto"])))   # 508xx, o el puerto fijo que el nodo ya tenía
    orden = {"v": 1, "activo": bool(conf.get("activo", True)), "min_ram_gb": conf.get("min_ram_gb", 8),
             "cache_max_gb": conf.get("cache_max_gb", 30), "ssh": conf["ssh"], "motor": conf["motor"],
             "prestamistas": {k: {x: v[x] for x in ("puerto", "hasta", "min_ram_gb", "disco") if x in v}
                              for k, v in conf.get("prestamistas", {}).items()},
             "publicado": int(time.time())}
    if conf.get("disco") and conf.get("rpc_disco"):
        orden["rpc_disco"] = conf["rpc_disco"]
    # Coordinador: su llave solo puede abrir -L hacia los puertos de los trozos (permitopen por trozo), en
    # otro usuario del servidor (nint-coord), así las llaves de los prestamistas siguen sin poder usar -L.
    filas_c = []
    _papeles_coordinador(conf, orden, filas_c)
    if rev:
        c2 = {**{k: v for k, v in conf.items() if k not in ("prestamistas", "coordinador", "reserva", "_revisa", "_atacante")},
              "prestamistas": rev.get("prestamistas") or {}, "coordinador": rev["coordinador"],
              **({"reserva": rev["reserva"]} if (rev.get("reserva") or {}).get("hasta") else {})}
        orden["prestamistas"].update({k: {**{x: v[x] for x in ("puerto", "hasta", "min_ram_gb", "disco") if x in v}, "grupo": 2}
                                      for k, v in c2["prestamistas"].items()})
        _papeles_coordinador(c2, orden, filas_c, grupo=2)
        orden["activo"] = True
    if atac:
        orden["activo"] = True
        orden["prestamistas"].update({k: {**{x: p[x] for x in ("puerto", "hasta", "min_ram_gb") if x in p}, "atacante": True}
                                      for k, p in atac.items()})
    if conf.get("_solo_atacante") or conf.get("_solo_revisa"):
        _sin_cambiar_grande(json.loads(publico.read_text()), orden)
    _escribir(llaves, "\n".join(filas) + "\n")
    _escribir(llaves_coord, "\n".join(filas_c) + "\n")
    _escribir(publico, json.dumps(orden, indent=1, ensure_ascii=False))
    pago = conf.get("pago_partido") or {}
    pend = Path(pago.get("pendiente", ASIGNACION_PENDIENTE))
    if not conf.get("_solo_revisa"):
        _pagar(conf, orden, coord.get("clave"), pend)
    if rev and not conf.get("_solo_atacante") and conf.get("_solo_revisa"):
        _pagar(conf, orden, rev["coordinador"]["clave"], pend.with_name(pend.stem + "-revisa.json"))
    return orden


def _sin_cambiar_grande(antes: dict, orden: dict):
    """Los papeles del modelo partido tienen que ser los mismos, y ningún plazo más corto: si no, se apagaría. Puede cambiar
    de qué lista baja sus capas quien presta, si las capas son las mismas: eso no reinicia a nadie (nint_presta, adelantar)."""
    g = lambda o: {k: v for k, v in (o.get("prestamistas") or {}).items() if not v.get("atacante") and not v.get("grupo")} \
        if o.get("activo") else {}
    a, b = g(antes), g(orden)
    lista = lambda v: {"capas": v["precarga"].get("capas")} if v.get("papel") != "coordinador" and isinstance(v.get("precarga"), dict) else v.get("precarga")
    sin = lambda x: {k: {**{y: z for y, z in v.items() if y != "hasta"}, **({"precarga": lista(v)} if "precarga" in v else {})} for k, v in x.items()}
    if sin(a) != sin(b) or any(float(b[k].get("hasta", 0)) < float(a[k].get("hasta", 0)) for k in a) \
            or (a and any(antes.get(x) != orden.get(x) for x in ("ssh", "motor", "min_ram_gb", "cache_max_gb"))):
        raise CambiaGrande("los papeles del modelo partido no quedarían iguales")


def con_fichas(out: dict, f: Path, ahora: float, horas: float = 24) -> dict:
    """Añade los nodos que aún no subieron trabajo, con lo que dicen de su equipo (fichas.json del buzón, firmado por
    cada nodo). De cada nodo vale lo último que dijo, sea en la ficha o en un registro: puede haber pasado a otro equipo."""
    try:
        fichas = json.loads(f.read_text())
        for k, x in fichas.items():
            h = dt.datetime.strptime(x["hora"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=dt.timezone.utc).timestamp()
            if h > out.get(k, {}).get("ultima", 0) and ahora - horas * 3600 <= h <= ahora + 900:
                out[k] = {**{y: z for y, z in out.get(k, {}).items() if y in ("reg", "descarga", "win", "app_nueva")},
                          "ultima": h, "ram_gb": round(x["ram_gb"]), "disco_gb": int(x["disco_libre_gb"]), "presta": x["presta"]}
                if "descarga" in x:                    # apps desde el 23 dic: la descarga va en la ficha, no en los registros
                    out[k].update(reg=h, descarga=x["descarga"] if isinstance(x["descarga"], dict) else None)
            # Va a cerrarse para actualizarse (app de Windows): salida planeada, no caída. Vale hasta que mande otra ficha.
            if x.get("actualizar_pendiente") is True and k in out and ahora - SALIDA_HORAS * 3600 <= h <= ahora + 900:
                out[k]["saliendo"] = h
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        pass
    return out


def declarados(buzon: Path = BUZON_PUBLICO, horas: float = 24, ahora: float | None = None, extra=(), sueltas=()) -> dict:
    """clave -> {"ram_gb", "disco_gb", "ultima"} de los registros firmados de las últimas `horas`
    (el buzón solo guarda líneas con firma válida de nodos aprobados). Si falta disco_gb (código viejo),
    no se incluye ese campo. `sueltas`: carpetas con los <día>.jsonl directamente dentro (NODOS_SSH)."""
    ahora = ahora or time.time()
    dias = {time.strftime("%Y-%m-%d", time.gmtime(ahora - k * 86400)) for k in range(int(horas // 24) + 2)}
    out = {}
    for f in sorted([x for b in (buzon, *extra) if b.exists() for x in b.glob("*/*.jsonl")]
                    + [x for b in sueltas if b.exists() for x in b.glob("*.jsonl")]):
        if f.stem not in dias:
            continue
        for l in f.open(encoding="utf-8", errors="replace"):
            try:
                r = json.loads(l)
                k, h = r["clave_publica"], dt.datetime.strptime(r["hora"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=dt.timezone.utc).timestamp()
            except (ValueError, KeyError, TypeError):
                continue
            if not (ahora - horas * 3600 <= h <= ahora + 600):
                continue
            d = out.setdefault(k, {"ultima": 0})
            if isinstance(r.get("ram_gb"), (int, float)) and h >= d.get("_hr", 0):
                d["ram_gb"], d["_hr"] = r["ram_gb"], h            # un nodo puede pasar a otro equipo: vale el último
            if isinstance(r.get("disco_gb"), (int, float)) and h >= d.get("_hd", 0):
                d["disco_gb"], d["_hd"] = r["disco_gb"], h        # el disco libre cambia: vale el último
            if "presta" in r and h >= d.get("_hp", 0):         # qué puede hacer al prestar: vale el último que lo dice
                pr = r.get("presta")
                d["presta"] = {"rpc": pr.get("rpc") is True, "llama": pr.get("llama") is True,
                               **({"disco": True} if pr.get("disco") is True else {})} if isinstance(pr, dict) else {}
                d["_hp"] = h
                d["reg"], d["descarga"] = h, r.get("descarga") if isinstance(r.get("descarga"), dict) else None
                d["win"] = "windows" in str(r.get("clase_hw"))
            if isinstance(r.get("trabajos"), list) and h >= d.get("_ht", 0):
                d["trabajos"], d["_ht"] = [x for x in r["trabajos"][:8] if isinstance(x, dict)], h   # nint_carga: lo suyo
            if r.get("idioma") or r.get("descarga"):
                d["app_nueva"] = True                            # en Windows, la app que ya sabe bajar su parte (0.1.14 o más)
            d["ultima"] = max(d["ultima"], h)
    for d in out.values():
        d.pop("_hd", None); d.pop("_hp", None); d.pop("_hr", None); d.pop("_ht", None)
    return con_fichas(out, buzon.parent / "fichas.json", ahora, horas)


def partes_modelo(m: dict) -> list:
    """Los ficheros del modelo (como en nint_presta.partes_modelo): uno, o la lista "partes"."""
    return m["partes"] if "partes" in m else [m]


def elegir(conf: dict, nodos: dict, horas_prestamo: float = 24, ahora: float | None = None,
           coord_fijo: str | None = None, fuera: set = frozenset()) -> dict:
    """Propuesta (misma forma que /etc/nint-presta.json): coordinador = más disco libre (≥ 40 GB y ≥ modelo
    + 4 GB, y la RAM mínima de la red: llama-server vive en él), a igualdad más RAM; prestamistas = todos los demás con RAM ≥ min_ram_gb, memoria_gb = ram − 5.
    Se conservan los puertos ya asignados. coord_fijo: se mantiene ese coordinador si sigue pudiendo (no se
    cambia a quien ya baja o tiene el modelo); fuera: claves que no se proponen (p. ej. trozos caídos)."""
    ahora = ahora or time.time()
    m = conf.get("modelo") or {}
    modelo_gb = (sum(p.get("tamaño", 0) for p in partes_modelo(m)) if m else 0) / 2 ** 30
    tabla_gb = (sum(p.get("tamaño", 0) for p in partes_modelo(m) if p.get("sha256") in TABLA_EN_DISCO) if m else 0) / 2 ** 30
    necesita = (modelo_gb - tabla_gb) * (1 if tabla_gb else 1.1)     # (con tabla, el margen va en RESERVA_DIRIGE_GB) lo que de verdad va a la memoria de los equipos
    min_disco = max(MIN_DISCO_COORD_GB, modelo_gb + 4)
    min_ram = float(conf.get("min_ram_gb", 8))
    # Solo quien de verdad puede (los nodos lo declaran en sus registros, "presta"): dirigir pide llama-server
    # y prestar pide el trozo (la app de la tienda sin la 0.1.7 no trae ninguno; Linux viejo no tiene nint_presta).
    puede = lambda d, q: bool((d.get("presta") or {}).get(q))
    cands = sorted(((k, d) for k, d in nodos.items() if d.get("disco_gb", 0) >= min_disco and d.get("ram_gb", 0) >= min_ram
                    and puede(d, "llama")),
                   key=lambda x: (-x[1]["disco_gb"], -x[1].get("ram_gb", 0), x[0]))
    cands = [(k, d) for k, d in cands if k not in fuera]
    mt = manifiesto_trozos(conf)
    if mt:
        enteros = set(conf.get("_completos") or ())
        loc_de = lambda d: max(0, int(d.get("ram_gb", 0)) - (RESERVA_DIRIGE_GB if tabla_gb else RESERVA_GB + 1))
        cands = sorted(((k, d) for k, d in nodos.items() if k not in fuera and d.get("ram_gb", 0) >= min_ram and puede(d, "llama")
                        and ((k in enteros and d.get("disco_gb", 0) >= min_disco)
                             or (k not in enteros and sabe_trozos(d) and d.get("disco_gb", 0) >= gb_dirigir_trozos(mt[0], loc_de(d))))),
                       key=lambda x: (x[0] not in enteros, -x[1].get("ram_gb", 0), -x[1].get("disco_gb", 0), x[0]))

    topes = conf.get("tope_presta_gb") or {}    # {clave: GB}: equipos a los que se les pide menos (van justos de memoria)
    trabajo = conf.get("_trabajo") or "qwen4"   # nombre del trabajo en nint_carga ("qwen4-revisa": el grupo que revisa)
    no_dirigen = set(conf.get("_no_dirigen") or ())   # el grupo que revisa: ni el dueño del otro grupo ni la app de Windows
    cands = [(k, d) for k, d in cands if k not in no_dirigen]

    carga = conf.get("carga")
    if carga:
        import nint_carga as nc
        trab = conf.get("_trabajos") or {}

    def presta_gb(k, d):
        if usa_disco(conf, d):
            return min(disco_gb(conf, d), float(topes.get(k, 1e9)))   # sus capas van al disco, no a la memoria
        gb = min(max(1, int(d["ram_gb"]) - RESERVA_GB), float(topes.get(k, 1e9)))
        return min(gb, nc.libre_gb(k, d, trab, trabajo, topes.get(k))) if carga else gb

    def con_tope(c, loc):
        return min(loc, nc.libre_gb(c, nodos[c], trab, trabajo)) if carga else loc

    def cabe(c):
        """Con c dirigiendo: (¿cabe?, su memoria). El nodo pide trozos + memoria_local_gb ≥ modelo entero × 1.1 y reparte
        las capas en esa proporción; con la tabla en disco, publicar() lo escala (ver en_proporcion)."""
        loc = max(0, int(nodos[c].get("ram_gb", 0)) - RESERVA_GB - 1)   # 1 GB más para llama-server
        otros = sum(presta_gb(k, d) for k, d in nodos.items()
                    if k != c and k not in fuera and d.get("ram_gb", 0) >= min_ram and puede(d, "rpc"))
        if tabla_gb:
            loc = con_tope(c, max(0, int(nodos[c].get("ram_gb", 0)) - RESERVA_DIRIGE_GB))
            return bool(otros) and loc > 0 and loc + otros >= necesita, loc
        loc = con_tope(c, loc)
        dice = loc
        return bool(otros) and loc + otros >= necesita and necesita * dice / (dice + otros) <= loc + 1e-6, loc
    # El de más disco con el que el modelo cabe; si no cabe con ninguno, el de más disco (solo para informar).
    coord = next((k for k, _ in cands if cabe(k)[0]), cands[0][0] if cands else None)
    if coord_fijo and coord_fijo in nodos and coord_fijo not in fuera and coord_fijo not in no_dirigen and puede(nodos[coord_fijo], "llama"):
        coord = coord_fijo
    viejos = conf.get("prestamistas", {})
    usados = {int(p["puerto"]) for k, p in viejos.items() if k in nodos} | {int(x) for x in conf.get("_puertos_atacante") or ()}
    libres = (x for x in range(50101, 51000) if x not in usados)
    puerto_de = conf.get("_puertos_de") or {}
    prest = {}
    for k, d in sorted(nodos.items()):
        if k == coord or k in fuera or d.get("ram_gb", 0) < min_ram or not puede(d, "rpc"):
            continue
        if k in viejos:
            puerto = int(viejos[k]["puerto"])
        elif 50101 <= int(puerto_de.get(k, 0)) <= 50999 and int(puerto_de[k]) not in usados:
            puerto = int(puerto_de[k])      # el que tuvo antes (p. ej. con el atacante): su nint_presta no nota cambios
        else:
            puerto = next(libres)
        usados.add(puerto)
        prest[k] = {"puerto": puerto, "memoria_gb": presta_gb(k, d), "hasta": int(ahora + horas_prestamo * 3600),
                    **({"disco": True} if usa_disco(conf, d) else {})}
    nueva = {k: v for k, v in conf.items() if k not in ("prestamistas", "coordinador", "_propuesta")}
    nueva["prestamistas"] = prest
    total = sum(p["memoria_gb"] for p in prest.values())
    if coord:
        entra, local = cabe(coord)
        nueva["coordinador"] = {**{k: v for k, v in (conf.get("coordinador") or {}).items() if k in ("contexto", "max_mbps", "carga_max_s")},
                                "clave": coord, "hasta": int(ahora + horas_prestamo * 3600), "memoria_local_gb": local}
        total += local
    nueva["_propuesta"] = {
        "creada": int(ahora), "nodos_vistos": len(nodos),
        "coordinador": coord and {"clave": coord[:16], **nodos[coord]},
        "sin_disco_gb": sorted(k[:16] for k, d in nodos.items() if "disco_gb" not in d),
        "no_pueden_prestar": sorted(k[:16] for k, d in nodos.items() if not puede(d, "rpc") and k != coord),
        "memoria_total_gb": total, "modelo_gb": round(modelo_gb, 1),
        "necesita_gb": round(necesita, 1), "suficiente": bool(coord) and entra,
        "nota": ("ningún nodo que pueda dirigir (llama-server) declara ≥ %.0f GB libres de disco" % min_disco) if not coord else
                ("faltan %.0f GB de memoria prestada" % (necesita - total) if total < necesita else
                 "lista para revisar y publicar" if entra else "la memoria suma, pero las capas no caben en quien dirige"),
    }
    return nueva


def puede_dirigir(conf: dict, nodos: dict, k: str) -> bool:
    """k podría dirigir el modelo de conf con estos nodos (mismas reglas que elegir)."""
    q = elegir(dict(conf, prestamistas={}), nodos, coord_fijo=k)
    return bool(q["_propuesta"]["suficiente"]) and q["coordinador"]["clave"] == k and \
        nodos[k].get("disco_gb", 0) >= max(MIN_DISCO_COORD_GB, q["_propuesta"]["modelo_gb"] + 4)


def completos(claves, desde: float) -> set:
    """De `claves`, quién ya tiene el modelo entero: el nodo solo abre su túnel de coordinador (usuario nint-coord)
    después de bajarlo y comprobar su sha256, así que basta con ver su llave en el registro de sshd."""
    import hashlib
    huella = {"SHA256:" + base64.b64encode(hashlib.sha256(base64.b64decode(ssh_de_hex(k).split()[1])).digest()).decode().rstrip("="): k
              for k in claves}
    if not huella:
        return set()
    try:
        out = subprocess.run(["journalctl", "-u", "ssh", "--since", f"@{int(desde)}", "--no-pager", "-o", "cat"],
                             capture_output=True, text=True, timeout=60).stdout
    except (OSError, subprocess.SubprocessError):
        return set()
    return {huella[l.split()[-1]] for l in out.splitlines()
            if l.startswith("Accepted publickey for nint-coord ") and l.split()[-1] in huella}


# Con el modelo entero y sin conectarse a nadie, quien dirige se ha parado. Su equipo mira presta.json cada minuto y
# arranca si ve un cambio: se publica el mismo reparto con otro plazo. Como mucho 3 veces por hora, para no tenerlo
# cargando sin parar si no le cabe.
ESPERA_EMPUJON_S = 100
EMPUJONES_HORA = 3


def en_uso(puerto: int, menos: int = 0, tabla: Path = Path("/proc/net/tcp")) -> bool:
    """¿Hay otra conexión abierta con este puerto (la de quien dirige)? menos: el puerto local de la nuestra."""
    try:
        for l in tabla.read_text().splitlines()[1:]:
            c = l.split()
            if c[3] == "01" and c[2] == f"0100007F:{puerto:04X}" and int(c[1].split(":")[1], 16) != menos:
                return True
    except (OSError, ValueError, IndexError):
        pass
    return False


def vivo(puerto: int) -> bool:
    """El trozo responde al saludo RPC de llama.cpp (HELLO, protocolo 11 de b12977). Solo saber que el
    puerto acepta no basta: el túnel SSH acepta aunque el equipo de la otra punta no conteste.
    El trozo atiende una conexión cada vez: mientras quien dirige carga o usa el modelo no contesta a nadie
    más. Eso es estar ocupado, no caído: quitarlo del reparto cortaría la carga."""
    nuestra = 0
    try:
        with socket.create_connection(("127.0.0.1", puerto), timeout=5) as s:
            nuestra = s.getsockname()[1]
            s.settimeout(15)
            s.sendall(bytes([14]) + struct.pack("<Q", 24) + bytes(24))   # RPC_CMD_HELLO + conn_caps
            buf = b""
            while len(buf) < 8 + 28:
                x = s.recv(64)
                if not x:
                    break
                buf += x
            return len(buf) >= 9 and struct.unpack("<Q", buf[:8])[0] == 28 and buf[8] == 11
    except TimeoutError:
        return bool(nuestra) and en_uso(puerto, nuestra)
    except OSError:
        return False


def vivos(conf: dict) -> list:
    return [(pub, p) for pub, p in sorted(conf.get("prestamistas", {}).items(), key=lambda x: x[1]["puerto"])
            if float(p.get("hasta", 0)) > time.time() and vivo(int(p["puerto"]))]


def probar(a, conf: dict):
    sys.path.insert(0, str(a.codigo))
    import nint_motor as mo
    from nint_nodo import verificar_tokens

    class Motor(mo.LlamaCpp):
        """LlamaCpp con argumentos extra (--rpc, -ngl…) y más tiempo para cargar: las capas viajan por
        internet a los trozos. El modelo se queda cargado entre preguntas."""
        def __init__(self, exe, version, modelos, dir_pesos, extra):
            super().__init__(exe, version, modelos, dir_pesos)
            self.extra = list(extra)

        def _arrancar(self, modelo):
            if self.cargado == modelo and self.proc and self.proc.poll() is None:
                return
            self.parar()
            m = self.modelos[modelo]
            gguf = self.dir_pesos / f"sha256-{m['pesos_sha256']}"
            puerto = mo.puerto_libre()
            self.log = open(f"/tmp/nint-presta-{self.version_motor}.log", "ab")
            self.proc = subprocess.Popen([str(self.exe), "-m", str(gguf), "--host", "127.0.0.1", "--port", str(puerto),
                                          "-c", "4096", "-np", "1", "--no-webui", *self.extra],
                                         stdout=self.log, stderr=self.log)
            self.url, self.cargado = f"http://127.0.0.1:{puerto}", modelo
            fin = time.time() + 1800
            while time.time() < fin:
                try:
                    with urllib.request.urlopen(self.url + "/health", timeout=5) as r:
                        if r.status == 200:
                            return
                except Exception:
                    if self.proc.poll() is not None:
                        break
                    time.sleep(1)
            self.parar()
            raise RuntimeError(f"llama-server no arrancó con {modelo} ({self.version_motor})")

        def descargar_modelo(self, modelo):
            pass

    trozos = vivos(conf)
    if not trozos:
        sys.exit("ningún trozo vivo")
    rpc = ",".join(f"127.0.0.1:{p['puerto']}" for _, p in trozos)
    reparto = ",".join(str(p.get("memoria_gb", 1)) for _, p in trozos)
    m = json.loads(a.modelo.read_text())
    prompts = [c["prompt"] for c in json.loads(a.casos.read_text())][: a.n]
    n = int(m.get("num_predict", 48))
    partido_args = ["-ngl", str(a.ngl), "--rpc", rpc, "-ts", reparto]
    res = {"modelo": m["nombre"], "trozos": [pub[:8] for pub, _ in trozos], "reparto": reparto, "ngl": a.ngl}
    partido = Motor(a.llama, "partido", [m], a.pesos, partido_args)
    t0 = time.time()
    try:
        partido._arrancar(m["nombre"])
        res["carga_s"] = round(time.time() - t0, 1)
        filas = []
        for p in prompts:
            t = time.time(); r = partido.generar(m["nombre"], p, n)
            filas.append({"texto": r["response"], "tokens": [x["token"] for x in r["logprobs"]], "s": round(time.time() - t, 1)})
        res["segundos_partido"] = round(sum(f["s"] for f in filas), 1)
    finally:
        partido.parar()
    if not a.sin_entero:
        entero = Motor(a.llama, "entero", [m], a.pesos, ["-ngl", "0"])
        try:
            ver = []
            t = time.time()
            for p, f in zip(prompts, filas):
                v = verificar_tokens(entero, m["nombre"], m["plantilla"], p, f["tokens"])
                ver.append(not v["sin_encaje"] and v["max_gap"] <= a.umbral)
            res["segundos_verificar_entero"] = round(time.time() - t, 1)
            res["pasan_verificacion"] = f"{sum(ver)}/{len(ver)}"
        finally:
            entero.parar()
    res["respuestas"] = [f["texto"][:120] for f in filas]
    print(json.dumps(res, ensure_ascii=False, indent=1))
    if a.salida:
        a.salida.write_text(json.dumps(res, ensure_ascii=False, indent=1))


AUTO_ESTADO = Path("/var/lib/nint-presta/auto.json")
AUTO_REGISTRO = Path("/var/lib/nint-presta/auto.log")
ALERTA_CONF = Path("/etc/nint-alerta.conf")
HORAS_PAPEL = 6            # «hasta» de los papeles que se publican solos (se renuevan cada hora)
HORAS_COORD_AUSENTE = 6    # el coordinador solo se cambia si lleva estas horas sin dar señales
HORAS_SENAL = 2           # para entrar en un reparto: señal en las últimas 2 horas (apagados no cuentan)
MIN_TUNEL_S = 15 * 60      # un trozo publicado hace más de esto que no responde (dos pasadas seguidas) se da por caído
MIN_TUNEL_BAJANDO_S = 40 * 60  # mientras quien dirige aún baja el modelo no hay prisa: no se rehace nada por esto
PUERTO_RESERVA = 50999     # nadie escucha aquí: es el «trozo» de la reserva, que solo baja el modelo
MIN_REINTENTO_S = 30 * 60  # mientras se baja el modelo, quien no respondió vuelve a entrar tras esto si da señal
MUDO_RAPIDO_S = 210        # si los demás bastan, quien no responde en esto se deja fuera sin esperar MIN_TUNEL_S
SALIDA_HORAS = 6           # una salida avisada (ficha con "actualizar_pendiente") vale como mucho esto sin otra ficha
ESPERA_HUECO_S = 20 * 60   # sale tras la prueba en curso; si no llega ninguna respuesta en esto, sale igual
ROTO_S = 210               # en uso, pero uno de los que usa perdió su túnel hace esto: sin sus capas no contesta nadie
MUDO_MIN_S = 90            # callado en dos pasadas seguidas: un corte de un momento no rehace el reparto
HORAS_CAIDO = 0.5          # media hora fuera; después vuelve a contar solo, en cuanto dé señal (ver vigentes)
HORAS_CAIDO_VIEJO = 6      # lo que se apuntaba antes del 14-12-2026


ESPERA_PRE_S = 30 * 60      # cada uno baja su parte de internet antes de que quien dirige cargue; como mucho, esto
ESPERA_PRE_MUDO_S = 20 * 60 # si no dice nada de su descarga (uno de 8 GB presta y no hace rondas: no manda registros)
ENTERARSE_S = 420           # quien ya presta vuelve a leer su orden cada 5 minutos
ESPERA_PRE_TOTAL_S = 40 * 60    # y entre todos los cambios, esto: pasado, lo que falte lo manda quien dirige


def partes_de(conf: dict, pub: dict) -> dict:
    """clave -> (capas, bytes que puede bajar él, modelo), para los que usa quien dirige. {} si no hay manifiesto que sirva."""
    try:
        man = json.loads(Path(conf["precarga"]["fichero"]).read_bytes())
        if [p["sha256"] for p in man["partes"]] != [p["sha256"] for p in partes_modelo(conf["modelo"])]:
            return {}
        co = pub["coordinador"]; con = co.get("con") or sorted(pub["prestamistas"])
        tz = [{"puerto": int(pub["prestamistas"][k]["puerto"]), "memoria_gb": float(pub["prestamistas"][k].get("memoria_gb", 1))} for k in con]
        tz, local = en_proporcion(conf["modelo"], sorted(tz, key=lambda x: x["puerto"]), float(co.get("memoria_local_gb", 0)))
        cp = capas_por_trozo(man["capas"], tz, local)
        out = {}
        for k in con:
            ca = cp.get(int(pub["prestamistas"][k]["puerto"]))
            if ca:
                out[k] = (ca, sum(t["b"] for t in man["tensores"] if t.get("f") and t["n"].startswith("blk.")
                                  and ca[0] <= int(t["n"].split(".")[1]) < ca[1]), man["pesos_sha256"][:16])
        return out
    except Exception:
        return {}


def _guardar_partes(est: dict, k: str, capas: list, modelo: str) -> bool:
    """Apunta que k ya tiene esas capas en su disco. True si es nuevo."""
    t = (est.setdefault("guardadas", {}).get(modelo) or {})
    ya = set(t.get(k) or []); nuevo = ya | set(range(*capas))
    if nuevo == ya:
        return False
    est["guardadas"] = {modelo: {**t, k: sorted(nuevo)}}
    return True


def por_bajar(est: dict, partes: dict, nodos: dict, ahora: float) -> dict:
    """clave -> por qué se le espera. No se espera a quien ya tiene su parte, a quien no sabe bajarla, a quien ha fallado
    ni a quien agota su plazo: entonces la manda quien dirige, como siempre."""
    out, pre = {}, est.get("pre") or {}
    est["pre"] = {}
    for k, (capas, b, modelo) in partes.items():
        x = pre.get(k) or {}
        t0 = x["desde"] if x.get("capas") == capas else ahora
        est["pre"][k] = {"capas": capas, "desde": t0}
        d, n = (nodos.get(k) or {}).get("descarga") or {}, nodos.get(k) or {}
        suya = d.get("papel") == "presta" and d.get("modelo") == modelo and d.get("total") == b and (d.get("hora") or 0) > t0 - 120
        if suya and d.get("estado") == "lista":
            _guardar_partes(est, k, capas, modelo)
        if not b or set(range(*capas)) <= set(((est.get("guardadas") or {}).get(modelo) or {}).get(k) or []):
            continue
        if n.get("win") and not n.get("app_nueva"):
            continue                                # app vieja de Windows: no sabe
        if suya and d.get("estado") != "bajando" and n.get("reg", 0) > t0:
            continue                                # falló
        if not suya and n.get("reg", 0) > t0 + ENTERARSE_S:
            continue                                # ha hablado después y no está bajando esto: no sabe, o ya lo tiene
        if ahora - t0 < (ESPERA_PRE_S if suya else ESPERA_PRE_MUDO_S):
            out[k] = "bajando" if suya else "sin noticias"
    return out


def contesto(clave: str, desde: float, carpeta: Path | None = None) -> bool:
    """¿Ha llegado una respuesta del modelo partido de quien dirige después de esa hora?"""
    try:
        c = (carpeta or BUZON_PUBLICO.parent / "auditoria-partida") / clave[:16]
        return any(f.stat().st_mtime > desde for f in c.glob("*.jsonl"))
    except OSError:
        return False


def vigentes(caidos: dict, nodos: dict, ahora: float) -> dict:
    """Los que siguen fuera. Cada uno vuelve a contar solo: pasada la media hora, si ha dado señal después de caerse (uno
    apagado no da señal, y contarlo sería publicar un reparto que no puede arrancar). En un día se olvida. Volver a contar no
    toca lo que está en marcha: entra la próxima vez que haya que rehacer el reparto."""
    out = {}
    for k, t in caidos.items():
        if t > ahora + HORAS_CAIDO * 3600 + 60:                     # apuntado con las 6 horas de antes
            t -= (HORAS_CAIDO_VIEJO - HORAS_CAIDO) * 3600
        cayo = t - HORAS_CAIDO * 3600
        if t > ahora or (nodos.get(k, {}).get("ultima", 0) <= cayo and ahora - cayo < 86400):
            out[k] = t
    return out


def ultima_respuesta(clave: str | None, carpeta: Path = Path("/var/lib/nint-buzon-def/auditoria-partida")) -> float:
    """Hora de la última respuesta del modelo partido que subió quien dirige (0 si no hay)."""
    try:
        f = max((carpeta / str(clave)[:16]).glob("*.jsonl"))
        with open(f, "rb") as x:
            x.seek(max(0, f.stat().st_size - 4096)); l = x.read().decode("utf-8", "replace").strip().splitlines()[-1]
        return dt.datetime.strptime(json.loads(l)["hora"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=dt.timezone.utc).timestamp()
    except (ValueError, OSError, KeyError, IndexError, TypeError):
        return 0.0


def avisar(titulo: str, texto: str, conf_alerta: Path = ALERTA_CONF):
    """Aviso al móvil por el mismo canal ntfy que la alerta del servidor (NTFY_URL en /etc/nint-alerta.conf)."""
    try:
        url = next((l.split("=", 1)[1].strip().strip('"') for l in conf_alerta.read_text().splitlines()
                    if l.startswith("NTFY_URL=")), "")
        if url.startswith("https://"):
            import urllib.request
            req = urllib.request.Request(url, data=texto.encode(), headers={"Title": titulo, "Tags": "nint", "Priority": "3"})
            urllib.request.urlopen(req, timeout=20).read()
    except Exception:
        pass


REPUESTOS = 2                  # conf["repuestos"]: cuántos equipos libres bajan de antemano el trozo de otro
SENAL_REPUESTO_S = 30 * 60     # solo equipos que han dado señal hace poco
DISCO_REPUESTO_GB = 10         # disco que se les deja libre además de su trozo


def repuestos(conf: dict, est: dict, pub: dict, nodos: dict, caidos: dict, ahora: float) -> dict:
    """Con el modelo partido en uso: hasta conf["repuestos"] equipos libres que bajan ya, de internet, las capas que
    tomarían si se va uno de los que prestan. Salen publicados como un prestamista más («repuesto»), pero quien dirige no
    cuenta con ellos: no prestan memoria, solo guardan su parte en disco. Cuando uno se va, el reparto nuevo los prefiere
    (tienen el túnel abierto) y no hay que esperar su descarga. clave -> {"puerto", "memoria_gb", "hasta", "repuesto",
    "capas_pre", "cubre"}. Nunca le quita equipos al atacante IA: ni los que tiene ni, si no tiene ninguno, los que querría."""
    n = int(conf.get("repuestos", REPUESTOS))
    co, pr = pub.get("coordinador") or {}, pub.get("prestamistas") or {}
    c = co.get("clave")
    con = [k for k in (co.get("con") or sorted(pr)) if k in pr and not pr[k].get("repuesto")]
    if n <= 0 or not c or not con or not conf.get("precarga") or not pub.get("activo"):
        return {}
    del_at = set(conf.get("_del_atacante") or ())
    antes = {k: v for k, v in pr.items() if v.get("repuesto")}
    ocupados = {c, (pub.get("reserva") or {}).get("clave")} | (set(pr) - set(antes)) | del_at | set(caidos) | set(conf.get("fuera") or [])
    min_ram = float(conf.get("min_ram_gb", 8))
    cands = [k for k, d in nodos.items() if k not in ocupados and not d.get("saliendo") and d.get("ram_gb", 0) >= min_ram
             and (d.get("presta") or {}).get("rpc") and d.get("ultima", 0) >= ahora - SENAL_REPUESTO_S
             and not (d.get("win") and not d.get("app_nueva"))]          # la app vieja de Windows no sabe bajar su parte
    if cands and conf.get("atacante") and not del_at:
        # El atacante IA no tiene a nadie: si quiere alguno de estos, son suyos (va antes que los repuestos).
        try:
            import nint_presta_atacante as pa
            quiere = set(pa.elegir(conf, {k: nodos[k] for k in cands}, set(), ahora, {}, set()) or {})
        except Exception:
            quiere = set(cands)
        cands = [k for k in cands if k not in quiere]
    if not cands:
        return {}
    usados = {int(p["puerto"]) for p in pr.values()} | {int(x) for x in conf.get("_puertos_atacante") or ()}
    libres = iter(x for x in range(50101, 50800) if x not in usados)
    puertos = {k: int(antes[k]["puerto"]) if k in antes else None for k in cands}
    for k in sorted(cands):
        if puertos[k] is None:
            puertos[k] = next(libres)
    mod = None
    try:
        import json as _j
        mod = _j.loads(Path(conf["precarga"]["fichero"]).read_bytes())["pesos_sha256"][:16]
    except Exception:
        return {}
    guardadas = ((est.get("guardadas") or {}).get(mod) or {})
    base_pr = {k: pr[k] for k in con}
    # De quién se espera antes una salida: el de menos memoria primero (los portátiles de 8 GB), y a igualdad el último caído.
    salen = sorted(con, key=lambda k: (float(pr[k].get("memoria_gb", 0)), -(est.get("caidos") or {}).get(k, 0), k))

    def escena(x, S):
        """El reparto que saldría si se va x, con los repuestos S ya dentro (entran todos, como en una carga de verdad)."""
        rp = {k: {"puerto": puertos[k]} for k in S}
        grupo = {y: nodos[y] for y in [c, *con, *S] if y != x and y in nodos}
        cf = dict(conf, prestamistas={**base_pr, **rp})
        propone = lambda sin=(): elegir(cf, grupo, horas_prestamo=HORAS_PAPEL, ahora=ahora, coord_fijo=c, fuera=set(caidos) | {x} | set(sin))
        prop = propone()
        if conf.get("atacante") and prop["_propuesta"]["suficiente"]:
            sobra = _sobrantes(conf, prop, propone, None, {**base_pr, **rp}, lambda p: True)
            if sobra:
                q = propone(sobra)
                if q["_propuesta"]["suficiente"] and q["coordinador"]["clave"] == c:
                    prop = q
        if not prop["_propuesta"]["suficiente"] or (prop.get("coordinador") or {}).get("clave") != c:
            return {}
        prop["coordinador"]["con"] = sorted(prop["prestamistas"])
        return partes_de(conf, prop)
    S = sorted(cands, key=lambda k: (k not in antes, not guardadas.get(k), -nodos[k].get("ram_gb", 0), k))[:n]
    for _ in range(n + 1):
        out = {}
        for k, x in zip(S, salen):
            parte = escena(x, S).get(k)
            if parte and nodos[k].get("disco_gb", 0) >= parte[1] / 2 ** 30 + DISCO_REPUESTO_GB:
                capas = parte[0]
                out[k] = {"puerto": puertos[k], "memoria_gb": 1, "repuesto": True, "capas_pre": capas, "cubre": x[:16],
                          "hasta": int(antes[k]["hasta"]) if k in antes and antes[k].get("capas_pre") == capas
                          and float(antes[k].get("hasta", 0)) - ahora > HORAS_PAPEL * 3600 / 2 else int(ahora + HORAS_PAPEL * 3600)}
        if set(out) == set(S[:len(salen)]):
            break
        S = [k for k in S if k in out]          # quien no sirve (sin disco, o no entraría) sale, y se recalcula con los demás
    return out


def _sin_tocar(conf, est, pub, mod, tienen, nuevos, ahora, simulacro, estado_f, registro_f, publicar_fn, nodos=None, caidos=None) -> dict:
    """Pasada con el modelo en uso: el mismo reparto, y como mucho se alargan los plazos (eso no reinicia a nadie)."""
    rep_antes = {k: v for k, v in ((est.get("publicado") or {}).get("prestamistas") or {}).items() if v.get("repuesto")}
    pub = dict(pub, prestamistas={**pub["prestamistas"], **rep_antes})   # (_auto se los quita para decidir)
    try:
        rep = repuestos(conf, est, pub, nodos or {}, caidos or {}, ahora)
    except Exception as exc:                   # los repuestos nunca estorban al modelo en uso
        print(f"repuestos: {type(exc).__name__}: {exc}", file=sys.stderr); rep = rep_antes
    pub = dict(pub, prestamistas={**{k: v for k, v in pub["prestamistas"].items() if not v.get("repuesto")}, **rep})
    con_plazo = [pub["coordinador"], *[v for v in pub["prestamistas"].values() if not v.get("repuesto")]] \
        + [x for x in [pub.get("reserva") or {}] if x.get("hasta")]
    accion = "igual" if min(float(x.get("hasta", 0)) for x in con_plazo) - ahora > HORAS_PAPEL * 3600 / 2 else "renovar"
    cambia_rep = rep != rep_antes
    if not simulacro and (accion == "renovar" or cambia_rep):
        if accion == "renovar":
            for x in con_plazo:
                x["hasta"] = int(ahora + HORAS_PAPEL * 3600)
        publicar_fn({**{k: v for k, v in conf.items() if k not in ("prestamistas", "coordinador", "reserva")}, "activo": True,
                     "prestamistas": pub["prestamistas"], "coordinador": pub["coordinador"],
                     **({"reserva": pub["reserva"]} if (pub.get("reserva") or {}).get("hasta") else {})})
    sabidas = False
    lanzada = pub.get("lanzada") or max((pub.get("entradas") or {}).values(), default=ahora)      # sin apuntar: de antes de este cambio
    if not simulacro and not pub["coordinador"].get("espera") and contesto(pub["coordinador"]["clave"], lanzada + 60):
        for k, (capas, _, modelo) in partes_de(conf, pub).items():
            sabidas = _guardar_partes(est, k, capas, modelo) or sabidas
    if not simulacro and (nuevos or sabidas or accion == "renovar" or cambia_rep):
        est["publicado"] = pub
        est["completos"] = {mod: sorted(tienen)}
        tmp = estado_f.with_suffix(".tmp"); tmp.write_text(json.dumps(est, indent=1)); tmp.replace(estado_f)
    linea = {"hora": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(ahora)), "simulacro": simulacro, "accion": accion,
             "coordinador": pub["coordinador"]["clave"][:16], "prestamistas": sorted(k[:16] for k in pub["prestamistas"]),
             "caidos": sorted(k[:16] for k, t in (est.get("caidos") or {}).items() if t > ahora and k not in pub["prestamistas"]),
             "usa": sorted(k[:16] for k in (pub["coordinador"].get("con") or pub["prestamistas"])),
             "nota": "en uso: no se cambia nada", "tienen_modelo": sorted(k[:16] for k in tienen),
             **({"repuestos": {k[:16]: {"cubre": v["cubre"], "capas": v["capas_pre"]} for k, v in rep.items()}} if rep else {})}
    with open(registro_f, "a", encoding="utf-8") as f:
        f.write(json.dumps(linea, ensure_ascii=False) + "\n")
    return linea


PUERTOS_ATACANTE = range(50800, 50900)
MARGEN_GRANDE = 1.25        # conf["atacante"]["margen"]: cuánto toma el modelo partido sobre lo que necesita


def _sobrantes(conf, prop, propone, reserva, publicados, vivo_fn) -> set:
    """Prestamistas de prop que no hacen falta para llegar a lo necesario × margen. Se quedan primero los que ya tienen el
    túnel abierto, luego los más grandes, y al final los que ahora usa el atacante. Si no se llega al margen, no sobra nadie."""
    pr, at = prop["prestamistas"], set(conf.get("_del_atacante") or ())
    quiere = prop["_propuesta"]["necesita_gb"] * float(conf["atacante"].get("margen", MARGEN_GRANDE))
    resp = {k for k in pr if k in publicados and k not in at and vivo_fn(int(publicados[k]["puerto"]))}
    orden = sorted(pr, key=lambda k: (k in at, k not in resp, -pr[k]["memoria_gb"], k))
    for i in range(1, len(orden)):
        sobra = set(orden[i:])
        q = propone(sobra | ({reserva} if reserva else set()))
        if q["_propuesta"]["suficiente"] and q["_propuesta"]["memoria_total_gb"] >= quiere \
                and q["coordinador"]["clave"] == prop["coordinador"]["clave"]:
            return sobra
    return set()
ESPERA_SUELTA_S = 5 * 60   # si un nodo del atacante no cierra su túnel en esto, el modelo grande se rehace sin él


class _Espera(Exception):
    """El modelo partido quiere nodos que aún tiene el atacante."""
    def __init__(self, nodos, quiere):
        super().__init__("espera"); self.nodos, self.quiere = nodos, quiere


def escucha(puerto: int, tabla: Path = Path("/proc/net/tcp")) -> bool:
    """¿Sigue abierto en el servidor el túnel de este puerto? Si no se puede saber, se da por abierto."""
    try:
        return any(c[3] == "0A" and int(c[1].split(":")[1], 16) == puerto
                   for c in (l.split() for l in tabla.read_text().splitlines()[1:]))
    except (OSError, ValueError, IndexError):
        return True


def _claves(prop: dict) -> set:
    return set(prop.get("prestamistas") or {}) | {(prop.get(x) or {}).get("clave") for x in ("coordinador", "reserva")} - {None}


def auto(conf: dict, simulacro: bool = True, nodos: dict | None = None, ahora: float | None = None,
         estado_f: Path = AUTO_ESTADO, registro_f: Path = AUTO_REGISTRO, publicar_fn=None, vivo_fn=None, avisar_fn=None,
         completos_fn=None, en_uso_fn=None, escucha_fn=None, respuesta_fn=None) -> dict:
    """_auto_todo y, con conf["carga"], los turnos y el registro común de nint_carga al día."""
    ahora = ahora or time.time()
    linea = _auto_todo(conf, simulacro, nodos, ahora, estado_f, registro_f, publicar_fn, vivo_fn, avisar_fn, completos_fn,
                       en_uso_fn, escucha_fn, respuesta_fn)
    if conf.get("carga") and not simulacro:
        try:
            carga_al_dia(conf, estado_f, ahora)
        except Exception as exc:                # los turnos nunca estorban al reparto
            print(f"carga: {type(exc).__name__}: {exc}", file=sys.stderr)
    return linea


def _uso_grupo(pub: dict, ahora: float) -> tuple:
    """({clave: GB}, {clave: {"gb", "hasta"}}) de lo que usa ahora un grupo publicado."""
    co, uso = pub.get("coordinador") or {}, {}
    con = co.get("con") or [k for k, v in (pub.get("prestamistas") or {}).items() if not v.get("repuesto")]
    if co.get("clave"):
        uso[co["clave"]] = float(co.get("memoria_local_gb", 0))
    for k in con:
        v = (pub.get("prestamistas") or {}).get(k) or {}
        uso[k] = DISCO_RAM_GB if v.get("disco") else float(v.get("memoria_gb", 0))
    return uso, {k: {"gb": gb, "hasta": int(float(co.get("hasta", ahora)) if k == co.get("clave") else
                                           float(((pub.get("prestamistas") or {}).get(k) or {}).get("hasta", ahora)))}
                 for k, gb in uso.items()}


def carga_al_dia(conf: dict, estado_f: Path, ahora: float):
    """Suma a los turnos lo que cada equipo trabaja ahora y lo deja en el registro común (nint_carga.REGISTRO)."""
    import nint_carga as nc
    est = json.loads(estado_f.read_text()) if estado_f.exists() else {}
    pub, uso, por = est.get("publicado") or {}, {}, {}
    if pub.get("activo"):
        co = pub.get("coordinador") or {}
        con = co.get("con") or [k for k, v in (pub.get("prestamistas") or {}).items() if not v.get("repuesto")]
        if co.get("clave"):
            uso[co["clave"]] = float(co.get("memoria_local_gb", 0))
        for k in con:
            v = (pub.get("prestamistas") or {}).get(k) or {}
            uso[k] = DISCO_RAM_GB if v.get("disco") else float(v.get("memoria_gb", 0))
        por = {k: {"gb": gb, "hasta": int(min([float(co.get("hasta", ahora))] if k == co.get("clave") else
                                                  [float(((pub.get("prestamistas") or {}).get(k) or {}).get("hasta", ahora))]))}
               for k, gb in uso.items()}
    at = {k: {"gb": float(v.get("memoria_gb", 0)), "hasta": int(v.get("hasta", ahora))} for k, v in (est.get("atacante") or {}).items()}
    est["turnos"] = nc.turnos_al_dia(est.get("turnos"), {**uso, **{k: x["gb"] for k, x in at.items()}}, ahora)
    tmp = estado_f.with_suffix(".tmp"); tmp.write_text(json.dumps(est, indent=1)); tmp.replace(estado_f)
    f = Path(conf["carga_registro"]) if conf.get("carga_registro") else nc.REGISTRO
    nc.apuntar("qwen4", por, f, ahora); nc.apuntar("atacante", at, f, ahora)
    rev_f = estado_f.with_name(estado_f.stem + "-revisa" + estado_f.suffix)
    if rev_f.exists():   # el grupo que revisa (24 dic): su propio trabajo en el registro común
        pub2 = _leer(rev_f).get("publicado") or {}
        nc.apuntar("qwen4-revisa", _uso_grupo(pub2, ahora)[1] if pub2.get("activo") else {}, f, ahora)


def _auto_todo(conf: dict, simulacro: bool = True, nodos: dict | None = None, ahora: float | None = None,
               estado_f: Path = AUTO_ESTADO, registro_f: Path = AUTO_REGISTRO, publicar_fn=None, vivo_fn=None, avisar_fn=None,
               completos_fn=None, en_uso_fn=None, escucha_fn=None, respuesta_fn=None) -> dict:
    """_auto (el modelo partido) y, si conf trae "atacante", el préstamo del atacante IA con lo que sobra. El modelo
    partido va primero siempre: si quiere un nodo del atacante, se le quita el papel, se espera a que cierre su túnel (un
    nodo que ya presta no nota un cambio de puerto) y en una pasada posterior entra. Sin esa clave, es _auto tal cual."""
    def estado():
        try:
            return json.loads(estado_f.read_text())
        except (OSError, ValueError):
            return {}
    est = estado()
    resto = dict(completos_fn=completos_fn, en_uso_fn=en_uso_fn, escucha_fn=escucha_fn, respuesta_fn=respuesta_fn, avisar_fn=avisar_fn, estado_f=estado_f, registro_f=registro_f)
    ahora = ahora or time.time()
    base_pub = publicar_fn or publicar
    rev_f = estado_f.with_name(estado_f.stem + "-revisa" + estado_f.suffix)
    if conf.get("revisa") or (_leer(rev_f).get("publicado") or {}).get("activo"):
        # Con el segundo grupo (el que revisa), cada publicación del primero o del atacante lleva también sus papeles.
        publicar_fn = lambda prop: base_pub({**prop, **({"_revisa": r} if (r := revisa_publicado(rev_f)) else {})})
        nodos = declarados(ahora=ahora, sueltas=NODOS_SSH) if nodos is None else nodos
        # El primer grupo no cuenta con los equipos del segundo; si se para, el segundo se retira y los suelta.
        nodos1 = {k: d for k, d in nodos.items() if k not in _claves(_leer(rev_f).get("publicado") or {})}
    else:
        nodos1 = nodos
    if simulacro or not (conf.get("atacante") or est.get("atacante") or est.get("atacante_sale")):
        linea = _auto(conf, simulacro, nodos1, ahora, publicar_fn=publicar_fn, vivo_fn=vivo_fn, **resto)
        return _con_revisa(linea, conf, simulacro, nodos, ahora, estado_f, rev_f, registro_f, base_pub, vivo_fn, resto)
    publicar_fn, vivo_fn, escucha_fn = publicar_fn or publicar, vivo_fn or vivo, escucha_fn or escucha
    nodos = declarados(ahora=ahora, sueltas=NODOS_SSH) if nodos is None else nodos
    nodos1 = nodos if nodos1 is None else nodos1
    tiene = est.get("atacante") or {}
    sale = {k: x for k, x in (est.get("atacante_sale") or {}).items() if escucha_fn(int(x["puerto"]))}
    atascados = {k for k, x in sale.items() if ahora - x["desde"] > ESPERA_SUELTA_S}
    quiere = set()

    def pub_grande(prop):
        choque = _claves(prop) & (set(tiene) | set(sale))
        if choque:
            raise _Espera(choque, _claves(prop))
        publicar_fn({**prop, "_atacante": tiene})
    pide = pide_atacante(conf, ahora) if conf.get("atacante") else None
    # Mientras el atacante pide memoria (su renovación, unas pocas veces al día), el modelo partido no le quita los
    # nodos que ya tiene: se reparte con los demás o espera a que termine.
    # Salvo quien puede dirigir el modelo partido (tiene el modelo entero): sin él no hay grupo (20 dic: el atacante
    # retenía a Liv, la única que dirige, y Qwen 4 quedaba parado aunque hubiera memoria para formarse).
    dirigen = {k for v in (est.get("completos") or {}).values() for k in v}
    suyos = set(tiene) - dirigen if pide else set()
    try:
        linea = _auto({**conf, "_del_atacante": sorted(set(tiene) | set(sale)),
                       "_puertos_atacante": sorted({int(x["puerto"]) for x in list(tiene.values()) + list(sale.values())}),
                       "_puertos_de": {k: int(x) for k, x in (est.get("puerto_de") or {}).items() if k not in tiene and k not in sale}}, False,
                      {k: d for k, d in nodos1.items() if k not in atascados and k not in suyos}, ahora, publicar_fn=pub_grande,
                      vivo_fn=vivo_fn, **resto)
    except _Espera as e:
        quiere = e.quiere
        linea = {"hora": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(ahora)), "simulacro": False, "accion": "espera",
                 "espera_a": sorted(k[:16] for k in e.nodos), "nota": "el atacante suelta esos nodos para el modelo partido"}
        registro_f.parent.mkdir(parents=True, exist_ok=True)
        with open(registro_f, "a", encoding="utf-8") as f:
            f.write(json.dumps(linea, ensure_ascii=False) + "\n")
    linea = _con_revisa(linea, conf, False, nodos, ahora, estado_f, rev_f, registro_f, base_pub, vivo_fn, resto)
    quiere = quiere | _claves(_leer(rev_f).get("publicado") or {})   # el atacante tampoco toma los del grupo que revisa
    try:
        linea = {**linea, **_atacante(conf, estado(), nodos, tiene, sale, quiere, ahora, estado_f, publicar_fn, vivo_fn, pide),
                 **({"atacante_pide": pide.get("modelo")} if pide else {})}
    except Exception as exc:                    # lo del atacante nunca estorba al modelo partido
        linea = {**linea, "atacante_error": f"{type(exc).__name__}: {exc}"[:200]}
        print(linea["atacante_error"], file=sys.stderr)
    return linea


def _leer(f: Path) -> dict:
    try:
        return json.loads(f.read_text())
    except (OSError, ValueError):
        return {}


def revisa_publicado(rev_f: Path) -> dict | None:
    """Los papeles vigentes del grupo que revisa (para volver a publicarlos con cada cambio del primero), o None."""
    pub = _leer(rev_f).get("publicado") or {}
    if not pub.get("activo") or not (pub.get("coordinador") or {}).get("clave"):
        return None
    return {"coordinador": pub["coordinador"], "prestamistas": pub.get("prestamistas") or {},
            **({"reserva": pub["reserva"]} if (pub.get("reserva") or {}).get("hasta") else {})}


def duenos_red(conf: dict, abrir=None) -> dict:
    """clave -> cuenta de cobro, de nodos.json de la última época liquidada (conf["revisa"]["duenos_url"] o el buzón del pago).
    {} si no se puede leer: entonces solo se aparta a quien dirige el primer grupo."""
    rv = conf.get("revisa") if isinstance(conf.get("revisa"), dict) else {}
    url = rv.get("duenos_url") or (conf.get("pago_partido") or {}).get("buzon")
    if not url:
        return {}
    try:
        ab = abrir or (lambda u: urllib.request.urlopen(urllib.request.Request(u, headers={"User-Agent": "nint-reparto"}), timeout=30))
        with ab(url.rstrip("/") + "/v1/epocas") as r:
            lista = json.loads(r.read())
        ep = max(int(n) for n, fs in lista.items() if "LIQUIDADA" in fs and "nodos.json" in fs)
        with ab(f"{url.rstrip('/')}/v1/epocas/{ep}/nodos.json") as r:
            nodos = json.loads(r.read())
        return {k: d["cuenta"] for k, d in nodos.items() if isinstance(d, dict) and isinstance(d.get("cuenta"), str) and d["cuenta"]}
    except Exception as exc:
        print(f"revisa: dueños sin leer ({type(exc).__name__})", file=sys.stderr)
        return {}


def _con_revisa(linea, conf, simulacro, nodos, ahora, estado_f, rev_f, registro_f, base_pub, vivo_fn, resto) -> dict:
    try:
        r = _revisa(conf, simulacro, nodos, ahora, estado_f, rev_f, registro_f, base_pub, vivo_fn, resto)
        return {**linea, **({"revisa": r} if r else {})}
    except Exception as exc:                    # el grupo que revisa nunca estorba al primero
        print(f"revisa: {type(exc).__name__}: {exc}", file=sys.stderr)
        return {**linea, "revisa_error": f"{type(exc).__name__}: {exc}"[:200]}


def _revisa(conf, simulacro, nodos, ahora, estado_f, rev_f, registro_f, base_pub, vivo_fn, resto) -> dict | None:
    """Segundo grupo del modelo partido (24 dic), con conf["revisa"] = {"activo": true[, "no_dirigen": [claves]]}: con lo que
    sobra después del primero y del atacante, otro grupo de Qwen 4 dirigido por un dueño distinto del que dirige el primero
    (y no por la app de Windows, cuyo auditor aún no revisa). Quien lo dirige revisa en el hueco de cada hora las respuestas
    del primero (nint_auditoria_partida.revisar), y así se pagan. Solo existe mientras el primero publica: si el primero se
    para, este se retira y le deja sus equipos. Las mismas reglas de _auto, con su propio estado (auto-revisa.json)."""
    rv = conf.get("revisa") if isinstance(conf.get("revisa"), dict) else {}
    est1, est2 = _leer(estado_f), _leer(rev_f)
    pub1, pub2 = est1.get("publicado") or {}, est2.get("publicado") or {}
    activo = bool(rv.get("activo")) and bool(pub1.get("activo")) and bool((pub1.get("coordinador") or {}).get("clave"))
    if not activo and not pub2.get("activo"):
        return None
    nodos = declarados(ahora=ahora, sueltas=NODOS_SSH) if nodos is None else nodos
    del1 = _claves(pub1) if pub1.get("activo") else set()
    atac = set(est1.get("atacante") or {}) | set(est1.get("atacante_sale") or {})
    puertos = {int(v["puerto"]) for v in (pub1.get("prestamistas") or {}).values() if "puerto" in v} \
        | {int(x["puerto"]) for x in list((est1.get("atacante") or {}).values()) + list((est1.get("atacante_sale") or {}).values())}
    c1 = (pub1.get("coordinador") or {}).get("clave")
    dn = duenos_red(conf) if activo else {}
    dueno = lambda k: dn.get(k) or k
    no_dirigen = {k for k, d in nodos.items() if d.get("win") or (c1 and dueno(k) == dueno(c1))} | set(rv.get("no_dirigen") or ())
    pago = conf.get("pago_partido")
    # (con "atacante" o "carga", también este toma solo lo que necesita más el margen, y deja el resto)
    conf2 = {k: v for k, v in conf.items() if k not in ("revisa", "prestamistas", "coordinador", "reserva")}
    conf2.update(_trabajo="qwen4-revisa", _no_dirigen=sorted(no_dirigen), _puertos_atacante=sorted(puertos),
                 fuera=sorted(set(conf.get("fuera") or []) | del1 | atac),
                 **({"pago_partido": {**pago, "pendiente": str(Path(pago.get("pendiente", ASIGNACION_PENDIENTE)).with_name(
                     Path(pago.get("pendiente", ASIGNACION_PENDIENTE)).stem + "-revisa.json"))}} if pago else {}))
    g1 = {**{k: v for k, v in conf.items() if k not in ("prestamistas", "coordinador", "reserva", "revisa")},
          **({"activo": True, "prestamistas": pub1["prestamistas"], "coordinador": pub1["coordinador"],
              **({"reserva": pub1["reserva"]} if (pub1.get("reserva") or {}).get("hasta") else {})}
             if pub1.get("activo") else {"activo": False, "prestamistas": {}}),
          "_atacante": est1.get("atacante") or {}}

    def pub_revisa(prop):
        r = {"coordinador": prop["coordinador"], "prestamistas": prop["prestamistas"],
             **({"reserva": prop["reserva"]} if (prop.get("reserva") or {}).get("hasta") else {})} \
            if prop.get("activo", True) and (prop.get("coordinador") or {}).get("clave") else None
        base_pub({**g1, **({"_revisa": r} if r else {}), "_solo_revisa": True})
    if not activo:   # el primero ya no publica, o se apagó el interruptor: se retira ya, aunque esté en uso
        if not simulacro:
            base_pub({**g1, "_solo_revisa": True})
            est2["publicado"] = {"activo": False}
            tmp = rev_f.with_suffix(".tmp"); tmp.write_text(json.dumps(est2, indent=1)); tmp.replace(rev_f)
        return {"accion": "retirar", "nota": "el primer grupo no publica" if rv.get("activo") else "apagado en la configuración"}
    nodos2 = {k: d for k, d in nodos.items() if k not in del1 and k not in atac}
    r2 = dict(resto, estado_f=rev_f, registro_f=registro_f.with_name(registro_f.stem + "-revisa" + registro_f.suffix))
    linea = _auto(conf2, simulacro, nodos2, ahora, publicar_fn=pub_revisa, vivo_fn=vivo_fn, **r2)
    return {k: linea[k] for k in ("accion", "coordinador", "prestamistas", "memoria_gb", "necesita_gb", "nota") if k in linea}


PIDE_ATACANTE = Path("/var/lib/nint-epocas-def/atacante/pide-memoria.json")   # conf["atacante"]["pide"]


def pide_atacante(conf: dict, ahora: float) -> dict | None:
    """La petición de memoria del atacante grande (la escribe nint_coordinador --atacante antes y durante su
    renovación): {"modelo", "gb", "hasta"} vigente, o None."""
    a = conf.get("atacante") or {}
    try:
        p = json.loads(Path(a.get("pide") or PIDE_ATACANTE).read_text())
        return p if float(p.get("hasta", 0)) > ahora and float(p.get("gb", 0)) > 0 else None
    except (OSError, ValueError, TypeError, AttributeError):
        return None


def _atacante(conf, est, nodos, tiene, sale, quiere, ahora, estado_f, publicar_fn, vivo_fn, pide=None) -> dict:
    a, pub = conf.get("atacante") or {}, est.get("publicado") or {}
    grande = _claves(pub) if pub.get("activo") else set()
    sale = dict(sale)
    caidos = {k: t for k, t in (est.get("atacante_caidos") or {}).items() if t > ahora}
    nuevo = {}
    if a:
        import nint_presta_atacante as pa
        for k, p in tiene.items():
            if ahora - p["desde"] > pa.MIN_TUNEL_S and not vivo_fn(int(p["puerto"])):
                caidos[k] = ahora + pa.HORAS_CAIDO * 3600
        dirigen = {k for v in (est.get("completos") or {}).values() for k in v}     # quien puede dirigir el modelo partido
        fallan = set(vigentes(est.get("caidos") or {}, nodos, ahora))             # los que le fallan al modelo partido
        del_grande = dirigen | fallan
        # con petición vigente, el atacante también puede usar los que podrían dirigir el modelo partido (sin quitárselos
        # si ya los usa: «grande» sigue fuera) y los que el modelo partido querría pero aún no tiene
        # (un nodo que le falla al modelo partido tampoco le sirve al atacante: queda fuera siempre)
        no = grande | set(sale) | set(caidos) | fallan | set(conf.get("fuera") or []) | quiere | (set() if pide else dirigen)
        cerca = {k: d for k, d in nodos.items() if d.get("ultima", 0) >= ahora - HORAS_SENAL * 3600}
        if conf.get("carga"):
            import nint_carga as nc
            trab = nc.leer(Path(conf["carga_registro"]) if conf.get("carga_registro") else nc.REGISTRO).get("trabajos") or {}
            lib = {k: nc.libre_gb(k, d, trab, "atacante", ahora=ahora) for k, d in cerca.items()}
            cerca = {k: dict(d, ram_gb=lib[k] + pa.RESERVA_GB) for k, d in cerca.items() if lib[k] >= 1}
        vig = {k: p for k, p in tiene.items() if k not in no and k in cerca}
        fuente = cerca
        if pide:
            # Durante la renovación (19 dic): no se le cambia el prestamista al atacante mientras su túnel siga vivo
            # (los caídos ya están en «caidos»), aunque haya perdido la señal o el registro de carga diga que va justo.
            # Cambiarlo justo cuando arranca le deja sin memoria: el nuevo aún no tiene túnel.
            sigue = {k: p for k, p in tiene.items() if k in nodos and k not in grande | quiere | set(caidos) | set(conf.get("fuera") or [])}
            if sigue:
                vig, fuente = sigue, {**cerca, **{k: nodos[k] for k in sigue if k not in cerca}}
                no = no - set(sigue)
        ocupados = {int(x["puerto"]) for x in sale.values()} \
            | {int(p["puerto"]) for k, p in tiene.items() if k not in vig} \
            | {int(p["puerto"]) for p in ((pub.get("prestamistas") or {}).values() if pub.get("activo") else ()) if "puerto" in p}
        # el último puerto de cada nodo (modelo partido o atacante): se le vuelve a dar el mismo
        previos = dict(est.get("puerto_de") or {})
        previos.update({k: int(p["puerto"]) for k, p in ((pub.get("prestamistas") or {}).items()) if "puerto" in p})
        previos.update({k: int(p["puerto"]) for k, p in tiene.items()})
        # Mientras los que hay basten, no se cambian por otros: cambiar corta al atacante.
        nuevo = (pa.elegir(conf, {k: fuente[k] for k in vig}, no, ahora, vig, ocupados, previos) if vig else None) \
            or (vig if pide and vig else None) \
            or pa.elegir(conf, fuente, no, ahora, vig, ocupados, previos) or {}
        nuevo = {k: dict(p, desde=tiene.get(k, {}).get("desde", ahora)) for k, p in nuevo.items()}
        if set(nuevo) == set(tiene) and min((p["hasta"] for p in tiene.values()), default=ahora + 9e9) - ahora > 3600:
            nuevo = tiene
    if nuevo != tiene:
        if a and set(tiene) - set(nuevo):
            pa.escribir(conf, None)             # antes de soltar a nadie: que el atacante no cuente con ellos
        cf = {k: v for k, v in conf.items() if k not in ("prestamistas", "coordinador", "reserva")}
        if grande:
            cf.update(activo=True, prestamistas=pub["prestamistas"], coordinador=pub["coordinador"],
                      **({"reserva": pub["reserva"]} if (pub.get("reserva") or {}).get("hasta") else {}))
        else:
            cf.update(activo=False, prestamistas={})
        publicar_fn({**cf, "_atacante": nuevo, "_solo_atacante": True})
        sale.update({k: {"puerto": p["puerto"], "desde": ahora} for k, p in tiene.items() if k not in nuevo})
    antes = {k: est.get(k) for k in ("atacante", "atacante_sale", "atacante_caidos", "puerto_de")}
    puerto_de = dict(est.get("puerto_de") or {})
    puerto_de.update({k: int(p["puerto"]) for k, p in ((pub.get("prestamistas") or {}).items()) if "puerto" in p})
    puerto_de.update({k: int(p["puerto"]) for k, p in nuevo.items()})
    est.update(atacante=nuevo, atacante_sale=sale, atacante_caidos=caidos, puerto_de=puerto_de)
    if antes != {k: est[k] for k in antes}:
        tmp = estado_f.with_suffix(".tmp"); tmp.write_text(json.dumps(est, indent=1)); tmp.replace(estado_f)
    if a:
        pa.escribir(conf, nuevo or None)
    return {"atacante": sorted(k[:16] for k in nuevo), **({"atacante_sale": sorted(k[:16] for k in sale)} if sale else {})}


def _auto(conf: dict, simulacro: bool = True, nodos: dict | None = None, ahora: float | None = None,
         estado_f: Path = AUTO_ESTADO, registro_f: Path = AUTO_REGISTRO, publicar_fn=None, vivo_fn=None, avisar_fn=None,
         completos_fn=None, en_uso_fn=None, escucha_fn=None, respuesta_fn=None) -> dict:
    """Una pasada automática (temporizador cada hora), sin nadie que apruebe a mano:
    - elige con lo que los nodos declaran (RAM, disco, si pueden prestar o dirigir);
    - si la memoria llega para el modelo de la configuración, publica los papeles (presta.json + llaves) con
      «hasta» a HORAS_PAPEL horas; si no llega, no publica, o retira los que hubiera;
    - un trozo publicado que no responde tras MIN_TUNEL_S queda fuera HORAS_CAIDO horas y se reparte sin él;
    - el coordinador no cambia mientras siga dando señales (baja o tiene el modelo) en HORAS_COORD_AUSENTE horas.
    - mientras el coordinador baja el modelo: si falta memoria no se le retira (cortaría la descarga), y si hay otro
      equipo que también podría dirigir, lo baja a la vez como reserva; dirige el primero que lo tenga entero.
    simulacro=True: decide y lo apunta, pero no publica nada ni avisa."""
    ahora = ahora or time.time()
    publicar_fn = publicar_fn or publicar
    vivo_fn = vivo_fn or vivo
    avisar_fn = avisar_fn or avisar
    completos_fn = completos_fn or completos
    en_uso_fn = en_uso_fn or en_uso
    escucha_fn = escucha_fn or escucha
    respuesta_fn = respuesta_fn or ultima_respuesta
    if conf.get("pago_partido") and not simulacro:   # la asignación que no llegó al buzón en la pasada anterior
        subir_asignacion(conf["pago_partido"], Path(conf["pago_partido"].get("pendiente", ASIGNACION_PENDIENTE)), conf["pago_partido"].get("_abrir"))
    try:
        est = json.loads(estado_f.read_text())
    except (OSError, ValueError):
        est = {}
    nodos = declarados(ahora=ahora, sueltas=NODOS_SSH) if nodos is None else nodos
    caidos = vigentes(est.get("caidos") or {}, nodos, ahora)
    pub = est.get("publicado") or {}
    # Quien dirige está cargando o usando el modelo: cualquier cambio lo cortaría y habría que empezar de nuevo. No se
    # toca nada. Si se cae uno de los que usa, su llama-server se cierra, deja de estar en uso y se rehace el reparto.
    c0, pr0 = pub.get("coordinador") or {}, {k: v for k, v in (pub.get("prestamistas") or {}).items() if not v.get("repuesto")}
    pub = dict(pub, prestamistas=pr0) if pub.get("prestamistas") else pub
    rep_pub = {k: v for k, v in ((est.get("publicado") or {}).get("prestamistas") or {}).items() if v.get("repuesto")}
    usando = bool(pub.get("activo")) and nodos.get(c0.get("clave"), {}).get("ultima", 0) >= ahora - HORAS_COORD_AUSENTE * 3600 \
        and any(en_uso_fn(int(pr0[k]["puerto"])) for k in (c0.get("con") or pr0) if k in pr0)
    # Salvo que uno de los que usa haya perdido su túnel: esa conexión no vuelve aunque el equipo vuelva, y quien dirige puede
    # quedarse colgado con los demás abiertos. Se rehace sin él; si no alcanza, se retira, y vuelve a contar en media hora.
    # Quien avisa que va a cerrarse para actualizarse sale en el siguiente hueco entre pruebas (o ya, si no se usa), sin
    # contarlo como caída: ni media hora fuera ni aviso. Vuelve a contar cuando mande una ficha sin el aviso.
    sale = {k for k, d in nodos.items() if d.get("saliendo")}
    en_pub = sale & ({c0.get("clave")} | set(pr0)) if pub.get("activo") else set()
    hueco = not en_pub or not usando or ahora - min(nodos[k]["saliendo"] for k in en_pub) >= ESPERA_HUECO_S \
        or respuesta_fn(c0.get("clave")) > min(nodos[k]["saliendo"] for k in en_pub) \
        or any(not escucha_fn(int(pr0[k]["puerto"])) for k in en_pub if k in pr0)
    if hueco:
        if en_pub:
            usando = False
        nodos = {k: d for k, d in nodos.items() if k not in sale}
    else:
        sale = set()                                # aún no: sigue como estaba
    rotos = {}
    if usando:
        for k in [k for k in (c0.get("con") or pr0) if k in pr0]:
            p = int(pr0[k]["puerto"])
            nuevo = ahora - max((pub.get("entradas") or {}).get(k, 0), pub.get("lanzada") or 0) < MIN_TUNEL_S    # aún se conecta
            if not nuevo and k not in sale and not en_uso_fn(p) and (k in (est.get("rotos") or {}) or not escucha_fn(p)):
                rotos[k] = (est.get("rotos") or {}).get(k, ahora)
        fuera_roto = [k for k, t in rotos.items() if ahora - t >= ROTO_S]
        if fuera_roto:
            usando = False
            caidos.update({k: ahora + HORAS_CAIDO * 3600 for k in fuera_roto})
    if rotos != (est.get("rotos") or {}) and not simulacro:
        est["rotos"] = rotos
        tmp = estado_f.with_suffix(".tmp"); tmp.write_text(json.dumps(est, indent=1)); tmp.replace(estado_f)
    # Mientras baja su parte de internet (precarga), un prestamista aún no abre su túnel (y, si su app pausa las rondas al
    # prestar, tampoco manda registros): no está apagado ni callado. Cuenta como señal la espera de su precarga, como mucho
    # ESPERA_PRE_S desde que empezó (24 dic: tres grupos cayeron a la vez a los 30 min de la última señal de sus
    # equipos, antes de que acabara la espera, y Qwen 4 no llegaba a cargar). Si de verdad está apagado, la espera a los
    # mudos acaba igual (ESPERA_PRE_MUDO_S) y después lo detecta su túnel, como siempre.
    pre_vivo = lambda k: pub.get("activo") and isinstance((est.get("pre") or {}).get(k), dict) \
        and ahora - float(est["pre"][k].get("desde", 0)) < ESPERA_PRE_S
    mudos = {}
    if pub.get("activo") and not usando:
        for k in [k for k in pr0 if k in caidos and k not in rotos and vivo_fn(int(pr0[k]["puerto"]))]:
            caidos.pop(k)                           # volvió antes de rehacer el reparto
        ahi = [k for k in pr0 if k not in caidos and k not in sale]
        callan = [k for k in ahi if not pre_vivo(k) and not vivo_fn(int(pr0[k]["puerto"]))]
        mudos = {k: (est.get("mudos") or {}).get(k, ahora) for k in callan}
        ya = c0.get("clave") in {k for v in (est.get("completos") or {}).values() for k in v}     # ya tiene el modelo
        desde = lambda k: max((pub.get("entradas") or {}).get(k, pub.get("desde", ahora)), pub.get("lanzada") or 0)   # tras la espera de precarga
        fuera_ya = [k for k in callan if ahora - desde(k) > (MIN_TUNEL_S if ya else MIN_TUNEL_BAJANDO_S) and ahora - mudos[k] >= MUDO_MIN_S]
        # Quien dirige ya tiene el modelo y nadie lo usa: un trozo que no responde tiene parados a los demás. Si con los que
        # responden alcanza, se sigue sin él en unos minutos.
        if ya and c0["clave"] in nodos:
            quedan = {k: d for k, d in nodos.items() if k == c0["clave"] or (k in ahi and k not in callan)}
            if elegir(dict(conf, prestamistas=pr0), quedan, ahora=ahora, coord_fijo=c0["clave"],
                      fuera=set(caidos))["_propuesta"]["suficiente"]:
                fuera_ya += [k for k in callan if k not in fuera_ya and ahora - mudos[k] >= MUDO_RAPIDO_S]
        for k in fuera_ya:
            caidos[k] = ahora + HORAS_CAIDO * 3600
            mudos.pop(k)
    if not simulacro and mudos != (est.get("mudos") or {}):
        est["mudos"], est["caidos"] = mudos, dict(caidos)      # ya: esta pasada puede acabar sin publicar (esperando un nodo)
        tmp = estado_f.with_suffix(".tmp"); tmp.write_text(json.dumps(est, indent=1)); tmp.replace(estado_f)
    coord_antes = (pub.get("coordinador") or {}).get("clave") if pub.get("activo") else None
    reciente = lambda k: bool(k) and nodos.get(k, {}).get("ultima", 0) >= ahora - HORAS_COORD_AUSENTE * 3600
    fijo = coord_antes if reciente(coord_antes) else None
    res_antes = (pub.get("reserva") or {}).get("clave") if pub.get("activo") else None
    mod = ",".join(x["sha256"] for x in partes_modelo(conf["modelo"])) if conf.get("modelo") else ""
    tienen = set((est.get("completos") or {}).get(mod) or [])   # quién tiene ya el modelo entero
    faltan = {k for k in (coord_antes, res_antes) if k} - tienen
    nuevos = set(completos_fn(faltan, pub.get("desde", ahora))) if faltan else set()
    tienen |= nuevos
    if fijo is None and res_antes is None and not pub.get("activo"):
        vivos_ya = {k: d for k, d in nodos.items() if k not in set(conf.get("fuera") or []) and d.get("ultima", 0) >= ahora - HORAS_SENAL * 3600}
        fijo = next((k for k in sorted(tienen) if k in vivos_ya and k not in caidos and elegir(
            conf, vivos_ya | {u: nodos[u] for u in conf.get("ultimo_recurso") or [] if u in nodos}, ahora=ahora, coord_fijo=k,
            fuera=set(caidos))["_propuesta"]["suficiente"]), None)
    if usando:
        if est.pop("parado_desde", None) and not simulacro:
            estado_f.write_text(json.dumps(est, indent=1))
        return _sin_tocar(conf, est, pub, mod, tienen, nuevos, ahora, simulacro, estado_f, registro_f, publicar_fn, nodos, caidos)
    if conf.get("carga"):
        import nint_carga as nc
        # El modelo partido va primero: lo del atacante no le resta (si quiere esos equipos, el atacante los suelta).
        conf = dict(conf, _trabajos={t: v for t, v in (nc.leer(conf.get("carga_registro") and Path(conf["carga_registro"])
                                     or nc.REGISTRO).get("trabajos") or {}).items() if t != "atacante"})
    enteros = set(tienen)
    if manifiesto_trozos(conf):
        conf = dict(conf, _completos=sorted(enteros))
        tienen = enteros | {k for k, d in nodos.items() if sabe_trozos(d) and (d.get("presta") or {}).get("llama")}
    # Equipos que ya no se usan para esto (conf["fuera"]): no se corta lo que está en marcha, pero no entran en otro reparto.
    fuera_conf = set(conf.get("fuera") or [])
    # conf["ultimo_recurso"]: de esos, los que entran solo si sin ellos no llega la memoria. El que ya entró no se saca por
    # que vuelva otro: cambiar el reparto obliga a cargar el modelo otra vez.
    ultimo = fuera_conf & set(conf.get("ultimo_recurso") or [])
    if ultimo:
        dentro_ya = set(pub.get("prestamistas") or {}) if pub.get("activo") else set()
        sin = {k: d for k, d in nodos.items() if k not in fuera_conf
               and (k in dentro_ya or d.get("ultima", 0) >= ahora - HORAS_SENAL * 3600)}
        if not elegir(conf, sin, ahora=ahora, coord_fijo=fijo, fuera=set(caidos))["_propuesta"]["suficiente"]:
            fuera_conf -= ultimo
        fuera_conf -= ultimo & dentro_ya
    nodos = {k: d for k, d in nodos.items() if k not in fuera_conf}
    if reciente(res_antes) and res_antes in tienen and (fijo is None or fijo not in tienen):
        fijo, res_antes = res_antes, (coord_antes if reciente(coord_antes) else None)   # la reserva acabó antes: dirige
    elif fijo is None and reciente(res_antes):
        fijo, res_antes = res_antes, None
    res_antes = res_antes if reciente(res_antes) else None
    if fijo not in tienen:                          # aún se baja el modelo: que entren o vuelvan equipos no cuesta nada
        for k, t in list(caidos.items()):
            fuera_desde = t - HORAS_CAIDO * 3600    # lo quitamos, pero ha vuelto a dar señal: otra oportunidad
            if k not in (pub.get("prestamistas") or {}) and ahora - fuera_desde >= MIN_REINTENTO_S \
                    and nodos.get(k, {}).get("ultima", 0) > fuera_desde:
                caidos.pop(k)
    # Solo cuentan los equipos con señal reciente. Quien ya está en el reparto sigue por su propio control: el
    # trozo, por su túnel (caidos); el coordinador, por HORAS_COORD_AUSENTE. Así no se para un trabajo en marcha.
    dentro = (set(pub.get("prestamistas") or {}) if pub.get("activo") else set()) | {k for k in (fijo, res_antes) if k} \
        | ({k for k in rep_pub if k in nodos} if pub.get("activo") else set())   # los repuestos ya tienen su parte: entran
    # Pero un prestamista o repuesto que lleva más de SENAL_REPUESTO_S sin señal y sin túnel abierto está apagado: si se
    # le mete en el grupo, nadie abre su conexión, a los MIN_TUNEL_S cae y hay que cargar todo otra vez (18 dic: grupos
    # con equipos callados desde hacía 4 h, 5 recargas en una tarde). Los nuevos, igual: solo con señal reciente.
    puertos_pub = {k: int(v["puerto"]) for k, v in {**rep_pub, **(pub.get("prestamistas") or {})}.items() if "puerto" in v}
    senal = lambda k: nodos.get(k, {}).get("ultima", 0) >= ahora - SENAL_REPUESTO_S
    for k in [k for k in dentro if k not in (fijo, res_antes) and k not in caidos and not senal(k) and not pre_vivo(k)
              and not (k in puertos_pub and escucha_fn(puertos_pub[k]))]:
        caidos[k] = ahora + HORAS_CAIDO * 3600      # como un túnel caído: fuera HORAS_CAIDO, vuelve si da señal
    dentro -= set(caidos)
    nodos = {k: d for k, d in nodos.items() if k in dentro or senal(k)}
    base = dict(conf, prestamistas={**rep_pub, **(pub.get("prestamistas") or {})})   # así el repuesto conserva su puerto (y sus capas)
    if fijo and fijo == coord_antes and fijo in tienen:
        # El modelo ya funciona: cambiar la lista obliga a volver a cargarlo entero. Los nuevos esperan a que haya que
        # rehacer el reparto por otro motivo (uno se cae), y entonces entran todos.
        if not any(k in caidos or k in sale for k in (pub.get("prestamistas") or {})):
            quietos = {k: d for k, d in nodos.items() if k in dentro}
            if elegir(base, quietos, ahora=ahora, coord_fijo=fijo, fuera=set(caidos))["_propuesta"]["suficiente"]:
                nodos = quietos
    propone = lambda sin=(): elegir(base, nodos, horas_prestamo=HORAS_PAPEL, ahora=ahora, coord_fijo=fijo, fuera=set(caidos) | set(sin))
    prop = propone()
    c = (prop.get("coordinador") or {}).get("clave")
    if c and c not in enteros and manifiesto_trozos(conf):
        prop["coordinador"]["por_trozos"] = True     # no tiene el modelo entero: baja solo su parte
    # Reserva: la de antes o, mientras quien dirige aún baja, el de más disco que también podría dirigir sin él. Nunca
    # si sin su memoria no alcanza: entonces hace falta prestando.
    otros = {k: d for k, d in nodos.items() if k != c and k not in caidos}
    cand = [res_antes] if res_antes in otros else [] if c in tienen or not prop["_propuesta"]["suficiente"] else sorted(
        (k for k in otros if puede_dirigir(conf, otros, k)), key=lambda k: (-nodos[k].get("disco_gb", 0), k))
    reserva = None
    if cand:
        q = propone(cand[:1])
        if q["_propuesta"]["suficiente"] and q["coordinador"]["clave"] == c:
            prop, reserva = q, cand[0]
            if reserva not in tienen:               # cuando ya lo tiene entero, no hace falta pedirle nada más
                prop["reserva"] = {"clave": reserva, "hasta": int(ahora + HORAS_PAPEL * 3600)}
    # Con el atacante IA en la red, el modelo partido toma lo que necesita más un margen y deja el resto. Solo cuando de todos
    # modos hay que cargarlo (empieza, cambia quien dirige, se cae uno de los que usa) o quien dirige aún lo baja.
    if conf.get("carga") and prop["_propuesta"]["suficiente"]:
        # Reparto entre todos (nint_carga): al cargar, cada equipo como mucho al 60 % de su tope, primero los que menos han
        # trabajado, como mucho 4 en la cadena; los demás quedan para el atacante, los repuestos o otro grupo.
        usa0 = (pub.get("coordinador") or {}).get("con") or pub.get("prestamistas") or {}
        c = (prop.get("coordinador") or {}).get("clave")
        if not (pub.get("activo") and c == coord_antes and c in tienen and not any(k in caidos or k in sale for k in usa0)):
            caps = {k: float(v["memoria_gb"]) for k, v in prop["prestamistas"].items()}
            ck = conf["carga"] if isinstance(conf["carga"], dict) else {}
            grupo = nc.elegir_grupo(prop["_propuesta"]["necesita_gb"], caps, est.get("turnos"),
                                    local=float(prop["coordinador"].get("memoria_local_gb", 0)),
                                    objetivo=float(ck.get("objetivo", nc.CARGA_OBJETIVO)), max_n=int(ck.get("max_prestadores", nc.MAX_PRESTADORES)))
            sobra = set(caps) - set(grupo or caps)
            if sobra:
                q = propone(sobra | ({reserva} if reserva else set()))
                if q["_propuesta"]["suficiente"] and q["coordinador"]["clave"] == c:
                    prop = dict(q, **({"reserva": prop["reserva"]} if prop.get("reserva") else {}))
    elif conf.get("atacante") and prop["_propuesta"]["suficiente"]:
        pp, usa0 = {**rep_pub, **(pub.get("prestamistas") or {})}, (pub.get("coordinador") or {}).get("con") or pub.get("prestamistas") or {}
        c = (prop.get("coordinador") or {}).get("clave")
        if not (pub.get("activo") and c == coord_antes and c in tienen and not any(k in caidos or k in sale for k in usa0)):
            sobra = _sobrantes(conf, prop, propone, reserva, pp, vivo_fn)
            if sobra:
                q = propone(sobra | ({reserva} if reserva else set()))
                if q["_propuesta"]["suficiente"] and q["coordinador"]["clave"] == c:
                    prop = dict(q, **({"reserva": prop["reserva"]} if prop.get("reserva") else {}))
    p = prop["_propuesta"]
    if not p["suficiente"] and fijo and fijo == coord_antes and fijo not in tienen:
        # Está bajando el modelo: se le deja seguir con el último reparto aunque ahora falte memoria.
        hasta = int(ahora + HORAS_PAPEL * 3600)
        prop = dict(prop, coordinador=dict(pub["coordinador"], hasta=hasta),
                    prestamistas={k: dict(v, hasta=hasta) for k, v in pub["prestamistas"].items()},
                    _propuesta=dict(p, suficiente=True, nota=p["nota"] + "; se deja acabar la descarga del modelo"))
        prop.pop("reserva", None)
        if res_antes and res_antes not in tienen and res_antes not in prop["prestamistas"]:
            prop["reserva"] = {"clave": res_antes, "hasta": hasta}; reserva = res_antes
        p = prop["_propuesta"]
    if p["suficiente"] and prop.get("coordinador"):
        # A quien dirige solo se le nombran los trozos que ya responden: los demás pueden conectarse sin que su
        # orden cambie (un cambio le obliga a cargar el modelo otra vez). Con el modelo ya entero, esa lista queda
        # fija mientras no se caiga uno de los que usa.
        prest, antes = prop["prestamistas"], (pub.get("coordinador") or {})
        usa = [k for k in (antes.get("con") or sorted(pub.get("prestamistas") or {}))] if pub.get("activo") else []
        if c == coord_antes and c in tienen and usa and all(k in prest and k not in caidos for k in usa):
            con = sorted(usa)
        else:
            con = sorted(k for k, v in prest.items() if vivo_fn(int(v["puerto"])))
            if not con or not elegir(base, {k: d for k, d in nodos.items() if k == c or k in con}, ahora=ahora,
                                     coord_fijo=c)["_propuesta"]["suficiente"]:
                con = sorted(prest)                 # sin los que faltan no alcanza: cuentan todos, como antes
        prop["coordinador"] = dict(prop["coordinador"], con=con)
    # Antes de una carga nueva, cada uno baja su parte de internet. Si quien dirige ya tiene la orden de cargar este mismo
    # reparto, no se le quita. Con el modelo en uso no se llega aquí.
    espera, lanzada = {}, pub.get("lanzada")
    if p["suficiente"] and c in tienen and conf.get("precarga"):
        partes, viejo = partes_de(conf, prop), pub.get("coordinador") or {}
        mismas = lambda a: {k: (int(a["prestamistas"][k]["puerto"]), v[0]) for k, v in partes_de(conf, a).items()}
        if not (pub.get("activo") and viejo.get("clave") == c and not viejo.get("espera")
                and mismas(pub) == mismas(prop)):
            antes_pre = json.dumps([est.get("pre"), est.get("guardadas"), est.get("pre_inicio")], sort_keys=True)
            est["pre_inicio"] = est.get("pre_inicio") or ahora
            espera = por_bajar(est, partes, nodos, ahora) if ahora - est["pre_inicio"] < ESPERA_PRE_TOTAL_S else {}
            if espera:
                prop["coordinador"]["espera"] = True; est.pop("parado_desde", None)
            else:
                est.pop("pre", None); est.pop("pre_inicio", None); lanzada = ahora
            if not simulacro and antes_pre != json.dumps([est.get("pre"), est.get("guardadas"), est.get("pre_inicio")], sort_keys=True):
                tmp = estado_f.with_suffix(".tmp"); tmp.write_text(json.dumps(est, indent=1)); tmp.replace(estado_f)
    empujon = False
    if p["suficiente"]:
        accion = "renovar" if pub.get("activo") else "publicar"
        if accion == "renovar":   # mismo reparto y plazo de sobra: no se toca presta.json (pasada barata, sin oscilar)
            mismo = ((pub.get("coordinador") or {}).get("clave") == (prop.get("coordinador") or {}).get("clave")
                     and (pub.get("coordinador") or {}).get("memoria_local_gb") == (prop.get("coordinador") or {}).get("memoria_local_gb")
                     and {k: (v.get("puerto"), v.get("memoria_gb")) for k, v in (pub.get("prestamistas") or {}).items()}
                     == {k: (v.get("puerto"), v.get("memoria_gb")) for k, v in prop["prestamistas"].items()}
                     and sorted((pub.get("coordinador") or {}).get("con") or pub.get("prestamistas") or {}) == prop["coordinador"]["con"]
                     and bool((pub.get("coordinador") or {}).get("espera")) == bool(espera)
                     and ((pub.get("reserva") or {}).get("clave"), bool((pub.get("reserva") or {}).get("hasta")))
                     == (reserva, bool(prop.get("reserva"))))
            plazo = min([float((pub.get("coordinador") or {}).get("hasta", 0))]
                        + [float(v.get("hasta", 0)) for v in (pub.get("prestamistas") or {}).values()]
                        + [float(x["hasta"]) for x in [pub.get("reserva") or {}] if x.get("hasta")])
            if mismo and plazo - ahora > HORAS_PAPEL * 3600 / 2:
                accion = "igual"
                emp = [t for t in est.get("empujones") or [] if ahora - t < 3600]
                # la primera pasada en que se le ve parado solo lo apunta: puede estar arrancando
                if not simulacro and not espera and c in tienen and all(vivo_fn(int(prop["prestamistas"][k]["puerto"])) for k in prop["coordinador"]["con"]):
                    if not est.get("parado_desde"):
                        est["parado_desde"] = ahora; estado_f.write_text(json.dumps(est, indent=1))
                    elif ahora - max([est["parado_desde"]] + emp) >= ESPERA_EMPUJON_S and len(emp) < EMPUJONES_HORA:
                        accion, empujon = "renovar", True
                        est["empujones"] = emp + [ahora]
    else:
        accion = "retirar" if pub.get("activo") else "nada"
    linea = {"hora": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(ahora)), "simulacro": simulacro, "accion": accion, **({"empujon": True} if empujon else {}),
             "memoria_gb": p["memoria_total_gb"], "necesita_gb": p["necesita_gb"],
             "coordinador": (prop.get("coordinador") or {}).get("clave", "")[:16] or None,
             "prestamistas": sorted(k[:16] for k in prop["prestamistas"]), "caidos": sorted(k[:16] for k in caidos),
             **({"usa": [k[:16] for k in prop["coordinador"]["con"]]} if (prop.get("coordinador") or {}).get("con") else {}),
             "nota": p["nota"], **({"reserva": reserva[:16]} if reserva else {}),
             **({"salen": sorted(k[:16] for k in sale)} if sale else {}),
             **({"espera_descarga": {k[:16]: v for k, v in espera.items()}} if espera else {}),
             **({"tienen_modelo": sorted(k[:16] for k in enteros)} if enteros else {}),
             **({"por_trozos": True} if (prop.get("coordinador") or {}).get("por_trozos") else {})}
    if nuevos and not simulacro:
        est["completos"] = {mod: sorted(enteros)}
        if accion == "igual":
            estado_f.write_text(json.dumps(est, indent=1))
    if not simulacro and accion != "igual":
        if accion in ("publicar", "renovar"):
            publicar_fn(prop)
            est["publicado"] = {"activo": True, "desde": pub.get("desde", ahora) if accion == "renovar" else ahora,
                                "coordinador": prop.get("coordinador"), "prestamistas": prop["prestamistas"],
                                **({"lanzada": lanzada} if lanzada and not espera else {}),
                                # desde cuándo está cada uno: quien entra después tiene su propio plazo para conectarse
                                "entradas": {k: (pub.get("entradas") or {}).get(k, pub.get("desde", ahora)) if accion == "renovar"
                                             and k in (pub.get("prestamistas") or {}) else ahora for k in prop["prestamistas"]},
                                **({"reserva": prop.get("reserva") or {"clave": reserva}} if reserva else {})}
        elif accion == "retirar":
            publicar_fn({k: v for k, v in conf.items() if k not in ("prestamistas", "coordinador")} | {"activo": False, "prestamistas": {}})
            est["publicado"] = {"activo": False}
        est["caidos"] = caidos
        estado_f.parent.mkdir(parents=True, exist_ok=True)
        tmp = estado_f.with_suffix(".tmp"); tmp.write_text(json.dumps(est, indent=1)); tmp.replace(estado_f)
        if accion == "publicar":
            avisar_fn("NINT: empieza el modelo partido", f"{conf.get('modelo', {}).get('nombre')}: coordinador "
                      f"{linea['coordinador']}, {len(linea['prestamistas'])} prestamistas, {linea['memoria_gb']} GB")
        elif accion == "retirar":
            avisar_fn("NINT: se para el modelo partido", p["nota"])
    registro_f.parent.mkdir(parents=True, exist_ok=True)
    with open(registro_f, "a", encoding="utf-8") as f:
        f.write(json.dumps(linea, ensure_ascii=False) + "\n")
    return linea


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("orden", choices=("publicar", "elegir", "vivos", "probar", "auto"))
    ap.add_argument("--de-verdad", action="store_true", help="con auto: publicar/retirar de verdad (sin esto, simulacro)")
    ap.add_argument("--conf", type=Path, default=CONF)
    ap.add_argument("--codigo", type=Path, default=Path("/opt/nint-nodo"), help="donde están nint_motor y nint_nodo")
    ap.add_argument("--llama", type=Path, help="llama-server")
    ap.add_argument("--pesos", type=Path, help="carpeta con sha256-<huella>")
    ap.add_argument("--modelo", type=Path, help="entrada de modelos.json del modelo (un objeto)")
    ap.add_argument("--casos", type=Path)
    ap.add_argument("--n", type=int, default=6)
    ap.add_argument("--ngl", type=int, default=99, help="capas que van a los trozos (el resto, en el servidor)")
    ap.add_argument("--umbral", type=float, default=1.2)
    ap.add_argument("--sin-entero", action="store_true", help="no comprobar con el modelo entero (si no cabe aquí)")
    ap.add_argument("--salida", type=Path)
    ap.add_argument("--buzon", type=Path, default=BUZON_PUBLICO, help="con elegir: carpeta publico/ del buzón")
    ap.add_argument("--horas", type=float, default=24, help="con elegir: registros de las últimas N horas")
    ap.add_argument("--propuesta", type=Path, default=PROPUESTA, help="con elegir: dónde dejar la propuesta")
    a = ap.parse_args()
    conf = json.loads(a.conf.read_text())
    if a.orden == "publicar" or (a.orden == "auto" and a.de_verdad):
        import fcntl
        cerrojo = open(AUTO_ESTADO.with_suffix(".lock"), "w")      # un solo proceso escribe presta.json a la vez
        fcntl.flock(cerrojo, fcntl.LOCK_EX)
    if a.orden == "publicar":
        try:
            conf["_atacante"] = json.loads(AUTO_ESTADO.read_text()).get("atacante") or {}
        except (OSError, ValueError):
            pass
        print(json.dumps(publicar(conf), indent=1, ensure_ascii=False)[:2000])
    elif a.orden == "elegir":
        prop = elegir(conf, declarados(a.buzon, a.horas, sueltas=NODOS_SSH))
        tmp = a.propuesta.with_suffix(".tmp"); tmp.write_text(json.dumps(prop, indent=1, ensure_ascii=False)); tmp.replace(a.propuesta)
        print(json.dumps(prop["_propuesta"], indent=1, ensure_ascii=False))
        print(f"propuesta en {a.propuesta} (NO publicada: revisarla, copiarla a {a.conf} y luego «publicar»)")
    elif a.orden == "auto":
        print(json.dumps(auto(conf, simulacro=not a.de_verdad), ensure_ascii=False))
    elif a.orden == "vivos":
        for pub, p in vivos(conf):
            print(pub[:8], p["puerto"])
    else:
        probar(a, conf)


if __name__ == "__main__":
    main()
