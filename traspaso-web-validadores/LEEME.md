# Pago a validadores en nint.ch y whitepaper 1.3 (preparado el 16 dic 2026)

SIN PUBLICAR. Esperar: (1) PR 53 unido en nint-node/nint, (2) frase escrita de Sebastian en el hilo
«Explicar el pago a validadores en web y whitepaper».

## Qué cambia (fuente bilingüe del Mac, nint-nodo/web/)
- rewards.html: dato nuevo «Los validadores» (5 %, ≥90 % de bloques, sin NINT de más); tesorería «después de la
  parte de los validadores»; recibo de Ana con el orden real de la cadena (PR 53: validadores primero):
  100 → validadores 5,00 → tesorería 6,65 → invitador 4,42 → depósito 24,34 → usa 59,59; completo 83,93.
- faq.html: pregunta nueva `<details id="validadores">` antes de «desinstalar», enlaza https://nint.ch/descargas/validador/.
- index.html: tarjeta «Decides con tu nodo» nombra el 5 % de los validadores y el 7 % de la tesorería.
- whitepaper.html: versión 1.3 · 16 dic 2026, 14 páginas, frase de validadores, cita con el DOI nuevo
  (marcador __DOI_V13__: regenerar con `python3 -I herramientas/editar.py antes nuevo 10.5281/zenodo.NNNN`).

## Publicar (sesión del Mac, con la frase de Sebastian)
1. Comprobar que nint-nodo/web/{rewards,faq,index,whitepaper}.html dan los sha de ANTES.sha256. Si no, NO copiar:
   aplicar herramientas/editar.py sobre la fuente actual (falla con aviso si el texto cambió).
2. Zenodo: nueva versión 1.3.0 del registro del whitepaper (concepto 10.5281/zenodo.24956686), PDF
   whitepaper-v1.3/Natural-Intelligence-whitepaper-v1.3-2026-12-16.pdf; anotar el DOI y regenerar whitepaper.html.
3. Copiar nuevo/*.html a nint-nodo/web/ (copias *.antes-validadores-20261216) y regenerar con construir_idiomas.py.
4. Respaldo en el servidor; subir solo: index, rewards, faq, whitepaper (EN) y es/index, es/recompensa,
   es/preguntas, es/whitepaper; y el PDF como /descargas/Natural-Intelligence-whitepaper.pdf (guardar el viejo).
   No borrar nada que no esté en la salida (/claim, etc.).
5. Comprobar en vivo y parar la sesión de Remote Control.
