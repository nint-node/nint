#!/bin/bash
# NINT node installer (Linux and Mac). One command:
#   curl -fsSL https://raw.githubusercontent.com/nint-node/nint/main/nodo/instalar-nodo.sh | bash
# Prefer to read it first?
#   curl -fsSLO https://raw.githubusercontent.com/nint-node/nint/main/nodo/instalar-nodo.sh
#   less instalar-nodo.sh && bash instalar-nodo.sh
# It comes from GitHub, not from the NINT server, so neither the installer nor its signature checker depend
# on that server.
#
# What it does: installs Ollama if missing (the program that runs the AI model), downloads the model, makes
# the node's own key (it stays on this computer), joins the network and leaves the node working in the
# background every 20 minutes at low priority, also after a restart. It never asks for personal data.
# The only password it may ask for is your own computer password (sudo), to install Ollama or a missing
# system package.
#
# Uninstall: bash ~/.local/share/nint-nodo/desinstalar.sh   (Mac: ~/Library/NINT-nodo/desinstalar.sh)
#
# Instalador de un nodo NINT (Linux y Mac). Mensajes en español si el idioma del equipo es español.
set -eu
URL="${NINT_URL:-https://nint.ch}"
bajar() { curl -fsSL --proto =https "$@"; }
MODELO="qwen2.5:1.5b-instruct"
SO="$(uname -s)"
case "${NINT_IDIOMA:-${LC_ALL:-${LC_MESSAGES:-${LANG:-en}}}}" in es*) ES=1 ;; *) ES= ;; esac
t() { if [ -n "$ES" ]; then printf '%s' "$1"; else printf '%s' "$2"; fi; }   # t "español" "English"
say() { printf '\n\033[1m%s\033[0m\n' "$*"; }
falla() { printf '\n%s %s\n' "$(t 'No se pudo instalar:' 'Could not install:')" "$*" >&2; exit 1; }
hay_tty() { [ -z "${NINT_SIN_PREGUNTAS:-}" ] && ( : < /dev/tty ) 2>/dev/null; }
con_tty() { if ( : < /dev/tty ) 2>/dev/null; then "$@" < /dev/tty; else "$@"; fi; }   # sudo puede pedir contraseña aunque vengamos de «curl | bash»
# Red que todavía no es la definitiva (piloto): no se deja ningún nodo nuevo en ella.
PILOTO="nint-nodos-2"
# Firma (12 dic 2026): la lista de huellas solo vale si va firmada con la llave de código de NINT, que no
# está en el servidor. El verificador va fijado aquí por su huella (lleva dentro la llave pública), así que
# un servidor tomado no puede colar ni el verificador ni la lista. Usa Python sin bibliotecas extra.
# Puede haber dos durante un cambio de verificador (17 dic: firmas M de N); quitar la vieja cuando el buzón sirva la nueva.
VERIF_SHA="7536700e0abe3de6a19d3319b079e37f373594be268c615c47f6d1dbb450a168 922d30c786c0e0f447972370617e4c2f934f76d17f8e09bcb66a99e9dbe49ad4"
comprobar_firma() {  # $1 = carpeta con SHA256SUMS.nuevo, SHA256SUMS.firma.nuevo y nint_codigo_firmado.py.nuevo
  local real; real="$( (shasum -a 256 "$1/nint_codigo_firmado.py.nuevo" 2>/dev/null || sha256sum "$1/nint_codigo_firmado.py.nuevo") | awk '{print $1}')"
  case " $VERIF_SHA " in *" $real "*) ;; *) false ;; esac || falla "$(t 'el verificador de firmas descargado no es el esperado' 'the downloaded signature checker is not the expected one')"
  mkdir -p "$1/datos"
  "$PYBASE" -I "$1/nint_codigo_firmado.py.nuevo" verificar "$1/SHA256SUMS.nuevo" "$1/SHA256SUMS.firma.nuevo" --estado "$1/datos/codigo-serie" >/dev/null \
    || falla "$(t 'la lista de huellas no lleva una firma válida de NINT: no se instala nada' 'the file list is not signed with the NINT key: nothing was installed')"
}

