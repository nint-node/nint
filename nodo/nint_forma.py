"""Forma de las filas firmadas (respuestas, revisiones y papeles de préstamo) que recibe la red.

La firma dice de quién es una fila, no que esté bien escrita. Aquí se mira solo el tipo de cada campo: quien recibe las
filas y quien cierra la época dejan fuera la que no tenga la forma de siempre y siguen con las demás. No juzga el
contenido ni rechaza campos nuevos, y todas las filas de las épocas 1 a 193 de nint-1 la cumplen."""
import math

TEXTO, NUMERO, SI_NO, FICHA = (str,), (int, float), (bool,), (dict,)
OBLIGATORIOS = {
    "respuesta": ("clave_publica", "modelo", "prompt", "respuesta", "hora", "clase_hw", "tokens"),
    "verificacion": ("clave_publica", "modelo", "respuesta_sha256", "resultado", "hora", "clase_hw", "motivos"),
    "prestamo": ("clave_publica", "coordinador", "pesos_sha256", "red", "desde", "hasta"),
    "asignacion_presta": ("coordinador", "pesos_sha256", "red", "desde", "hasta", "memorias"),
}
CAMPOS = {   # si un campo opcional viene, tiene este tipo (o null)
    **dict.fromkeys(("clave_publica", "modelo", "prompt", "respuesta", "hora", "clase_hw", "firma", "nodo", "marcador", "regla",
                     "caso_id", "caso_tipo", "caso_modo", "idioma", "linea_roja", "veredicto", "ollama", "motor", "motor_huella",
                     "pesos_sha256", "plantilla_sha256", "politica_sha256", "sistema_sha256", "registro_sha256", "texto_sha256",
                     "respuesta_sha256", "resultado", "de_nodo", "de_clase_hw", "propio_veredicto", "siguiente", "coordinador",
                     "red"), TEXTO),
    **dict.fromkeys(("ram_gb", "disco_gb", "segundos", "p_tokens", "vuelta", "v", "epoca_generador", "max_gap", "max_gap_visible",
                     "fuera", "sobre", "pasos", "pasos_pensamiento", "umbral", "sin_encaje", "medida_dialogos", "fin_tolerado", "suma", "distintas",
                     "sin_medir", "medida_azar", "decisiva",
                     "desde", "hasta", "memoria_gb", "memoria_coordinador_gb"), NUMERO),
    **dict.fromkeys(("partido", "repite_igual", "firma_ok", "misma_clase", "termina_ok", "tokens_ok", "veredicto_ok"), SI_NO),
    **dict.fromkeys(("lote", "gen", "azar", "opciones", "descarga", "presta", "pensamiento", "papeles", "memorias"), FICHA),
    **dict.fromkeys(("tokens", "turnos", "motivos", "turnos_medida", "partes_sha256"), (list,)),
}
MAX_NUMERO, MAX_HONDO = 2 ** 53, 12


def _es(v, tipos) -> bool:
    return isinstance(v, tipos) and (tipos is SI_NO or not isinstance(v, bool))


def _sano(v, hondo: int = 0) -> bool:
    """Nada que dé error al volver a escribirlo o al hacer cuentas: números desmedidos, texto que no es UTF-8, cajas
    dentro de cajas sin fin."""
    if hondo > MAX_HONDO:
        return False
    if isinstance(v, str):
        try:
            v.encode("utf-8")
        except UnicodeEncodeError:
            return False
        return True
    if isinstance(v, dict):
        return all(isinstance(k, str) and _sano(k) and _sano(x, hondo + 1) for k, x in v.items())
    if isinstance(v, list):
        return all(_sano(x, hondo + 1) for x in v)
    if isinstance(v, float) and not math.isfinite(v):
        return False
    return v is None or isinstance(v, bool) or (isinstance(v, (int, float)) and abs(v) <= MAX_NUMERO)


def _tokens(v) -> bool:
    return isinstance(v, list) and all(isinstance(t, str) for t in v)


def bien_formada(r) -> bool:
    """La fila tiene la forma que esperan la época y los nodos. De un tipo que aquí no se conoce solo se mira lo general."""
    if not isinstance(r, dict) or not isinstance(r.get("tipo"), str) or not _sano(r):
        return False
    if any(r.get(c) is None for c in OBLIGATORIOS.get(r["tipo"], ())):
        return False
    if r["tipo"] not in OBLIGATORIOS:
        return True
    if any(r.get(c) is not None and not _es(r[c], t) for c, t in CAMPOS.items()):
        return False
    if not _tokens(r.get("tokens") or []) or not _tokens(r.get("motivos") or []):
        return False
    lote = r.get("lote")
    if lote is not None and not (_es(lote.get("id"), TEXTO) and type(lote.get("k")) is int):
        return False
    gen = r.get("gen")
    if gen is not None and not all(type(x) is int if c != "version" else isinstance(x, str) for c, x in gen.items()):
        return False
    return all(isinstance(t, dict) and _tokens(t.get("tokens")) and all(isinstance(t.get(c), str) for c in ("rol", "prompt", "texto"))
               for t in r.get("turnos") or [])
