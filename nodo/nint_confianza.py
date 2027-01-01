"""Confianza ganada con el trabajo: a quién se revisa, quién revisa y cuándo basta (red.json "confianza"; apagada por defecto).

- Nodo sin confianza: se le revisa todo. La gana con VENTANA respuestas revisadas y como mucho MAX_MALAS malas entre las
  últimas VENTANA. Entonces se le revisa 1 de cada UNA_DE, elegida con el faro (al menos una por época). Si pasa de
  MAX_MALAS, vuelve a la revisión completa. Se mira la proporción y no una racha: a un nodo honesto también le
  rechazan alguna por error (medido el 24 dic: en torno al 2 %).
- Lo que no le toca revisar a un nodo de confianza espera a que se decidan las elegidas de su misma época (una o dos
  horas). Si dos o más de esas, y más de 1 de cada 10, salen malas, se revisa toda esa tanda antes de
  pagarla. A las ESPERA_MAX épocas sin decidirse, se paga si algún sorteado
  contestó alguna elegida, salvo que uno no haya aceptado alguna: entonces se revisa la tanda entera.
- La muestra solo vale si puede haber dos opiniones: con menos de dos dueños que puedan revisar un modelo, se revisa todo,
  sin que el autor pierda la confianza. Lo que sigue sin acuerdo a las CADUCA épocas se anula sin multa y sin contar
  para la confianza; lo que nadie contestó sigue abierto.
- Revisores sorteados: el faro ordena a los nodos que revisan, con probabilidad proporcional a su trabajo ya validado
  (repartirse en más claves no da más turnos), un nodo por dueño, nunca el del autor, y con preferencia los que tienen
  confianza y ANTIGUEDAD. Primero le toca a uno; se llama a otro si no hay acuerdo, en cuanto el sorteado se apaga, o si está
  encendido y pasan TURNO épocas sin respuesta (entonces no basta con que acepte uno solo). Solo deciden los sorteados.
- Encendido: esta época mandó una respuesta nueva o contestó algo que le tocaba. No vale con tener revisiones en los registros:
  las viejas siguen ahí mientras su respuesta esté pendiente (medido el 29 dic: salían 14 revisores y trabajaban de 4 a 8).
- Tope por revisor: nadie tiene más de HUECOS + vez y media las que contesta por época (como mucho HUECOS_MAX) sin contestar:
  algo más de lo que hizo, para que suba quien tiene sitio (medido el 29 dic: a los equipos les sobraba tiempo).
  Sin él, lo sorteado a equipos lentos esperaba y volvía a sortearse, y la cola crecía sin parar (medido el 29 dic con las
  épocas 269-280). Si no hay sitio, la respuesta espera sin revisor y se sortea con el faro de la época en que lo haya.
- Los huecos se dan por orden: PRIMERAS de los nodos sin confianza (una vuelta entre dueños), las elegidas de las tandas (deciden el
  pago de muchas), lo demás de los nodos de confianza, el resto de los que aún no la tienen (por turnos entre dueños), y al
  final lo que ya estaba pendiente al encender la regla, que así no retrasa lo nuevo (y solo a
  quien tenga sin contestar menos de HUECOS + la mitad de lo que contesta por época).
- Lo de antes se paga en cuanto tenga las revisiones que bastarían sin la regla, o si lo aceptan los sorteados. Nunca se multa ni
  se anula: si no, sigue pendiente.
- Solo se sortea si quienes tienen hueco suman al menos 1/QUORUM del peso de los que contestan; si no, la
  respuesta espera.
- Diálogos: solo cuentan las revisiones con la medida por partes (nint_sorteo, MEDIDA_DIALOGOS), así que se sortean entre
  quienes la usaron en las últimas ACTIVO épocas; si no hay ninguno, entre todos.
- Decisión: válida con más ACEPTADAS que RECHAZADAS (dos más, si el autor ya pasa de MAX_MALAS malas); mala con dos
  RECHAZADAS más que ACEPTADAS. Una DISPUTA llama a otro revisor.

El estado va en el manifiesto de la época, así que cualquier firmante lo recalcula:
{"nodos": {clave: {"v": "1101…" (últimas revisadas), "p": válidas acumuladas, "r": última época en que revisó, "a": época en que entró,
                   "m": última época en que revisó un diálogo con la medida que cuenta, "t": última época en que estuvo encendido,
                   "h": sorteadas que contesta por época (baja a la mitad cada época en que deja alguna), "d": las que tenía sin contestar}},
 "abiertas": {respuesta: [época en que entró, 1 si es la elegida de una tanda, 2 si es de un lote (se revisa, sin contar
              para la confianza), 4 si es de antes de la regla (igual), 3 si a su autor se le revisa todo o 0 si espera a su
              tanda, revisores sorteados (principio de su clave)]},
 "desde": época en que se encendió,
 "tandas": {"clave|época": [malas, buenas] de las elegidas de esa tanda, mientras quede algo abierto}}"""