case "$SO" in
  Darwin) DIR="$HOME/Library/NINT-nodo" ;;
  Linux)  DIR="${XDG_DATA_HOME:-$HOME/.local/share}/nint-nodo" ;;
  *) falla "$(t "sistema no soportado ($SO): solo Linux y Mac (en Windows, la app de Microsoft Store)" "unsupported system ($SO): Linux and Mac only (on Windows, use the Microsoft Store app)")" ;;
esac
[ "$(id -u)" != 0 ] || falla "$(t 'ejecútalo como tu usuario normal, sin sudo (pedirá la contraseña solo si hace falta)' 'run it as your normal user, without sudo (it asks for your password only if needed)')"

say "$(t '0/6 Red NINT' '0/6 NINT network')"
RED="$(bajar "$URL/v1/red" 2>/dev/null)" || falla "$(t "no se pudo conectar con $URL" "could not reach $URL")"
CID="$(printf '%s' "$RED" | sed -n 's/.*"chain_id": *"\([^"]*\)".*/\1/p')"
if [ "$CID" = "$PILOTO" ] && [ -z "${NINT_PERMITIR_PILOTO:-}" ]; then
  falla "$(t 'la red NINT abre en unas horas; vuelve a lanzar esta misma línea más tarde (nada ha cambiado en tu equipo)' 'the NINT network opens in a few hours; run this same line again later (nothing was changed on your computer)')"
fi
echo "  $URL ($CID)"

say "$(t '1/6 Lo que necesita tu sistema' '1/6 What your system needs')"
PYBASE=""
for c in python3.14 python3.13 python3.12 python3.11 python3.10 python3; do
  if command -v "$c" >/dev/null 2>&1 && "$c" -c 'import sys,venv; sys.exit(0 if sys.version_info >= (3,10) else 1)' 2>/dev/null; then PYBASE="$(command -v "$c")"; break; fi
done
if [ "$SO" = Linux ]; then
  # Debian/Ubuntu traen Python sin «venv» (python3-venv) y a veces sin zstd (lo pide el instalador de Ollama).
  FALTA=""
  if [ -z "$PYBASE" ] || ! "$PYBASE" -c 'import ensurepip' 2>/dev/null; then FALTA="python"; fi
  if ! command -v ollama >/dev/null 2>&1 && ! command -v zstd >/dev/null 2>&1; then FALTA="$FALTA zstd"; fi
  # Con escritorio, la ventana del nodo (nint_ventana_linux.py) usa Tk, que en muchas distribuciones va aparte.
  ESCRI=""; [ -n "${DISPLAY:-}${WAYLAND_DISPLAY:-}" ] && ESCRI=1
  if [ -n "$ESCRI" ] && { [ -z "$PYBASE" ] || ! "$PYBASE" -c 'import tkinter' 2>/dev/null; }; then FALTA="$FALTA tk"; fi
  if [ -n "$FALTA" ]; then
    TKP=""
    if command -v apt-get >/dev/null 2>&1; then
      PV="python3-venv"; [ -n "$PYBASE" ] && PV="python$("$PYBASE" -c 'import sys;print(f"{sys.version_info[0]}.{sys.version_info[1]}")')-venv"
      case "$FALTA" in *tk*) TKP=" python3-tk";; esac
      PAQ=""; case "$FALTA" in python*) PAQ="python3 $PV";; esac; case "$FALTA" in *zstd*) PAQ="$PAQ zstd";; esac; PAQ="$PAQ$TKP"
      INST="sudo DEBIAN_FRONTEND=noninteractive apt-get install -y -qq $PAQ"; PRE="sudo apt-get update -qq"
    elif command -v dnf >/dev/null 2>&1; then case "$FALTA" in *tk*) TKP=" python3-tkinter";; esac; INST="sudo dnf install -y python3 zstd$TKP"; PRE=":"
    elif command -v pacman >/dev/null 2>&1; then case "$FALTA" in *tk*) TKP=" tk";; esac; INST="sudo pacman -S --needed --noconfirm python zstd$TKP"; PRE=":"
    elif command -v zypper >/dev/null 2>&1; then case "$FALTA" in *tk*) TKP=" python3-tk";; esac; INST="sudo zypper -n install python3 zstd$TKP"; PRE=":"
    else falla "$(t 'faltan Python 3.10+ (con venv) y zstd; instálalos y vuelve a lanzar la línea' 'Python 3.10+ (with venv) and zstd are missing; install them and run the line again')"; fi
    echo "  $(t 'Se instalará:' 'Installing:') $INST"
    if [ -n "$ES" ]; then echo "  (puede pedir la contraseña de tu equipo)"; else echo "  (it may ask for your computer password)"; fi
    con_tty bash -c "$PRE && $INST" || true
    PYBASE=""
    for c in python3.14 python3.13 python3.12 python3.11 python3.10 python3; do
      if command -v "$c" >/dev/null 2>&1 && "$c" -c 'import sys,venv,ensurepip; sys.exit(0 if sys.version_info >= (3,10) else 1)' 2>/dev/null; then PYBASE="$(command -v "$c")"; break; fi
    done
  fi
