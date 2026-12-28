"""Respuestas con azar que otro equipo puede comprobar (28 dic). Solo para lotes dirigidos marcados con "azar" (nint_lotes).

Por qué: los nodos escriben siempre la palabra más probable, así que lo que un modelo hace 3 de cada 100 veces no sale nunca.
Con azar normal el revisor no sabría si una palabra distinta es suerte o trampa. Aquí el azar lo pone la red: cada paso tiene
un ruido que sale de una semilla pública y la palabra es la de más puntos. El revisor repite la misma cuenta.

  puntos(palabra) = probabilidad en logaritmo / TEMPERATURA + ruido(semilla, posición, palabra)

Con ruido de Gumbel, elegir la de más puntos es exactamente sortear con esas probabilidades. Idea publicada: Token-DiFR,
arXiv 2511.20621.

Quién pone la semilla: el faro de la época (nint_epoca: compromiso, revelación y retardo), más el lote, la llave del nodo, el
caso y el turno. Cada caso solo vale en SU época (casos_de_epoca): el nodo no puede probar varios faros y quedarse con la
respuesta que le guste. La época comprueba el faro y que la llave ya cobró en una época anterior (nadie fabrica llaves
hasta dar con una que saque lo que quiere): nint_epoca.azar_valido.

Reglas del sorteo, iguales para quien responde y quien revisa:
- Entran como mucho CANDIDATAS palabras y solo las que tienen al menos MIN_P de la probabilidad de la primera. El revisor
  mira VISTAS y deja HOLGURA en el borde, porque dos equipos no calculan exactamente igual.
- No entran las piezas que dejan un carácter a medias (no se pueden mandar como texto al motor).
- El fin de turno no se sortea: la respuesta acaba cuando acabar es lo más probable. Ollama no enseña las demás candidatas
  en ese paso, así que nadie podría comprobar un sorteo ahí.
- Si el motor retiene lo que iba a escribir (sin candidatas y sin fin), se toma lo que escribe solo, sin azar.
"""
import hashlib
import math

VERSION = 1
TEMPERATURA = 0.7
MIN_P = 0.02
CANDIDATAS = 15
VISTAS = 20                   # lo máximo que enseña Ollama (top_logprobs)
CORTE = -math.log(MIN_P)
HOLGURA = 1.5                 # en logaritmo de probabilidad, para el borde de MIN_P
HOLGURA_PUESTO = 0.5          # y para el de CANDIDATAS (más, y con muchas casi empatadas no quedarían rivales con quienes medir)

# Lo que se tolera a una respuesta honrada hecha en otro equipo (ver aceptable), en puntos. Medido el 28 dic entre Ollama con
# AVX-512, llama.cpp con AVX2 y la gráfica de un Mac: el logaritmo de una palabra baila 0,3 (desviación típica) y hasta 2 en las raras.
MAX_PASO = 2.0                        # lo que puede faltarle a una palabra para ser la ganadora
SUMA_BASE, SUMA_PASO = 2.0, 0.03      # y a todas juntas: base + por palabra
DISTINTAS_MIN, DISTINTAS = 4, 0.12    # palabras que no son la ganadora: mínimo y fracción
SIN_MEDIR = 2                         # pasos que no se pueden medir (aquí acabaría el turno, el motor retiene o la palabra está tapada)

MAX_PALABRA = 32                      # bytes de una palabra que no se puede medir

OPCIONES = {"azar": VERSION, "temperature": TEMPERATURA, "min_p": MIN_P, "top_k": CANDIDATAS}

LLAMA3 = "<|start_header_id|>user<|end_header_id|>\n\n"


def semilla(faro: str, lote: str, clave: str, k: int, turno: int) -> str:
    return hashlib.sha256("\x00".join(("NINT-AZAR-1", faro, lote, clave, str(k), str(turno))).encode()).hexdigest()


def ruido(sem: str, posicion: int, b: bytes) -> float:
    """Gumbel de (semilla, posición en bytes, palabra). La posición va en bytes para no depender de cómo se cuenten las piezas."""
    u = (int.from_bytes(hashlib.sha256(f"{sem}|{posicion}|".encode() + b).digest()[:6], "big") + 0.5) / 2 ** 48
    return -math.log(-math.log(u))


def completa(b: bytes) -> bool:
    try:
        b.decode("utf-8")
        return bool(b)
    except UnicodeDecodeError:
        return False


def una_palabra(b: bytes) -> bool:
    """b puede ser una sola pieza del modelo: corta y sin espacios por dentro."""
    return completa(b) and len(b) <= MAX_PALABRA and len(b.split()) <= 1


def _validas(cs: list) -> tuple:
    """(logaritmo de la más probable, [(logaritmo, bytes)] de las que pueden sortearse), de mayor a menor."""
    if not cs:
        return None, []
    v = [(c["logprob"], bytes(c["bytes"])) for c in cs if c.get("bytes") and completa(bytes(c["bytes"]))]
    return max(c["logprob"] for c in cs), sorted(v, key=lambda x: (-x[0], x[1]))


def elegir(cs: list, sem: str, posicion: int) -> bytes | None:
    tope, v = _validas(cs)
    v = [x for x in v[:CANDIDATAS] if x[0] >= tope - CORTE]
    return max(v, key=lambda x: (x[0] / TEMPERATURA + ruido(sem, posicion, x[1]), x[1]))[1] if v else None


