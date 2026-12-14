"""Menú de arriba de la fuente bilingüe: «Hallazgos / Findings» (lleva al carrusel) en vez de «Líneas rojas / Red lines».
El pie no se toca. Se puede repetir. Uso: python3 -I menu_findings.py CARPETA_FUENTE_WEB"""
import sys, glob
CAMBIO = {
    '<a href="#lineas"><span lang="es">Líneas rojas</span><span lang="en">Red lines</span></a>':
        '<a href="#hallazgo"><span lang="es">Hallazgos</span><span lang="en">Findings</span></a>',
    '<a href="/#lineas"><span lang="es">Líneas rojas</span><span lang="en">Red lines</span></a>':
        '<a href="/#hallazgo"><span lang="es">Hallazgos</span><span lang="en">Findings</span></a>'}
n = 0
for p in glob.glob(sys.argv[1] + "/*.html"):
    ls = open(p).read().split("\n"); hecho = False
    for i, l in enumerate(ls):
        if l.strip() in CAMBIO:
            ls[i] = l.replace(l.strip(), CAMBIO[l.strip()]); hecho = True
    if hecho:
        open(p, "w").write("\n".join(ls)); n += 1
print("menú cambiado en", n, "páginas de la fuente")