import hashlib

VENTANA, MAX_MALAS = 100, 3
UNA_DE = 8           # con 4, las revisiones que hace hoy la red no alcanzan (medido el 29 dic: unas 45 por época)
ESPERA_MAX = 24
TURNO = 2            # épocas que se espera a un revisor encendido antes de sumar el siguiente (al apagado no se le espera)
ENTRADA = 4          # épocas que tarda en entrar del todo la espera a la tanda: al empezar se paga al llegar 4/4, luego 3/4, 2/4 y 1/4
ACTIVO = 24          # solo se sortea entre quienes revisaron algo en las últimas ACTIVO épocas
CADUCA = 168         # épocas (7 días) abierta sin acuerdo de los sorteados que contestaron: se anula, sin multa
ANTIGUEDAD = 168     # épocas (7 días) que lleva en la red un nodo antes de que le toque revisar a otros
CORTA = 16           # letras de la clave de un revisor que se guardan en el estado
HUECOS, HUECOS_MAX = 2, 60   # sorteadas sin contestar que puede tener un revisor: HUECOS + vez y media las que contesta por época
QUORUM = 2           # solo se sortea si quienes tienen hueco suman 1/QUORUM del peso de los que contestan
MULTAS = {1: UNA_DE, 3: 2}   # veces el pago: elegidas de una tanda; nodos a los que se revisa todo
PRIMERAS = 8         # respuestas por época de nodos sin confianza que van delante de todo
AL_EMPEZAR = 2       # las que se supone que contesta quien aún no se ha medido
MIN_DUENOS = 3       # con menos dueños de confianza y antiguos, se sortea entre todos los activos


def _h(*partes) -> int:
    return int.from_bytes(hashlib.sha256("\x00".join(map(str, partes)).encode()).digest(), "big")


def de_confianza(e: dict | None) -> bool:
    v = (e or {}).get("v", "")
    return len(v) >= VENTANA and v.count("0") <= MAX_MALAS


def estado_inicial(nodos: dict, epoca: int = 0) -> dict:
    """Al encenderla, quien ya estaba en la muestra normal (5 %) empieza con confianza; quien estaba en completa, sin ella."""
    return {"nodos": {k: {"v": "" if d.get("prestado") else "1" * VENTANA, "p": 0 if d.get("prestado") else VENTANA, "r": 0, "m": 0, "t": 0,
                          "h": AL_EMPEZAR, "d": 0, "a": 0 if d.get("prestado") else -ANTIGUEDAD}
                      for k, d in sorted(nodos.items())}, "abiertas": {}, "tandas": {}, "desde": epoca}


def posibles(autor: str, capaces, estado: dict, epoca: int, dueno, ya=()) -> list:
    """Quienes pueden revisar ahora: activos, con ese modelo, ni del autor ni de un dueño ya sorteado."""
    nd, fuera = estado["nodos"], {dueno(autor)} | {dueno(k) for k in ya}
    return [k for k in sorted(capaces) if k in nd and k != autor and dueno(k) not in fuera
            and nd[k]["r"] and epoca - nd[k]["r"] <= ACTIVO]


def elegidas(nuevas: dict, faro: str, estado: dict, siempre=frozenset()) -> dict:
    """nuevas: respuesta -> autor; siempre: las que se revisan aunque el autor sea de confianza.
    -> respuesta -> 1 (elegida de su tanda), 0 (espera a su tanda) o 3 (se le revisa todo)."""
    out, de = {}, {}
    for rid, autor in nuevas.items():
        if rid in siempre or not de_confianza(estado["nodos"].get(autor)):
            out[rid] = 3
        else:
            de.setdefault(autor, []).append(rid)
    for rids in de.values():
        orden = sorted(rids, key=lambda r: _h("NINT-CONFIANZA-1", faro, r))
        for i, r in enumerate(orden):
            out[r] = int(i == 0 or _h("NINT-CONFIANZA-1", faro, r) % UNA_DE == 0)
    return out