fi
[ -n "$PYBASE" ] || falla "$(t "hace falta Python 3.10 o más nuevo con venv (Mac: 'xcode-select --install'; Ubuntu/Debian: 'sudo apt install python3-venv')" "Python 3.10 or newer with venv is needed (Mac: 'xcode-select --install'; Ubuntu/Debian: 'sudo apt install python3-venv')")"
echo "  $PYBASE"

say "$(t '2/6 Ollama (el programa que ejecuta el modelo)' '2/6 Ollama (the program that runs the model)')"
if ! command -v ollama >/dev/null 2>&1 && [ ! -x /Applications/Ollama.app/Contents/Resources/ollama ]; then
  if [ "$SO" = Darwin ]; then
    T="$(mktemp -d)"; curl -fsSL -o "$T/Ollama.zip" https://ollama.com/download/Ollama-darwin.zip
    ditto -x -k "$T/Ollama.zip" /Applications/ && rm -rf "$T"
  else
    # Misma versión que las apps (0.40.21). Después, el nodo usa su propio Ollama en esa versión (nint_ollama_propio),
    # sin root, y lo pone al día solo cuando la red cambie de versión: este es solo el de arranque y de reserva.
    echo "  $(t 'Instalador oficial de ollama.com (puede pedir la contraseña de tu equipo)' 'Official installer from ollama.com (it may ask for your computer password)')"
    T="$(mktemp)"; curl -fsSL -o "$T" https://ollama.com/install.sh && OLLAMA_VERSION=0.40.21 con_tty sh "$T" || { rm -f "$T"; falla "$(t 'no se pudo instalar Ollama' 'Ollama could not be installed')"; }; rm -f "$T"
  fi
fi
OLLAMA="$(command -v ollama || echo /Applications/Ollama.app/Contents/Resources/ollama)"
if ! curl -fsS http://127.0.0.1:11434/api/version >/dev/null 2>&1; then
  if [ "$SO" = Darwin ]; then open -g -a Ollama || true; else (nohup "$OLLAMA" serve >/dev/null 2>&1 &) ; fi
  for _ in $(seq 1 30); do curl -fsS http://127.0.0.1:11434/api/version >/dev/null 2>&1 && break; sleep 2; done
fi
curl -fsS http://127.0.0.1:11434/api/version >/dev/null 2>&1 || falla "$(t 'Ollama no arranca; ábrelo una vez a mano y vuelve a lanzar el instalador' 'Ollama does not start; open it once by hand and run the installer again')"
echo "  $("$OLLAMA" --version 2>/dev/null | tail -1)"

say "$(t "3/6 Modelo $MODELO (unos 1 GB, solo la primera vez)" "3/6 Model $MODELO (about 1 GB, only the first time)")"
"$OLLAMA" pull "$MODELO"

say "$(t '4/6 Programa del nodo (comprobado con la firma de NINT)' '4/6 Node program (checked against the NINT signature)')"
mkdir -p "$DIR/datos"; chmod 700 "$DIR"
bajar -o "$DIR/SHA256SUMS.nuevo" "$URL/archivos/SHA256SUMS" || falla "$(t 'no se pudo descargar' 'could not download') SHA256SUMS"
bajar -o "$DIR/SHA256SUMS.firma.nuevo" "$URL/archivos/SHA256SUMS.firma" || falla "$(t 'no se pudo descargar' 'could not download') SHA256SUMS.firma"
bajar -o "$DIR/nint_codigo_firmado.py.nuevo" "$URL/archivos/nint_codigo_firmado.py" || falla "$(t 'no se pudo descargar' 'could not download') nint_codigo_firmado.py"
comprobar_firma "$DIR"
# Lo fijo y, además, todo módulo del nodo (nint_*.py) que publique la red: p. ej. nint_presta.py (prestar memoria).
FICHEROS="$(printf '%s\n' nint_nodo.py nint_enlace.py nint_escalada.py nint_tesoreria.py nint_generador.py nint_generador_ia.py nint_motor.py nint_policy_v2.py casos.json modelos.json ciclo-nodo.sh $(awk '$2 ~ /^nint_[a-z0-9_]+\.py$/ {print $2}' "$DIR/SHA256SUMS.nuevo") | sort -u | tr '\n' ' ')"
for f in $FICHEROS; do
  bajar -o "$DIR/$f.nuevo" "$URL/archivos/$f" || falla "$(t 'no se pudo descargar' 'could not download') $f"
