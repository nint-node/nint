"""Confianza ganada con el trabajo: a quién se revisa, quién revisa y cuándo basta (red.json "confianza"; apagada por defecto).

- Nodo sin confianza: se le revisa todo. La gana con VENTANA respuestas revisadas y como mucho MAX_MALAS malas entre las
  últimas VENTANA. Entonces se le revisa 1 de cada UNA_DE, elegida con el faro (al menos una por época). Si pasa de
  MAX_MALAS, vuelve a la revisión completa. Se mira la proporción y no una racha: a un nodo honesto también le
  rechazan alguna por error (medido el 24 dic: en torno al 2 %).
- Lo que no le toca revisar a un nodo de confianza espera a que se decidan las elegidas de su misma época (una o dos
  horas). Si dos o más de esas, y más de 1 de cada 10, salen malas, se revisa toda esa tanda antes de
  pagarla. A las ESPERA_MAX épocas sin decidirse, se paga, salvo que
  un sorteado no haya aceptado alguna de las elegidas: entonces se revisa la tanda entera.
- La muestra solo vale si puede haber dos opiniones: con menos de dos dueños que puedan revisar un modelo, se revisa todo,
  sin que el autor pierda la confianza. Lo que sigue sin acuerdo a las CADUCA épocas se anula sin multa y sin contar
  para la confianza; lo que nadie contestó sigue abierto.
- Revisores sorteados: el faro ordena a los nodos que revisan, con probabilidad proporcional a su trabajo ya validado
  (repartirse en más claves no da más turnos), un nodo por dueño, nunca el del autor, y con preferencia los que tienen
  confianza y ANTIGUEDAD. Primero le toca a uno; solo se llama a otro si no hay acuerdo o si pasan TURNO épocas sin
  respuesta. Solo deciden las revisiones de los sorteados.
- Diálogos: solo cuentan las revisiones con la medida por partes (nint_sorteo, MEDIDA_DIALOGOS), así que se sortean entre
  quienes la usaron en las últimas ACTIVO épocas; si no hay ninguno, entre todos.
- Decisión: válida con más ACEPTADAS que RECHAZADAS; mala con dos RECHAZADAS más que ACEPTADAS. Una DISPUTA llama a otro revisor.

El estado va en el manifiesto de la época, así que cualquier firmante lo recalcula:
{"nodos": {clave: {"v": "1101…" (últimas revisadas), "p": válidas acumuladas, "r": última época en que revisó, "a": época en que entró,
                   "m": última época en que revisó un diálogo con la medida que cuenta}},
 "abiertas": {respuesta: [época en que entró, 1 si se revisa, 2 si es de un lote (se revisa, sin contar para la
              confianza) o 0 si espera a su tanda, revisores sorteados (principio de su clave)]},
 "faros": {época: su faro}, de las épocas con algo abierto,
 "tandas": {"clave|época": [malas, buenas] de las elegidas de esa tanda, mientras quede algo abierto}}"""
import hashlib

VENTANA, MAX_MALAS = 100, 3
UNA_DE = 4
ESPERA_MAX = 24
TURNO = 2            # épocas que se espera a un revisor antes de sumar el siguiente
ACTIVO = 24          # solo se sortea entre quienes revisaron algo en las últimas ACTIVO épocas
CADUCA = 168         # épocas (7 días) abierta sin acuerdo de los sorteados que contestaron: se anula, sin multa
ANTIGUEDAD = 168     # épocas (7 días) que lleva en la red un nodo antes de que le toque revisar a otros
CORTA = 16           # letras de la clave de un revisor que se guardan en el estado
MIN_DUENOS = 3       # con menos dueños de confianza y antiguos, se sortea entre todos los activos


def _h(*partes) -> int:
    return int.from_bytes(hashlib.sha256("\x00".join(map(str, partes)).encode()).digest(), "big")


def de_confianza(e: dict | None) -> bool:
    v = (e or {}).get("v", "")
    return len(v) >= VENTANA and v.count("0") <= MAX_MALAS


def estado_inicial(nodos: dict) -> dict:
    """Al encenderla, quien ya estaba en la muestra normal (5 %) empieza con confianza; quien estaba en completa, sin ella."""
    return {"nodos": {k: {"v": "" if d.get("prestado") else "1" * VENTANA, "p": 0 if d.get("prestado") else VENTANA, "r": 0, "m": 0,
                          "a": 0 if d.get("prestado") else -ANTIGUEDAD}
                      for k, d in sorted(nodos.items())}, "abiertas": {}, "faros": {}, "tandas": {}}


def posibles(autor: str, capaces, estado: dict, epoca: int, dueno, ya=()) -> list:
    """Quienes pueden revisar ahora: activos, con ese modelo, ni del autor ni de un dueño ya sorteado."""
    nd, fuera = estado["nodos"], {dueno(autor)} | {dueno(k) for k in ya}
    return [k for k in sorted(capaces) if k in nd and k != autor and dueno(k) not in fuera
            and nd[k]["r"] and epoca - nd[k]["r"] <= ACTIVO]


