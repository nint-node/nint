#!/bin/bash
# Un ciclo de un nodo NINT instalado con instalar-nodo.sh (cada 20 minutos, baja prioridad):
# trae lo de los demás nodos del buzón, verifica y genera, y sube lo propio.
set -u
DIR="$(cd "$(dirname "$0")" && pwd)"
URL="$(cat "$DIR/url")"
PY="$DIR/venv/bin/python"
log() { echo "$(date -u +%Y-%m-%dT%H:%M:%SZ) $*" >> "$DIR/datos/ciclo.log"; }
# Ningún paso puede quedarse colgado para siempre: systemd no lanza la ronda siguiente mientras esta no acabe.
# bajar: se corta si en un minuto no llega nada. tope: segundos máximos de un paso (en Mac no hay «timeout»: va sin tope).
bajar() { curl -fsSL --proto =https --connect-timeout 20 --speed-limit 1 --speed-time 60 "$@"; }
TOPE="$(command -v timeout || true)"
tope() {
  local s="$1" rc=0; shift
  if [ -n "$TOPE" ]; then "$TOPE" -k 60 "$s" "$@" || rc=$?; else "$@" || rc=$?; fi
  case $rc in 124|137) log "paso cortado (tope de $((s / 60)) min): $(basename "$2")" ;; esac
  return $rc
}
log "empieza la ronda"
# Arreglo del reloj de systemd (31 dic): con «Persistent=true», si la sesión del dueño se abría más de 2 minutos después de
# encender el equipo, systemd daba por pasado el OnBootSec y no volvía a lanzar ninguna ronda hasta reiniciar.
UT="${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user/nint-nodo-red.timer"
if [ -f "$UT" ] && grep -q '^Persistent=' "$UT"; then
  sed -i '/^Persistent=/d' "$UT" && systemctl --user daemon-reload && systemctl --user restart nint-nodo-red.timer \
    && log "reloj del nodo arreglado: vuelve solo al encender el equipo"
fi
sha() { (shasum -a 256 "$1" 2>/dev/null || sha256sum "$1") | awk '{print $1}'; }
# Código al día (como la app del Mac): se baja aparte y solo se acepta si la lista de huellas SHA256SUMS va
# FIRMADA con la llave de código de NINT (que no está en el servidor; la parte pública va en
# nint_codigo_firmado.py, ya instalado aquí) y TODAS las huellas cuadran. Sin firma válida, nada cambia.
# Entran los módulos nint_*.py nuevos que publique la red (p. ej. nint_presta.py), este ciclo y NOVEDADES.json.
# «Revisar los cambios antes de actualizar» (nint_novedades.py; se enciende con
#   python nint_novedades.py revisar --datos datos si): la versión comprobada se aparta en datos/codigo.pendiente
# y solo se instala al aceptarla (python nint_novedades.py aceptar --datos datos). Ver qué cambia:
#   python nint_novedades.py estado --datos datos --codigo .
P="$DIR/datos/codigo.pendiente"; NOV="$DIR/nint_novedades.py"
N="$DIR/codigo.nuevo"; rm -rf "$N"; mkdir -p "$N"
cp "$DIR/datos/codigo-serie" "$N/.serie" 2>/dev/null || true      # vuelta atrás comprobada sin tocar la serie aceptada
if bajar -o "$N/SHA256SUMS" "$URL/archivos/SHA256SUMS" 2>/dev/null && ! cmp -s "$N/SHA256SUMS" "$DIR/SHA256SUMS" \
   && ! cmp -s "$N/SHA256SUMS" "$P/SHA256SUMS" \
   && { [ -f "$DIR/nint_codigo_firmado.py" ] \
        && bajar -o "$N/SHA256SUMS.firma" "$URL/archivos/SHA256SUMS.firma" 2>/dev/null \
        && "$PY" "$DIR/nint_codigo_firmado.py" verificar "$N/SHA256SUMS" "$N/SHA256SUMS.firma" --estado "$N/.serie" >/dev/null \
        || { log "lista de huellas sin firma válida: el código no se actualiza"; false; }; }; then
  ok=1
  for f in $(awk '$2 ~ /^nint_[a-z0-9_]+\.py$/ || $2 == "casos.json" || $2 == "modelos.json" || $2 == "ciclo-nodo.sh" || $2 == "NOVEDADES.json" {print $2}' "$N/SHA256SUMS"); do
    bajar -o "$N/$f" "$URL/archivos/$f" 2>/dev/null || { ok=0; break; }
    [ "$(awk -v f="$f" '$2==f {print $1}' "$N/SHA256SUMS")" = "$(sha "$N/$f")" ] || { ok=0; log "huella distinta en $f: no se actualiza"; break; }
  done
  [ $ok = 1 ] && { rm -rf "$P"; mv "$N" "$P"; log "versión nueva del código comprobada"; }
