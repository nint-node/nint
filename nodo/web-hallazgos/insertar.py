"""Mete hallazgos-carrusel.html en index.html de la FUENTE bilingüe, justo antes de <section id="hallazgo">.
La sección fija sigue en la página (el carrusel la oculta al cargar; si no hay conexión, se ve la de siempre).
Si ya está, lo sustituye (se puede repetir). Uso: python3 -I insertar.py CARPETA_FUENTE_WEB"""
import re, sys
from pathlib import Path
src = Path(sys.argv[1]) / "index.html"
frag = (Path(__file__).with_name("hallazgos-carrusel.html")).read_text()
h = src.read_text()
INI, FIN = "<!-- NINT-HALLAZGOS-INICIO -->", "<!-- NINT-HALLAZGOS-FIN -->"
bloque = f"{INI}\n{frag}\n{FIN}\n"
if INI in h:
    h = re.sub(re.escape(INI) + ".*?" + re.escape(FIN) + "\n?", lambda m: bloque, h, flags=re.S)
else:
    ancla = '<section id="hallazgo">'
    assert ancla in h, "no encuentro <section id=\"hallazgo\">"
    h = h.replace(ancla, bloque + ancla, 1)
src.write_text(h)
print("ok", src)