def elegidas(nuevas: dict, faro: str, estado: dict, siempre=frozenset()) -> dict:
    """nuevas: respuesta -> autor; siempre: las que se revisan aunque el autor sea de confianza. -> respuesta -> 1 (se revisa) o 0 (espera a su tanda)."""
    out, de = {}, {}
    for rid, autor in nuevas.items():
        if rid in siempre or not de_confianza(estado["nodos"].get(autor)):
            out[rid] = 1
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


def otro_revisor(rid: str, faro: str, ya: list, autor: str, capaces, estado: dict, epoca: int, dueno):
    """El siguiente sorteado, con peso = trabajo validado, entre quienes revisan ahora y no son del autor ni de un dueño
    ya sorteado. Todo con enteros: igual en todos los equipos. None si no queda nadie."""
    nd = estado["nodos"]
    cand = posibles(autor, capaces, estado, epoca, dueno, ya)
    fiables = [k for k in cand if de_confianza(nd[k]) and epoca - nd[k]["a"] >= ANTIGUEDAD]
    if len({dueno(k) for k in fiables} | {dueno(k) for k in ya}) >= MIN_DUENOS and fiables:
        cand = fiables
    if not cand:
        return None
    x = _h("NINT-REVISOR-1", faro, rid, len(ya)) % sum(max(1, nd[k]["p"]) for k in cand)
    for k in cand:
        x -= max(1, nd[k]["p"])
        if x < 0:
            return k


def decidir(vs: list, ya: list, epoca: int, entro: int, sortear, minimo: int = 1) -> tuple:
    """ya: claves sorteadas hasta ahora; sortear(ya) da la siguiente (o None). El sorteo de cada una queda fijado cuando sale.
    -> ("valida" | "mala" | "pendiente", todas las sorteadas, quienes rechazan).
    "leve" (red.json "improbable_cruzado_no_opina"): rechazo de otra clase por una distancia que puede ser ruido del equipo. Quien
    lo da opinó, pero no decide, salvo que haya más sorteados con rechazo leve que con aceptación:
    entonces la respuesta sigue esperando (sin ningún rechazo fuerte nunca es "mala")."""
    # minimo: cuántos dueños tienen que aceptarla (2 en las partidas con la caja); se sortea a esos desde el principio
    voto, ya = {}, list(ya)
    for v in vs:
        k, x = v["clave_publica"], v.get("resultado")
        # el mismo nodo con dos resultados distintos a la vez: cuenta el peor
        voto[k] = max(voto.get(k, "A"), "L" if v.get("leve") else {"ACEPTADA": "A", "RECHAZADA": "Z"}.get(x, "D"))
    while True:
        si, leves = sum(voto.get(k) == "A" for k in ya), sum(voto.get(k) == "L" for k in ya)
        contra = [k for k in ya if voto.get(k) in (("Z", "L") if leves > si else ("Z",))]
        if si > len(contra) and si >= minimo:
            return "valida", ya, []
        if len(contra) >= si + 2 and "Z" in map(voto.get, contra):   # solo con leves no se anula: se llama a otro
            return "mala", ya, contra
        # uno; otro por cada TURNO épocas de espera; y otro por cada uno que opinó sin que baste
        if len(ya) >= minimo + max(0, epoca - entro) // TURNO + max(0, sum(k in voto for k in ya) - minimo + 1):
            return "pendiente", ya, []
        k = sortear(ya)
        if k is None:
            return "pendiente", ya, []
        ya.append(k)