done
( cd "$DIR" && for f in $FICHEROS; do
    esperado="$(awk -v f="$f" '$2==f {print $1}' SHA256SUMS.nuevo)"
    real="$( (shasum -a 256 "$f.nuevo" 2>/dev/null || sha256sum "$f.nuevo") | awk '{print $1}')"
    [ -n "$esperado" ] && [ "$esperado" = "$real" ] || { echo "huella distinta / hash mismatch: $f" >&2; exit 1; }
  done ) || falla "$(t 'un fichero descargado no coincide con su huella' 'a downloaded file does not match its hash')"
for f in $FICHEROS SHA256SUMS SHA256SUMS.firma; do mv "$DIR/$f.nuevo" "$DIR/$f"; done
[ -f "$DIR/nint_codigo_firmado.py.nuevo" ] && mv "$DIR/nint_codigo_firmado.py.nuevo" "$DIR/nint_codigo_firmado.py"
chmod 700 "$DIR/ciclo-nodo.sh"
echo "$URL" > "$DIR/url"
[ -x "$DIR/venv/bin/python" ] || "$PYBASE" -m venv "$DIR/venv" || falla "$(t 'no se pudo crear el entorno de Python (venv)' 'could not create the Python environment (venv)')"
"$DIR/venv/bin/python" -m pip install -q --disable-pip-version-check --only-binary=:all: "cryptography>=42,<52" certifi \
  || falla "$(t 'no se pudieron instalar las bibliotecas de Python' 'could not install the Python libraries')"
# numpy: para ayudar a entrenar al atacante IA (nint_entrena), solo estas ruedas exactas de PyPI. Opcional: si no hay rueda para este equipo, el nodo funciona
# igual y ciclo-nodo.sh lo reintenta una vez al día.
cat > "$DIR/numpy-requisitos.txt" <<'N'
numpy==2.2.6 ; python_version < '3.14' --hash=sha256:efd28d4e9cd7d7a8d39074a4d44c63eda73401580c5c76acda2ce969e0a38e83 --hash=sha256:fc7b73d02efb0e18c000e9ad8b83480dfcd5dfd11065997ed4c6747470ae8915 --hash=sha256:74d4531beb257d2c3f4b261bfb0fc09e0f9ebb8842d82a7b4209415896adc680 --hash=sha256:8fc377d995680230e83241d8a96def29f204b5782f371c532579b4f20607a289 --hash=sha256:b64d8d4d17135e00c8e346e0a738deb17e754230d7e0810ac5012750bbd85a5a --hash=sha256:ba10f8411898fc418a521833e014a77d3ca01c15b0c6cdcce6a0d2897e6dbbdf --hash=sha256:bd48227a919f1bafbdda0583705e547892342c26fb127219d60a5c36882609d1 --hash=sha256:9551a499bf125c1d4f9e250377c1ee2eddd02e01eac6644c080162c0c51778ab --hash=sha256:f2618db89be1b4e05f7a1a847a9c1c0abd63e63a1607d892dd54668dd92faf87 --hash=sha256:fd83c01228a688733f1ded5201c678f0c53ecc1006ffbc404db9f7a899ac6249 --hash=sha256:37c0ca431f82cd5fa716eca9506aefcabc247fb27ba69c5062a6d3ade8cf8f49 --hash=sha256:fe27749d33bb772c80dcd84ae7e8df2adc920ae8297400dabec45f0dedb3f6de --hash=sha256:f92729c95468a2f4f15e9bb94c432a9229d0d50de67304399627a943201baa2f --hash=sha256:1bc23a79bfabc5d056d106f9befb8d50c31ced2fbc70eedb8155aec74a45798f --hash=sha256:e3143e4451880bed956e706a3220b4e5cf6172ef05fcc397f6f36a550b1dd868 --hash=sha256:b4f13750ce79751586ae2eb824ba7e1e8dba64784086c98cdbbcc6a42112ce0d
numpy==2.3.5 ; python_version >= '3.14' --hash=sha256:727fd05b57df37dc0bcf1a27767a3d9a78cbbc92822445f32cc3436ba797337b --hash=sha256:fffe29a1ef00883599d1dc2c51aa2e5d80afe49523c261a74933df395c15c520 --hash=sha256:8f7f0e05112916223d3f438f293abf0727e1181b5983f413dfa2fefc4098245c --hash=sha256:2e2eb32ddb9ccb817d620ac1d8dae7c3f641c1e5f55f531a33e8ab97960a75b8
N
"$DIR/venv/bin/python" -m pip install -q --disable-pip-version-check --no-deps --only-binary=:all: --require-hashes \
  -r "$DIR/numpy-requisitos.txt" 2>/dev/null || true