fi
rm -rf "$N"
if [ -f "$P/SHA256SUMS" ]; then
  RC=0; [ -f "$NOV" ] && { "$PY" "$NOV" decidir --datos "$DIR/datos" --codigo "$DIR"; RC=$?; }
  if [ $RC = 0 ]; then
    if "$PY" "$DIR/nint_codigo_firmado.py" verificar "$P/SHA256SUMS" "$P/SHA256SUMS.firma" --estado "$DIR/datos/codigo-serie" >/dev/null; then
      # mv (no cp): este mismo ciclo-nodo.sh se está ejecutando y bash lo lee a trozos; mv lo cambia sin tocarlo.
      chmod 700 "$P/ciclo-nodo.sh" 2>/dev/null; for f in "$P/"*; do mv -f "$f" "$DIR/"; done
      rm -rf "$P" "$DIR/datos/pausa-actualizacion"; log "código del nodo actualizado"
    else
      rm -rf "$P"; log "la versión apartada ya no vale (más vieja que la instalada): se descarta"
    fi
  else
    MSG="$("$PY" "$NOV" aviso --datos "$DIR/datos" --codigo "$DIR" --idioma "$(printf %.2s "${LANG:-en}")" 2>/dev/null)"
    [ -n "$MSG" ] && { log "aviso: $MSG"; command -v notify-send >/dev/null 2>&1 && notify-send "NINT" "$MSG" 2>/dev/null; }
    if [ $RC = 2 ]; then
      touch "$DIR/datos/pausa-actualizacion"
      log "en pausa: el plazo de la versión anterior terminó y falta aceptar la actualización (nint_novedades.py aceptar)"
      exit 0
    fi
    rm -f "$DIR/datos/pausa-actualizacion"
    log "actualización esperando permiso (revisar antes de actualizar): sigue con la versión actual"
  fi
else
  rm -f "$DIR/datos/pausa-actualizacion"
fi
# Vigía del préstamo (una vez): cada minuto una consulta barata a la orden de préstamo (304 si no cambió), para
# que el préstamo empiece en 1-2 minutos y no en el siguiente ciclo. Mismo modo que el ciclo (systemd, launchd o cron).
if [ -f "$DIR/nint_presta.py" ] && [ ! -f "$DIR/datos/vigia-instalada" ]; then
  V="$PY $DIR/nint_presta.py vigia --config $DIR/nodo.json"
  UD="${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user"; PL="$HOME/Library/LaunchAgents/org.nint.nodo-red.plist"
  if [ -f "$UD/nint-nodo-red.timer" ]; then
    printf '[Unit]\nDescription=Nodo NINT: orden de préstamo\n[Service]\nType=oneshot\nNice=10\nIOSchedulingClass=idle\nExecStart=%s\n' "$V" > "$UD/nint-presta-vigia.service"
    printf '[Unit]\nDescription=Nodo NINT: orden de préstamo cada minuto\n[Timer]\nOnBootSec=3min\nOnUnitActiveSec=1min\n[Install]\nWantedBy=timers.target\n' > "$UD/nint-presta-vigia.timer"
    systemctl --user daemon-reload && systemctl --user enable --now nint-presta-vigia.timer >/dev/null 2>&1 \
      && { echo "systemctl --user disable --now nint-presta-vigia.timer; rm -f \"$UD\"/nint-presta-vigia.*" >> "$DIR/desinstalar.sh"; touch "$DIR/datos/vigia-instalada"; }
  elif [ -f "$PL" ]; then
    VP="$HOME/Library/LaunchAgents/org.nint.presta-vigia.plist"
    printf '<?xml version="1.0" encoding="UTF-8"?>\n<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">\n<plist version="1.0"><dict><key>Label</key><string>org.nint.presta-vigia</string><key>ProgramArguments</key><array><string>%s</string><string>%s/nint_presta.py</string><string>vigia</string><string>--config</string><string>%s/nodo.json</string></array><key>StartInterval</key><integer>60</integer><key>ProcessType</key><string>Background</string><key>Nice</key><integer>10</integer><key>StandardOutPath</key><string>/dev/null</string><key>StandardErrorPath</key><string>/dev/null</string></dict></plist>\n' "$PY" "$DIR" "$DIR" > "$VP"
    launchctl bootstrap "gui/$(id -u)" "$VP" 2>/dev/null \
      && { echo "launchctl bootout gui/\$(id -u)/org.nint.presta-vigia 2>/dev/null; rm -f \"$VP\"" >> "$DIR/desinstalar.sh"; touch "$DIR/datos/vigia-instalada"; }
  elif crontab -l 2>/dev/null | grep -q nint-nodo/ciclo-nodo.sh; then
    ( crontab -l 2>/dev/null | grep -v "nint_presta.py vigia"; echo "* * * * * nice -n 10 $V >/dev/null 2>&1" ) | crontab - \
      && { echo "crontab -l | grep -v 'nint_presta.py vigia' | crontab -" >> "$DIR/desinstalar.sh"; touch "$DIR/datos/vigia-instalada"; }
  fi
  [ -f "$DIR/datos/vigia-instalada" ] && log "vigía del préstamo instalada (cada minuto)"