def miden(capaces, estado: dict, epoca: int) -> set:
    """De esos nodos, los que revisan diálogos con la medida que cuenta; si ninguno, todos."""
    nd = estado["nodos"]
    return {k for k in capaces if k in nd and nd[k]["m"] and epoca - nd[k]["m"] <= ACTIVO} or set(capaces)


def otro_revisor(rid: str, faro: str, ya: list, autor: str, capaces, estado: dict, epoca: int, dueno, hueco=lambda k: True,
                 quorum: int = 1, relevo: bool = False):
    """El siguiente sorteado, con peso = trabajo validado, entre los encendidos que revisan, tienen hueco y no son del autor ni de un
    dueño ya sorteado. Todo con enteros: igual en todos los equipos. None si no queda nadie, o si los que tienen hueco suman
    menos de 1/quorum del peso de los que podrían y están contestando. relevo: es para sustituir a un apagado, solo vale un encendido."""
    nd = estado["nodos"]
    cand = posibles(autor, capaces, estado, epoca, dueno, ya)
    bastan = lambda ks: ks and len({dueno(k) for k in ks} | {dueno(k) for k in ya}) >= MIN_DUENOS
    fiables = [k for k in cand if de_confianza(nd[k]) and epoca - nd[k]["a"] >= ANTIGUEDAD]
    despiertos = [k for k in fiables if nd[k]["t"] == epoca]
    cand = despiertos if bastan(despiertos) else fiables if bastan(fiables) else [k for k in cand if nd[k]["t"] == epoca] or cand
    if relevo:
        cand = [k for k in cand if nd[k]["t"] == epoca]
    peso = lambda ks: sum(max(1, nd[k]["p"]) for k in ks)
    libres = [k for k in cand if hueco(k)]
    if not libres or peso(libres) * quorum < peso([k for k in cand if nd[k]["h"] or k in libres]):
        return None
    x = _h("NINT-REVISOR-1", faro, rid, len(ya)) % peso(libres)
    for k in libres:
        x -= max(1, nd[k]["p"])
        if x < 0:
            return k


def decidir(vs: list, ya: list, epoca: int, entro: int, sortear, apagado=lambda k: False, pide: int = 1) -> tuple:
    """ya: claves sorteadas hasta ahora; sortear(ya) da la siguiente (o None). El sorteo de cada una queda fijado cuando sale.
    -> ("valida" | "mala" | "pendiente", todas las sorteadas, quienes rechazan).
    "leve" (red.json "improbable_cruzado_no_opina"): rechazo de otra clase por una distancia que puede ser ruido del equipo. Quien
    lo da opinó, pero no decide, salvo que haya más sorteados con rechazo leve que con aceptación:
    entonces la respuesta sigue esperando (sin ningún rechazo fuerte nunca es "mala").
    apagado(clave): no se le espera. Si queda un sorteado encendido por contestar, hacen falta dos aceptaciones.
    pide: cuántas aceptaciones más que rechazos hacen falta."""
    voto, ya = {}, list(ya)
    for v in vs:
        k, x = v["clave_publica"], v.get("resultado")
        # el mismo nodo con dos resultados distintos a la vez: cuenta el peor
        voto[k] = max(voto.get(k, "A"), "L" if v.get("leve") else {"ACEPTADA": "A", "RECHAZADA": "Z"}.get(x, "D"))
    while True:
        si, leves = sum(voto.get(k) == "A" for k in ya), sum(voto.get(k) == "L" for k in ya)
        contra = [k for k in ya if voto.get(k) in (("Z", "L") if leves > si else ("Z",))]
        if si >= len(contra) + pide and (si > 1 or all(k in voto or apagado(k) for k in ya)):
            return "valida", ya, []
        if len(contra) >= si + 2 and "Z" in map(voto.get, contra):   # solo con leves no se anula: se llama a otro
            return "mala", ya, contra
        # uno; otro por cada TURNO épocas de espera; y otro por cada uno que opinó sin que baste o que se ha apagado
        if len(ya) >= 1 + max(0, epoca - entro) // TURNO + sum(k in voto or apagado(k) for k in ya):
            return "pendiente", ya, []
        k = sortear(ya)
        if k is None:
            return "pendiente", ya, []
        ya.append(k)