say "$(t '5/6 Clave del nodo y alta en la red' '5/6 Node key and joining the network')"
[ -f "$DIR/nodo.json" ] || cat > "$DIR/nodo.json" <<J
{"nodo": "nuevo", "dir": "datos", "casos": "casos.json", "modelos": "modelos.json",
 "por_ciclo": 2, "verificar_por_ciclo": 4, "umbral": 1.2, "pares_archivo": "pares.json"}
J
PUB="$("$DIR/venv/bin/python" "$DIR/nint_nodo.py" --config "$DIR/nodo.json" clave)"
"$DIR/venv/bin/python" - "$DIR/nodo.json" "$PUB" <<'P'
import json, sys
p, pub = sys.argv[1], sys.argv[2]
c = json.load(open(p)); c["nodo"] = pub[:16]; open(p, "w").write(json.dumps(c, indent=1))
P
"$DIR/venv/bin/python" "$DIR/nint_enlace.py" --config "$DIR/nodo.json" --url "$URL" alta >/dev/null 2>>"$DIR/datos/instalar.log" \
  && echo "  $(t 'Alta pedida.' 'Join request sent.')" || echo "  $(t '(el alta se reintentará; el nodo ya puede trabajar)' '(joining will be retried; the node can already work)')"
# Invitación: quien te invitó recibe el 5 % de lo que cobre tu nodo (sale de tu parte, la red no crea NINT
# extra). Solo se puede decir ahora y no se cambia. NINT_CODIGO=xxxxxxxx lo da sin preguntar.
COD="${NINT_CODIGO:-}"
if [ -z "$COD" ] && [ ! -f "$DIR/datos/invitacion-preguntada" ] && hay_tty; then
  for _ in 1 2 3; do
    printf '  %s' "$(t '¿Te invitó alguien a NINT? Escribe su código de invitación (8 letras) o pulsa Enter si nadie: ' 'Did someone invite you to NINT? Type their invite code (8 characters) or press Enter if not: ')"
    read -r COD < /dev/tty || break
    COD="$(printf '%s' "$COD" | tr -cd 'A-Za-z0-9_-')"
    [ -z "$COD" ] && break
    "$DIR/venv/bin/python" "$DIR/nint_enlace.py" --config "$DIR/nodo.json" --url "$URL" invitado --por "$COD" >/dev/null 2>&1 \
      && { echo "  $(t 'Invitación guardada.' 'Invite saved.')"; COD=""; break; }
    echo "  $(t 'Ese código no vale. Revísalo y vuelve a escribirlo (o Enter para seguir sin código).' 'That code is not valid. Check it and type it again (or press Enter to continue without one).')"
  done
  touch "$DIR/datos/invitacion-preguntada"
elif [ -n "$COD" ]; then
  COD="$(printf '%s' "$COD" | tr -cd 'A-Za-z0-9_-')"
  "$DIR/venv/bin/python" "$DIR/nint_enlace.py" --config "$DIR/nodo.json" --url "$URL" invitado --por "$COD" >/dev/null 2>&1 \
    && echo "  $(t 'Invitación guardada.' 'Invite saved.')" || echo "  $(t "El código $COD no vale: el nodo sigue sin invitación." "Invite code $COD is not valid: the node continues without one.")"
  touch "$DIR/datos/invitacion-preguntada"