fi
# Pausa y batería (los mismos ficheros que lee nint_presta.py; la ventana de Linux, nint_ventana_linux.py, los escribe):
# «pausa» = el dueño lo paró; con batería solo se para por debajo del 40 % o si eligió «solo-enchufado».
[ -f "$DIR/pausa" ] && { log "en pausa (la puso el dueño): esta ronda no trabaja"; exit 0; }
EN_BAT=""; PCT=""
if [ "$(uname -s)" = Darwin ]; then
  B="$(pmset -g batt 2>/dev/null)"; case "$B" in *"'Battery Power'"*) EN_BAT=1 ;; esac
  PCT="$(printf '%s' "$B" | sed -n 's/.*[^0-9]\([0-9][0-9]*\)%.*/\1/p' | head -1)"
else
  for b in /sys/class/power_supply/BAT*; do
    [ -r "$b/status" ] || continue
    [ "$(cat "$b/status")" = Discharging ] && EN_BAT=1; PCT="$(cat "$b/capacity" 2>/dev/null)"; break
  done
fi
if [ -n "$EN_BAT" ] && { [ -f "$DIR/solo-enchufado" ] || { [ -n "$PCT" ] && [ "$PCT" -lt 40 ]; }; }; then
  log "en pausa por batería (${PCT:-?} %)"; exit 0
fi
tope 3600 "$PY" "$DIR/nint_enlace.py" --config "$DIR/nodo.json" --url "$URL" sincronizar >> "$DIR/datos/ciclo.log" 2>&1 || log "sin conexión con el buzón (se reintenta en el siguiente ciclo)"
tope 10800 "$PY" "$DIR/nint_nodo.py" --config "$DIR/nodo.json" ciclo >> "$DIR/datos/ciclo.log" 2>&1
tope 3600 "$PY" "$DIR/nint_enlace.py" --config "$DIR/nodo.json" --url "$URL" sincronizar >> "$DIR/datos/ciclo.log" 2>&1 || true
# Entrenar el atacante IA entre todos (nint_entrena: vuelve en seguida, el trabajo va aparte a prioridad mínima)
# Necesita numpy, que el instalador de antes no ponía: se intenta una vez al día, solo en equipos de 8 GB o más (los que pueden
# entrenar) y solo estas ruedas exactas de PyPI (sus huellas van firmadas con este fichero). Aquí mismo y con tope de tiempo: en
# segundo plano, systemd lo cortaría a medias al acabar la ronda. Si falla, el nodo sigue igual y se reintenta mañana.
if [ -f "$DIR/nint_entrena.py" ] && ! "$PY" -c 'import numpy' 2>/dev/null \
   && [ "$(awk '/MemTotal/ {print int($2/1048576+0.5)}' /proc/meminfo 2>/dev/null || echo 0)" -ge 8 ] \
   && [ "$(cat "$DIR/datos/numpy-intento" 2>/dev/null)" != "$(date -u +%F)" ]; then
  date -u +%F > "$DIR/datos/numpy-intento"
  cat > "$DIR/datos/numpy-requisitos.txt" <<'N'