def liquidar(datos: dict, revisaron: set, previo: dict | None, nodos: dict, epoca: int, faro: str, dueno, lotes=frozenset(),
             dialogos=frozenset(), midieron=frozenset(), dobles=frozenset()) -> tuple:
    """datos: respuesta -> (autor, revisiones que cuentan, nodos que pueden correr su modelo, revisores de su misma clase).
    dobles: las que necesitan que las acepten dos dueños (partidas con la caja).
    dialogos: respuestas que piden la medida de los diálogos; midieron: nodos que la usaron en revisiones de esta época.
    -> (decisiones {respuesta: "valida" | "falta" | "anulada" | "pendiente"}, en revisión {respuesta: bool},
        revisores {respuesta: [claves a las que les toca]}, estado nuevo)."""
    e = previo or estado_inicial(nodos)
    nd = {k: dict(e["nodos"].get(k) or {"v": "", "p": 0, "r": 0, "m": 0, "a": epoca}) for k in sorted(nodos)}
    for k in revisaron:
        if k in nd:
            nd[k]["r"] = epoca
            if k in midieron:
                nd[k]["m"] = epoca
    est = {"nodos": nd}
    datos = {r: (d[0], d[1], miden(d[2], est, epoca) if r in dialogos else d[2], d[3]) for r, d in datos.items()}
    larga = {k[:CORTA]: k for k in nd}
    abiertas = {r: [x[0], e["faros"][str(x[0])], x[1], [larga[k] for k in x[2] if k in larga]]
                for r, x in e["abiertas"].items() if r in datos}
    cuenta = {t: list(x) for t, x in e["tandas"].items()}
    nuevas = {r: d[0] for r, d in datos.items() if r not in abiertas}
    pocos, cuantos = set(), {}   # con menos de dos dueños que puedan revisarla
    for r, autor in nuevas.items():
        t = (autor, frozenset(datos[r][2]))
        if t not in cuantos:
            cuantos[t] = len({dueno(k) for k in posibles(autor, t[1], est, epoca, dueno)})
        if cuantos[t] < 2:
            pocos.add(r)
    for r, rev in elegidas(nuevas, faro, est, pocos | set(lotes)).items():
        abiertas[r] = [epoca, faro, 2 if r in lotes else rev, []]
    tanda = lambda r: f"{datos[r][0]}|{abiertas[r][0]}"
    dec, revisores, ventana, fiable = {}, {}, {}, {k: de_confianza(x) for k, x in nd.items()}

    def revisar(r):
        autor, vs, capaces, misma = datos[r]
        ep, fr, rev, ya = abiertas[r]
        d, ya, contra = decidir(vs, ya, epoca, ep, lambda ya: otro_revisor(r, fr, ya, autor, capaces, est, epoca, dueno),
                                2 if r in dobles else 1)
        abiertas[r][3] = ya
        if d == "pendiente" and epoca - ep >= CADUCA and any(v["clave_publica"] in ya for v in vs) and not (
                r in dobles and all(v.get("resultado") == "ACEPTADA" for v in vs)):   # aceptada por uno: espera al segundo, no se pierde
            dec[r] = "anulada"
            return
        if d == "mala":   # multa solo si dos rechazos son de equipos de su misma clase; los lotes nunca se multan
            d = "falta" if rev != 2 and len(set(contra) & set(misma)) >= 2 else "anulada"
        dec[r] = d
        if d == "pendiente":
            hechas = {v["clave_publica"] for v in vs}
            if any(k not in hechas for k in ya):
                revisores[r] = [k for k in ya if k not in hechas]
        elif rev != 2:
            c = cuenta.setdefault(tanda(r), [0, 0])
            c[d == "valida"] += 1
            ventana.setdefault(autor, []).append((ep, r, "1" if d == "valida" else "0"))

    for r in sorted(abiertas):
        if abiertas[r][2]:
            revisar(r)
    # tandas con alguna elegida sin decidir a la que un sorteado ya dijo que no
    dudosas = {tanda(r) for r, x in abiertas.items() if x[2] == 1 and dec[r] == "pendiente"
               and any(v["clave_publica"] in x[3] and v.get("resultado") != "ACEPTADA" for v in datos[r][1])}
    for k, xs in ventana.items():
        nd[k]["v"] = (nd[k]["v"] + "".join(b for _, _, b in sorted(xs)))[-VENTANA:]
    quedan = {tanda(r) for r, x in abiertas.items() if x[2] == 1 and dec[r] == "pendiente"}
    for r in sorted(r for r, x in abiertas.items() if not x[2]):
        malas, buenas = cuenta.get(tanda(r), (0, 0))
        vencida = epoca - abiertas[r][0] >= ESPERA_MAX
        if (malas >= 2 and malas * 10 > malas + buenas) or (fiable[datos[r][0]] and not de_confianza(nd[datos[r][0]])) \
                or (vencida and tanda(r) in dudosas):
            abiertas[r][2] = 1   # la tanda salió mal o hay dudas: se revisa entera y se paga cada una según su revisión
            dec[r] = "pendiente"
        elif tanda(r) not in quedan or vencida:
            dec[r] = "valida"
        else:
            dec[r] = "pendiente"
    for r, d in dec.items():
        if d == "valida":
            nd[datos[r][0]]["p"] += 1
    siguen = {r: [x[0], x[2], [k[:CORTA] for k in x[3]]] for r, x in sorted(abiertas.items()) if dec[r] == "pendiente"}
    faros = {str(x[0]): x[1] for r, x in sorted(abiertas.items()) if r in siguen}
    vivas = {f"{datos[r][0]}|{x[0]}" for r, x in siguen.items()}
    nuevo = {"nodos": nd, "abiertas": siguen, "faros": faros, "tandas": {t: x for t, x in sorted(cuenta.items()) if t in vivas}}
    return dec, {r: bool(x[2]) for r, x in abiertas.items()}, revisores, nuevo