fi

say "$(t '6/6 Trabajo en segundo plano cada 20 minutos' '6/6 Background work every 20 minutes')"
# desinstalar.sh: para el trabajo y, si se pide, borra la carpeta del nodo (con su llave). Ollama se queda.
cabecera_des() {   # el borrado va en un «trap EXIT»: ciclo-nodo.sh añade al final sus propias líneas de parada
  cat <<D
#!/bin/bash
# Uninstall the NINT node / Desinstalar el nodo NINT.   bash $DIR/desinstalar.sh [--todo|--all]
D
  printf 'D=%q\n' "$DIR"
  cat <<'D'
case "${LC_ALL:-${LC_MESSAGES:-${LANG:-en}}}" in es*) ES=1 ;; *) ES= ;; esac
B=""; case "${1:-}" in --todo|--all) B=1 ;; esac
fin() {
  pkill -f "$D/ciclo-nodo.sh" 2>/dev/null; pkill -f "$D/nint_" 2>/dev/null
  rm -f "${XDG_DATA_HOME:-$HOME/.local/share}/applications/nint.desktop"
  U="${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user"
  [ -f "$U/nint-presta-vigia.timer" ] && { rm -f "$U"/nint-presta-vigia.*; systemctl --user daemon-reload 2>/dev/null; }
  if [ -z "$B" ] && ( : < /dev/tty ) 2>/dev/null; then
    if [ -n "$ES" ]; then printf '¿Borrar también la carpeta del nodo, con su llave? Lo ganado va unido a esa llave: guarda una copia si lo quieres. [s/N] '
    else printf 'Also delete the node folder, including its key? What it earned is tied to that key: keep a copy if you want it. [y/N] '; fi
    read -r R < /dev/tty; case "$R" in s|S|y|Y|si|sí|yes) B=1 ;; esac
  fi
  if [ -n "$B" ]; then rm -rf "$D"; [ -n "$ES" ] && echo "Nodo NINT parado y borrado." || echo "NINT node stopped and removed."
  else [ -n "$ES" ] && echo "Nodo parado. La llave sigue en $D/datos/clave.pem." || echo "Node stopped. Its key is still in $D/datos/clave.pem."; fi
  [ -n "$ES" ] && echo "Ollama sigue instalado (es un programa aparte)." || echo "Ollama is still installed (it is a separate program)."
}
trap fin EXIT
D
}
if [ -n "${NINT_SIN_PROGRAMAR:-}" ]; then
  echo "  (prueba: sin programar)"; { cabecera_des; } > "$DIR/desinstalar.sh"
elif [ "$SO" = Darwin ]; then
  PL="$HOME/Library/LaunchAgents/org.nint.nodo-red.plist"; mkdir -p "$HOME/Library/LaunchAgents"
  cat > "$PL" <<P
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>Label</key><string>org.nint.nodo-red</string>
  <key>ProgramArguments</key><array><string>/bin/bash</string><string>$DIR/ciclo-nodo.sh</string></array>
  <key>StartInterval</key><integer>1200</integer>
  <key>RunAtLoad</key><true/>
  <key>ProcessType</key><string>Background</string>
  <key>LowPriorityIO</key><true/>
  <key>Nice</key><integer>10</integer>
  <key>StandardOutPath</key><string>$DIR/datos/ciclo.log</string>
  <key>StandardErrorPath</key><string>$DIR/datos/ciclo.log</string>
</dict></plist>
P
  launchctl bootout "gui/$(id -u)/org.nint.nodo-red" 2>/dev/null || true
  launchctl bootstrap "gui/$(id -u)" "$PL"
  { cabecera_des; printf 'launchctl bootout gui/$(id -u)/org.nint.nodo-red 2>/dev/null; launchctl bootout gui/$(id -u)/org.nint.presta-vigia 2>/dev/null; rm -f %q %q\n' "$PL" "$HOME/Library/LaunchAgents/org.nint.presta-vigia.plist"; } > "$DIR/desinstalar.sh"
