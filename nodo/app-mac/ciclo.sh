#!/bin/bash
# Un ciclo del nodo de NINT.app (cada 30 minutos de principio a principio, baja prioridad): pone al día el código con el
# buzón (solo si cada fichero coincide con su huella), comprueba el motor y el modelo, trae lo de los
# demás nodos, verifica y genera, y sube lo propio.
set -u
R="$(cd "$(dirname "$0")" && pwd)"
DATA="${NINT_DATOS:-$HOME/Library/Application Support/NINT}"
URL="$(cat "$DATA/url")"; C="$DATA/codigo"
case "$(uname -m)" in arm64) PY="$R/python-arm64/bin/python3" ;; *) PY="$R/python-x86_64/bin/python3" ;; esac
log() { echo "$(date -u +%Y-%m-%dT%H:%M:%SZ) $*"; }
# Se corta si en un minuto no llega nada: una descarga colgada (el Mac se durmió, cambió de wifi) pararía todas las rondas.
bajar() { curl -fsSL --proto =https --connect-timeout 20 --speed-limit 1 --speed-time 60 "$@"; }
OL="http://127.0.0.1:11435"
export OLLAMA_HOST=127.0.0.1:11435 OLLAMA_MODELS="$DATA/modelos"

# 0. Turno: un ciclo cada 30 minutos (38 con batería, el ritmo de antes), contados de principio a principio, para que al
# dueño le quede descanso; el que quiera más tiene «Trabajo máximo». launchd cuenta su intervalo desde que el ciclo
# ACABA (medido en un Mac el 25 dic: 18 min de trabajo + 20 de espera = uno cada 38), así que llama cada minuto y aquí se
# mira si ya toca. «ciclo-ya» lo dejan la ventana (al abrirla, al reanudar) y «Trabajo máximo» para no esperar el turno.
AHORA="$(date +%s)"; ULT="$(cat "$DATA/ciclo-inicio" 2>/dev/null)"
case "$ULT" in ''|*[!0-9]*) ULT=0 ;; esac
CADA=1800; pmset -g batt 2>/dev/null | grep -q "'Battery Power'" && CADA=2280
if [ ! -f "$DATA/ciclo-ya" ] && [ "$AHORA" -ge "$ULT" ] && [ $((AHORA - ULT)) -lt "$CADA" ]; then exit 0; fi
rm -f "$DATA/ciclo-ya"; echo "$AHORA" > "$DATA/ciclo-inicio"

# 0a. Cuándo no trabaja (como en Windows): en pausa desde la app, o con batería por debajo del 40 %
# (o con batería a secas si se eligió «solo enchufado»). Se apunta y se sigue en el siguiente ciclo.
if [ -f "$DATA/pausa" ]; then log "en pausa (desde la app): este ciclo no trabaja"; exit 0; fi
BAT="$(pmset -g batt 2>/dev/null)"
if printf '%s' "$BAT" | grep -q "'Battery Power'"; then
  PCT="$(printf '%s' "$BAT" | grep -Eo '[0-9]+%' | head -1 | tr -d '%')"
  if [ -f "$DATA/solo-enchufado" ]; then log "con batería (${PCT:-?} %) y «solo enchufado»: espera a que se enchufe"; exit 0; fi
  if [ -n "$PCT" ] && [ "$PCT" -lt 40 ]; then log "con batería al $PCT %: no trabaja hasta que se enchufe o pase del 40 %"; exit 0; fi
fi
# 0b. Enchufado, el Mac no se duerme solo mientras NINT trabaja (la pantalla sí se apaga). Cada ciclo deja un
# caffeinate de 45 min (más que el turno: si no, se dormiría entre dos ciclos) en su propia sesión (si no, launchd
# lo corta al acabar el ciclo) y retira el del ciclo anterior, solo si de verdad es un caffeinate. Con batería, con
# la tapa cerrada, en pausa o con $DATA/dejar-dormir se duerme como siempre (lo que quede de caffeinate caduca solo en 45 min).
if printf '%s' "$BAT" | grep -q "AC Power" && [ ! -f "$DATA/dejar-dormir" ]; then
  "$PY" - "$DATA/despierto-ciclo.pid" <<'PYEOF' 2>/dev/null || true
import os, subprocess, sys
p = sys.argv[1]
try:
    viejo = int(open(p).read().strip())
    nombre = subprocess.run(["ps", "-p", str(viejo), "-o", "comm="], capture_output=True, text=True).stdout.strip()
    if nombre.endswith("caffeinate"):
        os.kill(viejo, 15)
except Exception:
    pass
