#!/bin/bash
# Mac, doble clic: enseña si la red busca hallazgos sola (nodo/nint_diario.py) y deja encenderla o apagarla.
# Firma con la clave del nodo de la app NINT: solo la red que la tenga como la que manda le hace caso.
set -u
R="/Applications/NINT.app/Contents/Resources"; D="$HOME/Library/Application Support/NINT"
case "$(uname -m)" in arm64) PY="$R/python-arm64/bin/python3" ;; *) PY="$R/python-x86_64/bin/python3" ;; esac
di() { osascript -e 'on run a' -e 'display dialog (item 1 of a) with title "NINT: buscar hallazgos" buttons {"OK"} default button 1' -e 'end run' "$1" >/dev/null 2>&1; }
pide() { "$PY" "$D/codigo/nint_app.py" --config "$D/nodo.json" --url "$(cat "$D/url" 2>/dev/null || echo https://nint.ch)" busqueda "$@" 2>/dev/null | tail -1; }
campo() { printf '%s' "$1" | "$PY" -c 'import json,sys; print(json.load(sys.stdin).get(sys.argv[1], ""))' "$2" 2>/dev/null; }
J="$(pide)"; A="$(campo "$J" ahora)"
case "$A" in
  encendida) T="La red está buscando hallazgos sola."; B="Apagar"; V=no ;;
  apagada) T="La red no está buscando hallazgos."; B="Encender"; V=si ;;
  frenada) T="La búsqueda se paró sola: $(campo "$J" motivo)."; B="Encender"; V=si ;;
  "sin instalar") di "La búsqueda todavía no está instalada en la red. No hay nada que encender."; exit 0 ;;
  *) di "No se pudo hablar con la red. Prueba en unos minutos."; exit 1 ;;
esac
E="$(osascript -e 'on run a' -e 'button returned of (display dialog (item 1 of a) with title "NINT: buscar hallazgos" buttons {"Cerrar", item 2 of a} default button 1)' -e 'end run' "$T" "$B" 2>/dev/null)"
[ "$E" = "$B" ] || exit 0
if [ "$(campo "$(pide --voto "$V")" enviada)" = True ]; then
  di "Orden enviada. La red la aplica al cerrar la próxima hora de trabajo, en una o dos horas. Lo ya trabajado se paga igual. Vuelve a abrir esto para comprobarlo."
else di "La red no aceptó la orden. Comprueba que este es el Mac de tu nodo y que la hora del Mac está bien."; fi