elif command -v systemctl >/dev/null 2>&1 && systemctl --user show-environment >/dev/null 2>&1; then
  U="${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user"; mkdir -p "$U"
  printf '[Unit]\nDescription=Nodo NINT\n[Service]\nType=oneshot\nNice=10\nIOSchedulingClass=idle\nExecStart=/bin/bash %s/ciclo-nodo.sh\n' "$DIR" > "$U/nint-nodo-red.service"
  # Sin «Persistent=true»: con él, si la sesión se abre más de 2 min después de encender, systemd no lanza ninguna ronda.
  printf '[Unit]\nDescription=Nodo NINT cada 20 minutos\n[Timer]\nOnBootSec=2min\nOnUnitActiveSec=20min\n[Install]\nWantedBy=timers.target\n' > "$U/nint-nodo-red.timer"
  systemctl --user daemon-reload && systemctl --user enable --now nint-nodo-red.timer
  # Que trabaje también tras reiniciar sin iniciar sesión (en un escritorio normal no pide contraseña).
  loginctl enable-linger "$(id -un)" 2>/dev/null || true
  { cabecera_des; printf 'systemctl --user disable --now nint-nodo-red.timer nint-presta-vigia.timer 2>/dev/null; rm -f %q/nint-nodo-red.*; systemctl --user daemon-reload 2>/dev/null\n' "$U"; } > "$DIR/desinstalar.sh"
else
  ( crontab -l 2>/dev/null | grep -v nint-nodo/ciclo-nodo.sh || true; echo "@reboot sleep 120; nice -n 10 /bin/bash $DIR/ciclo-nodo.sh"; echo "*/20 * * * * nice -n 10 /bin/bash $DIR/ciclo-nodo.sh" ) | crontab - \
    || falla "$(t 'no hay systemd de usuario ni cron para programar el trabajo' 'there is neither a systemd user session nor cron to schedule the work')"
  { cabecera_des; printf '%s\n' "crontab -l 2>/dev/null | grep -v 'nint-nodo/ciclo-nodo.sh' | grep -v 'nint_presta.py vigia' | crontab -"; } > "$DIR/desinstalar.sh"
fi
chmod 700 "$DIR/desinstalar.sh"
# Primer ciclo ya, en segundo plano, para no esperar 20 minutos.
[ -n "${NINT_SIN_PROGRAMAR:-}" ] || ( nohup nice -n 10 /bin/bash "$DIR/ciclo-nodo.sh" >/dev/null 2>&1 & )

# Ventana del nodo (Linux con escritorio): «NINT» en el menú de aplicaciones y se abre ya. Llega con la lista firmada.
VENTANA=""
if [ "$SO" = Linux ] && [ -f "$DIR/nint_ventana_linux.py" ] && [ -z "${NINT_SIN_PROGRAMAR:-}" ]; then
  if "$DIR/venv/bin/python" "$DIR/nint_ventana_linux.py" instalar >>"$DIR/datos/instalar.log" 2>&1 && [ -f "${XDG_DATA_HOME:-$HOME/.local/share}/applications/nint.desktop" ]; then
    VENTANA=1; touch "$DIR/datos/menu-instalado"
    [ -n "${DISPLAY:-}${WAYLAND_DISPLAY:-}" ] && ( cd "$DIR" && setsid nohup "$DIR/venv/bin/python" "$DIR/nint_ventana_linux.py" >/dev/null 2>&1 & )
  fi
fi

say "$(t 'Listo. Tu nodo NINT está instalado y trabaja solo.' 'Done. Your NINT node is installed and works on its own.')"
[ -n "$VENTANA" ] && echo "  $(t 'Ventana del nodo: busca «NINT» en tus aplicaciones (cerrarla no para el nodo).' 'Node window: look for “NINT” in your applications (closing it does not stop the node).')"
echo "  $(t 'Clave pública del nodo:' 'Node public key:') $PUB"
echo "  $(t 'Tu código de invitación:' 'Your invite code:') $(printf %.8s "$PUB")"
echo "  $(t 'Mira tu nodo:' 'See your node:') $URL/$(t 'es/mi-nodo' 'my-node')#$PUB"
echo "  $(t 'El alta entra sola en la próxima hora; desde entonces el trabajo del nodo cuenta.' 'It joins within the next hour; from then on the node’s work counts.')"
echo "  $(t 'Registro:' 'Log:') $DIR/datos/ciclo.log"
echo "  $(t 'Desinstalar:' 'Uninstall:') bash $DIR/desinstalar.sh"