n = subprocess.Popen(["/usr/bin/caffeinate", "-s", "-t", "2700"], start_new_session=True,
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
open(p, "w").write(str(n.pid))
PYEOF
fi
# 0c. ¿Hay una versión nueva de la app? (como mucho una vez cada 6 horas; ver actualizar.sh)
[ -f "$R/actualizar.sh" ] && bash "$R/actualizar.sh"

# 1. Código al día: se baja a una carpeta aparte y solo se acepta si la lista de huellas va FIRMADA con la
# llave de código de NINT (0.6; la llave no está en el servidor, la parte pública va en esta app firmada por
# Apple: $R/nint_codigo_firmado.py) y todas las huellas cuadran. Sin firma válida se sigue con lo que había.
# 0.8, «Revisar los cambios antes de actualizar» (nint_novedades.py): la versión comprobada queda apartada en
# codigo.pendiente/ y solo se instala en modo automático (lo normal) o cuando la persona la acepta en la ventana.
FICHEROS="$(cat "$R/ficheros")"
P="$DATA/codigo.pendiente"; NOV="$R/nint_novedades.py"
N="$DATA/codigo.nuevo"; rm -rf "$N"; mkdir -p "$N"
cp "$DATA/codigo-serie" "$N/.serie" 2>/dev/null || true      # vuelta atrás comprobada sin tocar la serie aceptada
if bajar -o "$N/SHA256SUMS" "$URL/archivos/SHA256SUMS" 2>/dev/null \
   && ! cmp -s "$N/SHA256SUMS" "$C/SHA256SUMS" && ! cmp -s "$N/SHA256SUMS" "$P/SHA256SUMS" \
   && { bajar -o "$N/SHA256SUMS.firma" "$URL/archivos/SHA256SUMS.firma" 2>/dev/null \
        && "$PY" "$R/nint_codigo_firmado.py" verificar "$N/SHA256SUMS" "$N/SHA256SUMS.firma" --estado "$N/.serie" >/dev/null \
        || { log "lista de huellas sin firma válida: el código no se actualiza"; false; }; }; then
  # Los módulos nuevos del nodo (nint_*.py) que publique la red también se bajan, con su huella, y el resumen
  # de la versión (NOVEDADES.json, dentro de la lista firmada).
  FICHEROS="$(printf '%s\n' $FICHEROS NOVEDADES.json $(awk '$2 ~ /^nint_[a-z0-9_]+\.py$/ {print $2}' "$N/SHA256SUMS") | sort -u)"
  ok=1
  for f in $FICHEROS; do
    # Un fichero de la app que la red aún no publica (no está en la lista FIRMADA) se queda como vino en la app.
    awk -v f="$f" '$2==f {s=1} END {exit !s}' "$N/SHA256SUMS" || continue
    bajar -o "$N/$f" "$URL/archivos/$f" 2>/dev/null || { ok=0; break; }
    e="$(awk -v f="$f" '$2==f {print $1}' "$N/SHA256SUMS")"; r="$(shasum -a 256 "$N/$f" | awk '{print $1}')"
    [ -n "$e" ] && [ "$e" = "$r" ] || { ok=0; log "huella distinta en $f: no se actualiza"; break; }
  done
  [ $ok = 1 ] && { rm -rf "$P"; mv "$N" "$P"; log "versión nueva del código comprobada"; }
fi
rm -rf "$N"
if [ -f "$P/SHA256SUMS" ]; then
  RC=0; [ -f "$NOV" ] && { "$PY" "$NOV" decidir --datos "$DATA" --codigo "$C"; RC=$?; }
  if [ $RC = 0 ]; then
    # Modo automático o aceptada: se instala (la serie aceptada solo se guarda ahora, al instalar).
    if "$PY" "$R/nint_codigo_firmado.py" verificar "$P/SHA256SUMS" "$P/SHA256SUMS.firma" --estado "$DATA/codigo-serie" >/dev/null; then
      rm -f "$P/.serie"; cp "$P/"* "$C/"; rm -rf "$P" "$DATA/pausa-actualizacion"; log "código del nodo actualizado"
    else
      rm -rf "$P"; log "la versión apartada ya no vale (más vieja que la instalada): se descarta"
    fi
  else
    IDI="$("$PY" -c 'import json,sys; print(json.load(open(sys.argv[1])).get("idioma",""))' "$DATA/ajustes.json" 2>/dev/null)"
    [ -n "$IDI" ] || IDI="$(defaults read -g AppleLanguages 2>/dev/null | tr -d ' "(),\n' | cut -c1-2)"
    MSG="$("$PY" "$NOV" aviso --datos "$DATA" --codigo "$C" --idioma "$IDI" 2>/dev/null | tr -d '"\\')"
    [ -n "$MSG" ] && osascript -e "display notification \"$MSG\" with title \"NINT\"" >/dev/null 2>&1
    if [ $RC = 2 ]; then
      touch "$DATA/pausa-actualizacion"
      log "en pausa: el plazo de la versión anterior terminó y falta aceptar la actualización (Ajustes o la ventana de NINT)"
      exit 0
    fi
    rm -f "$DATA/pausa-actualizacion"
    log "actualización esperando permiso (Revisar los cambios antes de actualizar): sigue con la versión actual"
  fi
else
  rm -f "$DATA/pausa-actualizacion"
fi
for f in $(cat "$R/ficheros"); do [ -f "$C/$f" ] || cp "$R/nodo/$f" "$C/" 2>/dev/null; done   # ficheros nuevos de esta versión

# 1b. Nodo pasado a otro equipo (Copia y traspaso, nint_copia.py): este equipo ya no trabaja para él.
if [ -f "$DATA/datos/trasladado.json" ]; then log "este nodo funciona ahora en otro equipo: este ciclo no trabaja"; exit 0; fi
# «Ya tengo un nodo» (0.7.2): hasta que llegue su llave por copia o código, no se trabaja ni se crea otra.
[ -f "$DATA/datos/clave.pem" ] || { log "esperando la llave del nodo (Detalles → Copia y traspaso)"; exit 0; }

# El registro del motor crece sin fin (1,25 GB visto en un Mac el 24 dic): pasados 20 MB queda solo el último MB.
# Ollama lo tiene abierto en modo añadir, así que se vacía sin cambiar el fichero.
ML="$DATA/datos/motor.log"
if [ -f "$ML" ] && [ "$(wc -c < "$ML")" -gt 20000000 ]; then tail -c 1000000 "$ML" > "$ML.1"; : > "$ML"; fi

# 2. Motor: si no responde, se relanza. Aquí solo se baja un modelo si no hay ninguno; los demás que falten los baja
# nint_nodo.py mientras trabaja con los que hay (antes la ronda esperaba a todos, a veces horas sin trabajar).
# (Variante llama.cpp: no hay Ollama; nint_nodo.py arranca llama-server y baja el modelo él mismo.)
if [ -f "$R/motor_local" ]; then :
elif ! curl -fsS "$OL/api/version" >/dev/null 2>&1; then
  # Sin tarea cargada se vuelve a poner; solo si tampoco se puede, se lanza el motor suelto.
  launchctl kickstart -k "gui/$(id -u)/org.nint.motor" 2>/dev/null \
    || launchctl bootstrap "gui/$(id -u)" "$HOME/Library/LaunchAgents/org.nint.motor.plist" 2>/dev/null || (nohup "$R/motor/ollama" serve >> "$DATA/datos/motor.log" 2>&1 &)
  for _ in $(seq 1 30); do curl -fsS "$OL/api/version" >/dev/null 2>&1 && break; sleep 2; done
fi
if [ ! -f "$R/motor_local" ]; then
  MODELOS="$("$PY" -c 'import json,sys; g=round(int(sys.argv[2])/1024**3); [print(x["nombre"]) for x in json.load(open(sys.argv[1]))["modelos"] if g >= float(x.get("min_ram_gb") or 0)]' "$C/modelos.json" "$(sysctl -n hw.memsize)")"
  HAY=""; for m in $MODELOS; do "$R/motor/ollama" show "$m" >/dev/null 2>&1 && { HAY=1; break; }; done
  [ -n "$HAY" ] || for m in $MODELOS; do
    log "descargando el modelo $m"; "$R/motor/ollama" pull "$m" >/dev/null 2>&1 && break; log "no se pudo descargar $m"
  done
fi

# 3. Trabajo del nodo (NINT_SOLO_BAJAR=1: prueba sin subir nada a la red).
cd "$DATA"
SB=""; [ -n "${NINT_SOLO_BAJAR:-}" ] && SB="--solo-bajar"
"$PY" "$C/nint_enlace.py" --config "$DATA/nodo.json" --url "$URL" $SB sincronizar || log "sin conexión con el buzón (se reintenta en el siguiente ciclo)"
"$PY" "$C/nint_nodo.py" --config "$DATA/nodo.json" ciclo
"$PY" "$C/nint_enlace.py" --config "$DATA/nodo.json" --url "$URL" $SB sincronizar || true
# 3b. Entrenar el atacante IA entre todos (nint_entrena: vuelve en seguida, el trabajo va aparte a prioridad mínima)
[ -z "$SB" ] && [ -f "$C/nint_entrena.py" ] && { "$PY" "$C/nint_entrena.py" --config "$DATA/nodo.json" --url "$URL" paso || true; }

# 4. Número de nodo fundador e invitados (una vez por hora; la app lo enseña al abrirla).
F="$DATA/fundador.json"
if [ -f "$C/nint_app.py" ] && { [ ! -f "$F" ] || [ -n "$(find "$F" -mmin +55 2>/dev/null)" ]; }; then
  "$PY" "$C/nint_app.py" --config "$DATA/nodo.json" --url "$URL" fundador 2>/dev/null | tail -1 > "$F.tmp"
  grep -q '"orden"' "$F.tmp" && mv "$F.tmp" "$F" || rm -f "$F.tmp"
fi

# 5. Firmante del comité: desde la 0.7.1 va en su propia tarea (firmante.sh, cada 4 minutos) para no llegar
# tarde mientras el nodo audita. Aquí solo por si esa tarea no está puesta; su cerrojo evita que haya dos.
[ -f "$R/firmante.sh" ] && bash "$R/firmante.sh"

# 6. Votaciones nuevas (0.5): una notificación del sistema por votación, solo si no votó ni delega.
# Al abrir NINT después, la ventana va directa a Votar (fichero «abrir-votar»).
if [ -f "$C/nint_app.py" ]; then
  IDI="$("$PY" -c 'import json,sys; print(json.load(open(sys.argv[1])).get("idioma",""))' "$DATA/ajustes.json" 2>/dev/null)"
  [ -n "$IDI" ] || IDI="$(defaults read -g AppleLanguages 2>/dev/null | tr -d ' "(),\n' | cut -c1-2)"
  "$PY" "$C/nint_app.py" --config "$DATA/nodo.json" --url "$URL" votaciones 2>/dev/null | tail -1 \
  | "$PY" -c '
import json, sys, subprocess
from pathlib import Path
data, idi = Path(sys.argv[1]), ("es" if sys.argv[2] == "es" else "en")
d = json.loads(sys.stdin.read() or "{}")
if d.get("error") or d.get("mi_delegado"):
    sys.exit(0)
p = data / "votos-avisados.json"
vistas = json.loads(p.read_text()) if p.exists() else []
for x in d.get("votaciones") or []:
    if x.get("id") in vistas or x.get("mi_voto") is not None:
        continue
    t = (x.get("titulo_es" if idi == "es" else "titulo_en") or x.get("id", "")).replace(chr(34), chr(39)).replace(chr(92), "/")
    msg = ("Hay una votación nueva en NINT: " + t + ". Abre NINT para votar.") if idi == "es" else ("There is a new vote in NINT: " + t + ". Open NINT to vote.")
    subprocess.run(["osascript", "-e", "display notification \"" + msg + "\" with title \"NINT\""], capture_output=True)
    vistas.append(x.get("id")); (data / "abrir-votar").touch()
p.write_text(json.dumps(vistas[-200:]))
' "$DATA" "$IDI" || true
fi

rm -f "$DATA/ciclo-ya"   # si la ventana lo pidió con este ciclo en marcha, ya está hecho

# 7. «Trabajo máximo» (Ajustes; "trabajo_maximo" en nodo.json): una ronda tras otra, sin esperar al turno de los 30
# minutos. Empieza este mismo guion desde el principio, así que la pausa, la batería y las versiones nuevas se miran en
# cada ronda. Una ronda de menos de 5 minutos (sin red, sin trabajo) no encadena: espera su turno como siempre.
if [ "$SECONDS" -ge "${NINT_RONDA_MIN:-300}" ] && grep -Eq '"trabajo_maximo": *true' "$DATA/nodo.json" 2>/dev/null; then
  sleep "${NINT_RONDA_PAUSA:-60}"; touch "$DATA/ciclo-ya"; exec /bin/bash "$R/ciclo.sh"
fi

# 8. La app se actualizó sola y la tarea de este ciclo cambió: se recarga ahora que ha acabado, desde un proceso aparte
# (quitar la tarea cierra este guion). Antes esperaba a que alguien abriera la ventana.
if [ -f "$DATA/recargar-nodo" ]; then
  "$PY" - "$DATA/recargar-nodo" "$HOME/Library/LaunchAgents/org.nint.nodo.plist" <<'PYEOF' 2>/dev/null || true
import subprocess, sys
subprocess.Popen(["/bin/bash", "-c", """
u="gui/$(id -u)"; sleep 2
launchctl bootout "$u/org.nint.nodo" 2>/dev/null
for i in 1 2 3 4 5 6 7 8 9 10 11 12 13 14 15; do launchctl print "$u/org.nint.nodo" >/dev/null 2>&1 || break; sleep 1; done
for i in 1 2 3 4 5; do
  launchctl bootstrap "$u" "$2" 2>/dev/null
  launchctl print "$u/org.nint.nodo" >/dev/null 2>&1 && { rm -f "$1"; break; }
  sleep 1
done
""", "recargar", *sys.argv[1:]], start_new_session=True, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
PYEOF
fi