def liquidar(datos: dict, revisaron: set, previo: dict | None, nodos: dict, epoca: int, faro: str, dueno, lotes=frozenset(),
             dialogos=frozenset(), midieron=frozenset(), arrastradas=frozenset(), bastan=frozenset(), trabajaron=frozenset()) -> tuple:
    """datos: respuesta -> (autor, revisiones que cuentan, nodos que pueden correr su modelo, revisores de su misma clase).
    dialogos: respuestas que piden la medida de los diálogos; midieron: nodos que la usaron en revisiones de esta época.
    arrastradas: las que ya estaban pendientes en la época anterior; si el estado no las tiene abiertas, son de antes de la regla.
    bastan: de esas, las que con sus revisiones ya se pagarían sin la regla. trabajaron: autores de alguna respuesta nueva.
    -> (decisiones {respuesta: "valida" | "falta" | "anulada" | "pendiente"}, cómo se revisa {respuesta: 0-4},
        revisores {respuesta: [claves a las que les toca]}, estado nuevo)."""
    e = previo or estado_inicial(nodos, epoca)
    nd = {k: dict(e["nodos"].get(k) or {"v": "", "p": 0, "r": 0, "m": 0, "t": 0, "h": AL_EMPEZAR, "d": 0, "a": epoca}) for k in sorted(nodos)}
    est = {"nodos": nd}
    larga = {k[:CORTA]: k for k in nd}
    abiertas = {r: [x[0], x[1], [larga[k] for k in x[2] if k in larga]] for r, x in e["abiertas"].items() if r in datos}
    hechas = {r: {v["clave_publica"] for v in d[1]} for r, d in datos.items()}

    def sin_contestar(rs) -> dict:
        n = dict.fromkeys(nd, 0)
        for r in rs:
            for k in abiertas[r][2]:
                n[k] += k not in hechas[r]
        return n

    carga = sin_contestar(abiertas)
    for k, x in nd.items():
        if k in trabajaron or x["d"] > carga[k]:   # solo lo de esta época: en los registros siguen las revisiones viejas de lo pendiente
            x["t"] = epoca
        if k in revisaron and (x["t"] == epoca or not previo):
            x["r"] = epoca
        if k in midieron and (x["t"] == epoca or not previo):
            x["m"] = epoca
    datos = {r: (d[0], d[1], miden(d[2], est, epoca) if r in dialogos else d[2], d[3]) for r, d in datos.items()}
    for k, x in nd.items():
        x["h"] = max(x["d"] - carga[k], x["h"] // 2 if carga[k] else x["h"])   # solo baja si dejó alguna sin contestar
    tope = {k: min(HUECOS_MAX, HUECOS + x["h"] + x["h"] // 2) for k, x in nd.items()}
    cuenta = {t: list(x) for t, x in e["tandas"].items()}
    nuevas = {r: d[0] for r, d in datos.items() if r not in abiertas and r not in arrastradas}
    de_antes = sorted(r for r in datos if r not in abiertas and r in arrastradas)
    pocos, cuantos = set(), {}   # con menos de dos dueños que puedan revisarla
    for r, autor in nuevas.items():
        t = (autor, frozenset(datos[r][2]))
        if t not in cuantos:
            cuantos[t] = len({dueno(k) for k in posibles(autor, t[1], est, epoca, dueno)})
        if cuantos[t] < 2:
            pocos.add(r)
    for r, rev in elegidas(nuevas, faro, est, pocos | set(lotes)).items():
        abiertas[r] = [epoca, 2 if r in lotes else rev, []]
    tanda = lambda r: f"{datos[r][0]}|{abiertas[r][0]}"
    dec, revisores, ventana, fiable = {}, {}, {}, {k: de_confianza(x) for k, x in nd.items()}

    def revisar(r):
        autor, vs, capaces, misma = datos[r]
        ep, rev, ya = abiertas[r]

        def sortear(ya):
            libre = lambda k: carga[k] < (min(tope[k], HUECOS + nd[k]["h"] // 2) if rev == 4 else tope[k])
            k = otro_revisor(r, faro, ya, autor, capaces, est, epoca, dueno, libre, QUORUM,
                             any(k not in hechas[r] and nd[k]["t"] < epoca for k in ya))
            if k is not None and k not in hechas[r]:
                carga[k] += 1
            return k
        if rev == 4 and r in bastan:
            dec[r] = "valida"
            return
        d, ya, contra = decidir(vs, ya, epoca, ep, sortear, lambda k: nd[k]["t"] < epoca,
                                1 + (nd[autor]["v"].count("0") > MAX_MALAS))
        abiertas[r][2] = ya
        if rev == 4 and d != "valida":   # sin la regla solo seguiría pendiente
            d = "pendiente"
        elif d == "pendiente" and epoca - ep >= CADUCA and any(v["clave_publica"] in ya for v in vs):
            dec[r] = "anulada"
            return
        if d == "mala":   # multa solo si dos rechazos son de equipos de su misma clase; los lotes y lo de antes nunca se multan
            d = "falta" if rev in MULTAS and len(set(contra) & set(misma)) >= 2 else "anulada"
        dec[r] = d
        if d == "pendiente":
            if any(k not in hechas[r] for k in ya):
                revisores[r] = [k for k in ya if k not in hechas[r]]
        elif rev in MULTAS:
            c = cuenta.setdefault(tanda(r), [0, 0])
            c[d == "valida"] += 1
            ventana.setdefault(autor, []).append((ep, r, "1" if d == "valida" else "0"))

    # huecos: primero las PRIMERAS de los nodos sin confianza (una vuelta entre dueños, la que más lleva esperando delante), luego
    # las elegidas de las tandas, lo demás de los nodos de confianza y el resto de los que aún no la tienen, por turnos entre dueños
    mias, ajenas = [], {}
    for r in sorted((r for r, x in abiertas.items() if x[1]), key=lambda r: (abiertas[r][1] != 1, abiertas[r][0], r)):
        if abiertas[r][1] == 1 or fiable[datos[r][0]]:
            mias.append(r)
        else:
            ajenas.setdefault(dueno(datos[r][0]), []).append(r)
    for rs in ajenas.values():
        rs.sort(key=lambda r: (not abiertas[r][2], abiertas[r][0], r))
    turnos = [r for _, _, r in sorted((i, abiertas[r][0], r) for rs in ajenas.values() for i, r in enumerate(rs))]
    for r in turnos[:PRIMERAS] + mias + turnos[PRIMERAS:]:
        revisar(r)
    for r in de_antes:   # como un lote: se revisa siempre, no se multa y no frena la tanda de esa época
        abiertas[r] = [epoca, 4, []]
        revisar(r)
        if dec[r] == "pendiente" and not abiertas[r][2]:
            del abiertas[r]
    # tandas con alguna elegida sin decidir a la que un sorteado ya dijo que no
    dudosas = {tanda(r) for r, x in abiertas.items() if x[1] == 1 and dec[r] == "pendiente"
               and any(v["clave_publica"] in x[2] and v.get("resultado") != "ACEPTADA" for v in datos[r][1])}
    # tandas de las que algún sorteado contestó alguna elegida: sin eso no se pagan, por mucho que esperen
    vistas = set(cuenta) | {tanda(r) for r, x in abiertas.items() if x[1] == 1 and hechas[r] & set(x[2])}
    for k, xs in ventana.items():
        nd[k]["v"] = (nd[k]["v"] + "".join(b for _, _, b in sorted(xs)))[-VENTANA:]
    # las primeras épocas, parte de lo que espera a su tanda se paga al llegar: si no, la red pasaría un par de horas sin cobrar
    al_llegar = lambda r: abiertas[r][0] == epoca and _h("NINT-ENTRADA-1", faro, r) % ENTRADA >= epoca - e["desde"]
    quedan = {tanda(r) for r, x in abiertas.items() if x[1] == 1 and dec[r] == "pendiente"}
    for r in sorted(r for r, x in abiertas.items() if not x[1]):
        malas, buenas = cuenta.get(tanda(r), (0, 0))
        vencida = epoca - abiertas[r][0] >= ESPERA_MAX and tanda(r) in vistas
        if (malas >= 2 and malas * 10 > malas + buenas) or (fiable[datos[r][0]] and not de_confianza(nd[datos[r][0]])) \
                or (vencida and tanda(r) in dudosas):
            abiertas[r][1] = 3   # la tanda salió mal o hay dudas: se revisa entera y se paga cada una según su revisión
            dec[r] = "pendiente"
        elif tanda(r) not in quedan or vencida or al_llegar(r):
            dec[r] = "valida"
        else:
            dec[r] = "pendiente"
    for r, d in dec.items():
        if d == "valida":
            nd[datos[r][0]]["p"] += 1
    siguen = {r: [x[0], x[1], [k[:CORTA] for k in x[2]]] for r, x in sorted(abiertas.items()) if dec[r] == "pendiente"}
    for k, n in sin_contestar(siguen).items():
        nd[k]["d"] = n
    vivas = {f"{datos[r][0]}|{x[0]}" for r, x in siguen.items()}
    nuevo = {"nodos": nd, "abiertas": siguen, "tandas": {t: x for t, x in sorted(cuenta.items()) if t in vivas},
             "desde": e["desde"]}
    return dec, {r: abiertas[r][1] if r in abiertas else 4 for r in datos}, revisores, nuevo