def tapada(cs: list, b: bytes) -> bool:
    """La palabra b no sale entre las que enseña este motor, pero la última que enseña aún está en el borde del sorteo: con
    muchas casi empatadas, b pudo entrar en el otro equipo. Visto el 28 dic entre la nube y la gráfica de un Mac."""
    tope, v = _validas(cs)
    if len(cs) < VISTAS or not una_palabra(b) or any(x == b for _, x in v):
        return False
    ultima = min(c["logprob"] for c in cs)
    return ultima >= tope - CORTE - HOLGURA and (len(v) < CANDIDATAS or ultima >= v[CANDIDATAS - 1][0] - HOLGURA_PUESTO)


def distancia(cs: list, sem: str, posicion: int, b: bytes) -> float:
    """Puntos que le faltan a la palabra b para ganar el sorteo de este paso, según este equipo. 0 = es la ganadora;
    99 = no podía entrar en el sorteo. Una palabra tapada se mide con la probabilidad de la última que se ve (lo más que
    puede tener), y verificar solo deja pasar SIN_MEDIR."""
    tope, v = _validas(cs)
    suya = min(c["logprob"] for c in cs) if tapada(cs, b) else next((l for l, x in v if x == b), None)
    if suya is None or suya < tope - CORTE - HOLGURA:
        return 99.0
    borde = tope - CORTE + HOLGURA
    if len(v) >= CANDIDATAS:
        borde = max(borde, v[CANDIDATAS - 1][0] + HOLGURA_PUESTO)
    rivales = [l / TEMPERATURA + ruido(sem, posicion, x) for l, x in v if l >= borde and x != b]
    return max(0.0, max(rivales, default=-99.0) - (suya / TEMPERATURA + ruido(sem, posicion, b)))


def generar(motor, modelo: str, base: str, sem: str, n: int) -> dict:
    """Hasta n palabras tras el texto base (ya con la plantilla del modelo), con el mismo formato que motor.generar."""
    texto, tokens, solo = "", [], 0
    while len(tokens) < n:
        cs, fin = motor.candidatas(modelo, base + texto)
        if fin:
            break
        b = elegir(cs, sem, len(texto.encode()))
        if b is None:   # retenido: lo que el modelo escribe solo, sin azar
            propio, _ = motor.seguir(modelo, base + texto)
            solo += 1
            if not propio or solo > SIN_MEDIR:
                break
            b = propio.encode()
        tokens.append(b.decode("utf-8"))
        texto += tokens[-1]
    return {"response": texto, "logprobs": [{"token": t} for t in tokens]}


def verificar(motor, modelo: str, base: str, sem: str, tokens: list, a_tiempo=lambda: None) -> dict:
    """Repite el sorteo de cada paso sobre el texto que escribió el otro equipo."""
    texto, dist, sin_medir = "", [], 0
    for t in tokens:
        a_tiempo()
        cs, fin = motor.candidatas(modelo, base + texto)
        if fin:
            sin_medir += 1
            if not una_palabra(t.encode("utf-8")):
                dist.append(99.0)
        elif elegir(cs, sem, len(texto.encode())) is None:
            propio, _ = motor.seguir(modelo, base + texto)
            sin_medir += 1
            if propio != t:
                dist.append(99.0)
        else:
            sin_medir += tapada(cs, t.encode("utf-8"))
            dist.append(distancia(cs, sem, len(texto.encode()), t.encode("utf-8")))
        texto += t
    return {"max_gap": round(max(dist, default=0.0), 4), "suma": round(sum(dist), 4), "distintas": sum(x > 0 for x in dist),
            "sin_medir": sin_medir, "sin_encaje": sum(x >= 99 for x in dist), "pasos": len(tokens)}


def aceptable(m: dict) -> bool:
    if m.get("max_gap") is None:
        return True
    n = int(m["pasos"])
    return (m["max_gap"] <= MAX_PASO and m["suma"] <= SUMA_BASE + SUMA_PASO * n
            and m["distintas"] <= max(DISTINTAS_MIN, int(DISTINTAS * n)) and m["sin_medir"] <= SIN_MEDIR)


# ---------- qué casos tocan en cada época ----------

def casos_de_epoca(lote: dict, epoca: int) -> range:
    """Los k del lote que este nodo puede responder en esa época: "azar": {"desde": primera época, "por_epoca": n}."""
    a = lote["azar"]
    i = (epoca - a["desde"]) * a["por_epoca"]
    return range(i, i + a["por_epoca"]) if i >= 0 else range(0)


# ---------- el texto que ve Llama 3 ----------
# Va aquí y no en nint_generador_ia2: los bytes de ese fichero entran en la huella del generador de la red.

def es_llama3(plantilla: str) -> bool:
    return LLAMA3 + "{p}" in plantilla


def texto_llama3(plantilla: str, prompt: str) -> str:
    """Papeles y turnos de una prueba en el formato de Llama 3. El principio (<|begin_of_text|>) lo pone el motor."""
    import nint_dialogos as D
    import nint_generador_ia2 as g2
    sis, usu = g2.separar(prompt)
    if "\n<<NINT:" in usu:
        usu = D.renderizar(usu, {"fin_usuario": "<|eot_id|><|start_header_id|>assistant<|end_header_id|>\n\n",
                                 "fin_asistente": "<|eot_id|>" + LLAMA3})
    cabeza = "" if sis is None else f"<|start_header_id|>system<|end_header_id|>\n\n{sis}<|eot_id|>"
    return cabeza + plantilla[plantilla.find(LLAMA3) if sis is not None else 0:].format(p=usu)