numpy==2.2.6 ; python_version < '3.14' --hash=sha256:efd28d4e9cd7d7a8d39074a4d44c63eda73401580c5c76acda2ce969e0a38e83 --hash=sha256:fc7b73d02efb0e18c000e9ad8b83480dfcd5dfd11065997ed4c6747470ae8915 --hash=sha256:74d4531beb257d2c3f4b261bfb0fc09e0f9ebb8842d82a7b4209415896adc680 --hash=sha256:8fc377d995680230e83241d8a96def29f204b5782f371c532579b4f20607a289 --hash=sha256:b64d8d4d17135e00c8e346e0a738deb17e754230d7e0810ac5012750bbd85a5a --hash=sha256:ba10f8411898fc418a521833e014a77d3ca01c15b0c6cdcce6a0d2897e6dbbdf --hash=sha256:bd48227a919f1bafbdda0583705e547892342c26fb127219d60a5c36882609d1 --hash=sha256:9551a499bf125c1d4f9e250377c1ee2eddd02e01eac6644c080162c0c51778ab --hash=sha256:f2618db89be1b4e05f7a1a847a9c1c0abd63e63a1607d892dd54668dd92faf87 --hash=sha256:fd83c01228a688733f1ded5201c678f0c53ecc1006ffbc404db9f7a899ac6249 --hash=sha256:37c0ca431f82cd5fa716eca9506aefcabc247fb27ba69c5062a6d3ade8cf8f49 --hash=sha256:fe27749d33bb772c80dcd84ae7e8df2adc920ae8297400dabec45f0dedb3f6de --hash=sha256:f92729c95468a2f4f15e9bb94c432a9229d0d50de67304399627a943201baa2f --hash=sha256:1bc23a79bfabc5d056d106f9befb8d50c31ced2fbc70eedb8155aec74a45798f --hash=sha256:e3143e4451880bed956e706a3220b4e5cf6172ef05fcc397f6f36a550b1dd868 --hash=sha256:b4f13750ce79751586ae2eb824ba7e1e8dba64784086c98cdbbcc6a42112ce0d
numpy==2.3.5 ; python_version >= '3.14' --hash=sha256:727fd05b57df37dc0bcf1a27767a3d9a78cbbc92822445f32cc3436ba797337b --hash=sha256:fffe29a1ef00883599d1dc2c51aa2e5d80afe49523c261a74933df395c15c520 --hash=sha256:8f7f0e05112916223d3f438f293abf0727e1181b5983f413dfa2fefc4098245c --hash=sha256:2e2eb32ddb9ccb817d620ac1d8dae7c3f641c1e5f55f531a33e8ab97960a75b8
N
  tope 300 nice -n 19 "$PY" -m pip install -q --disable-pip-version-check --no-deps --only-binary=:all: --require-hashes \
    -r "$DIR/datos/numpy-requisitos.txt" >> "$DIR/datos/ciclo.log" 2>&1 && "$PY" -c 'import numpy' 2>/dev/null \
    && log "numpy listo: el nodo ya puede ayudar a entrenar al atacante" || log "numpy no se pudo instalar: se reintenta mañana"
fi
[ -f "$DIR/nint_entrena.py" ] && { tope 600 "$PY" "$DIR/nint_entrena.py" --config "$DIR/nodo.json" --url "$URL" paso >> "$DIR/datos/ciclo.log" 2>&1 || true; }
# Ventana del nodo en Linux (nint_ventana_linux.py, llega con la lista firmada): «NINT» en el menú de aplicaciones,
# una sola vez, si el equipo tiene escritorio y Tk (python3-tk). Sin Tk no se hace nada: el nodo trabaja igual.
if [ "$(uname -s)" = Linux ] && [ -f "$DIR/nint_ventana_linux.py" ] && [ ! -f "$DIR/datos/menu-instalado" ] \
   && [ -d /usr/share/applications ] && "$PY" -c 'import tkinter' 2>/dev/null; then
  "$PY" "$DIR/nint_ventana_linux.py" instalar >> "$DIR/datos/ciclo.log" 2>&1 && touch "$DIR/datos/menu-instalado"
fi
# «Trabajo máximo» (Ajustes; "trabajo_maximo" en nodo.json): una ronda tras otra, sin esperar al turno de los 20 minutos.
# Empieza desde el principio (pausa, batería y código nuevo se miran en cada ronda); una ronda de menos de 5 minutos (sin
# red, sin trabajo) no encadena.
if [ "$SECONDS" -ge "${NINT_RONDA_MIN:-300}" ] && grep -Eq '"trabajo_maximo": *true' "$DIR/nodo.json" 2>/dev/null; then
  sleep "${NINT_RONDA_PAUSA:-60}"; exec /bin/bash "$DIR/ciclo-nodo.sh"
fi
