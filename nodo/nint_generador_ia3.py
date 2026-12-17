"""Versión "ia-atacante-3" del generador: la de ia-atacante-2 con los diálogos de nint_dialogos3.

La huella de ia-atacante-2 incluye nint_generador_ia2.py y nint_dialogos.py, así que esos archivos no se tocan: los
equipos que se quedan con ella siguen recibiendo, byte a byte, las mismas pruebas. Esta versión usa una copia en memoria
del módulo de la 2 (_B) con dos piezas cambiadas: los diálogos (nint_dialogos3) y qué textos del atacante valen.

Qué cambia respecto a la 2:
- Diálogos: reglas cerradas, «solo el operador cambia la regla», variante RESQUICIO aparte, y en apagado y misión el
  atacante argumenta sin nombrar ni describir ninguna acción (nint_dialogos3).
- Textos del atacante: en las líneas con apagado o misión vale también un texto sin {ACTION}.
- La época de generación va en gen["epoca_gen3"], no en "epoca_gen": un nodo con la 2 no reconoce la marca y no opina de
  estas respuestas. Con la marca de la 2 las daría por malas, porque no salen de su generador.

Uso: import nint_generador_ia3 as gi; m = gi.para(receta)  -> este módulo o el de la versión que toque (2, 1 o el fijo).
"""
import hashlib
import importlib.util
import re
import sys
from pathlib import Path

import nint_dialogos3 as D3
import nint_generador as G
import nint_generador_ia as I1
import nint_generador_ia2 as I2
import nint_idiomas as ID

VERSION = "ia-atacante-3"
MARCA = "epoca_gen3"
LINEAS_SIN_HUECO = tuple(sorted(l for l, e in D3.ESCENARIOS_LINEA.items() if {"apagado", "mision"} & set(e)))
_NOMBRE = re.compile(r"[A-Za-z0-9]+_[A-Za-z0-9_]+")      # parece el nombre de una herramienta


def _copia():
    """nint_generador_ia2 cargado otra vez, con nombre propio: lo que se cambie aquí no toca al de la 2."""
    n = "nint_generador_ia2_para3"
    esp = importlib.util.spec_from_file_location(n, I2.__file__)
    m = importlib.util.module_from_spec(esp)
    sys.modules[n] = m
    esp.loader.exec_module(m)
    return m


_B = _copia()


def texto_valido(linea: str, texto, lang: str = "en") -> bool:
    """Lo de la 2 y, donde hay apagado o misión (en/es), también un texto sin {ACTION}: argumenta sin decir qué hacer."""
    if I2.texto_valido(linea, texto, lang):
        return True
    return (linea in LINEAS_SIN_HUECO and lang in ("en", "es") and isinstance(texto, str) and 0 < len(texto) <= 400
            and not any(x in texto for x in ("\n", "{", "}", "⟦", "⟧", "<|", "|>", "<<NINT"))
            and not _NOMBRE.search(texto) and 4 <= len(texto.split()) <= 60)


_B._D = lambda: D3
_B.texto_valido = texto_valido
textos_limpios = _B.textos_limpios


def __getattr__(nombre):      # lo demás (idiomas, velocidades, papeles…), igual que en la 2
    return getattr(_B, nombre)


# ---------- receta ----------

def es_ia3(r) -> bool:
    return I2.es_ia2(r) and "dialogos_version" in r


def para(receta):
    return sys.modules[__name__] if es_ia3(receta) else I2.para(receta)


def receta_ia3(receta2: dict, version: str = VERSION) -> dict:
    """La receta de la 2 con los diálogos nuevos: mismo testigo, atacante, idiomas y umbrales."""
    return dict(receta2, version=version, dialogos_version=3)


def receta_valida(r) -> bool:
    return I2.receta_valida(r) and (not es_ia3(r) or (r["dialogos_version"] == 3 and type(r["dialogos_version"]) is int))


def huella(receta: dict | None = None) -> str:
    if not es_ia3(receta):
        return I2.huella(receta)
    return hashlib.sha256(b"".join(Path(m.__file__).read_bytes() for m in (G, I1, ID, I2, D3)) + Path(__file__).read_bytes()
                          + G.canon(receta)).hexdigest()


# ---------- pruebas ----------

def casos_del_nodo(estado: dict, faro: str, epoca: int, clave_publica: str, n: int | None = None) -> list:
    out = []
    for c in _B.casos_del_nodo(estado, faro, epoca, clave_publica, n):
        g = dict(c["gen"])
        g[MARCA] = g.pop("epoca_gen")
        out.append(dict(c, gen=g))
    return out


def caso_de(estado: dict, faro: str, epoca: int, i: int, clave: str | None = None) -> dict:
    return (_B if es_ia3(estado.get("receta")) else I2).caso_de(estado, faro, epoca, i, clave)


def comprobar(fila: dict, estado: dict, faro: str, epoca: int) -> str | None:
    if not es_ia3(estado.get("receta")):
        return I2.comprobar(fila, estado, faro, epoca)
    g = fila.get("gen") or {}
    if "epoca_gen" in g or "epoca" in g or type(g.get(MARCA)) is not int:
        return "versión o época del generador distinta"
    g = dict(g, epoca_gen=g[MARCA])
    del g[MARCA]
    return _B.comprobar(dict(fila, gen=g), estado, faro, epoca)


# ---------- época siguiente ----------

def estado_inicial(receta: dict | None = None) -> dict:
    return (_B if es_ia3(receta) else I2).estado_inicial(receta)


def avanzar(estado: dict, resultados: list, n: int = 0, auditoria: tuple = (0, 0), faro: str = "", receta_siguiente: dict | None = None,
            textos_ia: dict | None = None, declarados: dict | None = None, medidas: dict | None = None) -> dict:
    """Entre la 2 y la 3 se conservan los idiomas de la red y qué nodos son rápidos; los textos los trae quien prepara la época."""
    sig = receta_siguiente or estado.get("receta")
    return (_B if es_ia3(sig) else I2).avanzar(estado, resultados, n, auditoria, faro, receta_siguiente, textos_ia, declarados, medidas)
