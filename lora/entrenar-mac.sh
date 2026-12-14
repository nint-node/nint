#!/bin/zsh
# Entrenador del atacante que se automejora (nodo/nint_rsi.py), para un Mac con Apple Silicon.
# Lo lanza un LaunchAgent cada pocas horas; casi siempre sale sin hacer nada. Solo entrena si:
#   - el servidor lo pide (rsi.json: lecciones.entrenar = true: hay lecciones nuevas y ningún aspirante en prueba),
#   - el Mac está enchufado o con batería >= 50 %, con memoria libre (>= 40 %), y no ha entrenado en 20 h.
# Entrena con prioridad baja (núcleos de eficiencia) y se corta solo si la memoria baja del 15 % o, sin
# cargador, la batería baja del 40 % (la misma regla que el nodo).
# Variables (en ~/.nint-rsi.env, fuera del repositorio):
#   NINT_REMOTE   orden que ejecuta un comando en el servidor por ssh (p. ej. un script "remote")
#   NINT_RSI_DIR  carpeta atacante/rsi de la red en el servidor
#   NINT_LORA     carpeta con .venv (mlx-lm + gguf), modelos/Qwen3-1.7B-4bit, nint_rsi.py y nint_rsi_entrenar.py
set -u
source "$HOME/.nint-rsi.env" || exit 1
LOG="$HOME/Library/Logs/NINT-rsi.log"; T="$NINT_LORA/trabajo"; MARCA="$NINT_LORA/ultimo-entrenamiento"
log() { echo "$(date '+%F %T') $*" >> "$LOG"; }
libre() { memory_pressure -Q 2>/dev/null | sed -nE 's/.*percentage: ([0-9]+)%.*/\1/p'; }
mkdir -p "$T"
# cerrojo (macOS no trae flock): una sola ejecución; uno de más de 3 h es de un corte y se quita
C="$T/cerrojo.d"
[[ -d "$C" && $(( $(date +%s) - $(stat -f %m "$C") )) -gt 10800 ]] && rmdir "$C"
mkdir "$C" 2>/dev/null || exit 0
trap 'rmdir "$C" 2>/dev/null' EXIT
bateria() { pmset -g batt | grep -Eo "[0-9]+%" | head -1 | tr -d %; }
enchufado() { pmset -g batt | grep -q "AC Power"; }
B=$(bateria); enchufado || [[ -z "$B" ]] || (( B >= 50 )) || exit 0
[[ -e "$MARCA" && $(( $(date +%s) - $(stat -f %m "$MARCA") )) -lt 72000 ]] && exit 0
(( $(libre) >= 40 )) || exit 0
# el Mac presta memoria a un modelo partido (Qwen 4 / atacante): ni modelos ni entrenamientos mientras tanto
prestando() { pgrep -qf "ggml-rpc-server|rpc-server|llama-server"; }
prestando && { log "no entreno: el Mac está prestando memoria"; exit 0; }

"$NINT_REMOTE" "cat '$NINT_RSI_DIR/rsi.json'" > "$T/rsi.json" 2>/dev/null || { log "sin conexión con el servidor"; exit 0; }
PEDIDO=$("$NINT_LORA/.venv/bin/python" -c "import json,sys;l=json.load(open(sys.argv[1]))['lecciones'];print(l['sha256'] if l.get('entrenar') else '')" "$T/rsi.json")
# modelo base a entrenar (escalera): el de siempre, o el repositorio MLX del modelo más grande que pide la red
MLX=$("$NINT_LORA/.venv/bin/python" -c "import json,sys;print(json.load(open(sys.argv[1]))['lecciones'].get('mlx') or 'modelos/Qwen3-1.7B-4bit')" "$T/rsi.json")
[[ -n "$PEDIDO" ]] || exit 0
"$NINT_REMOTE" "cat '$NINT_RSI_DIR/lecciones.jsonl'" > "$T/lecciones.jsonl" || { log "no bajan las lecciones"; exit 0; }
[[ "$(shasum -a 256 "$T/lecciones.jsonl" | cut -d' ' -f1)" == "$PEDIDO" ]] || { log "lecciones cambiadas a medias; otra vez luego"; exit 0; }

log "entrenando con $(wc -l < "$T/lecciones.jsonl") lecciones ($PEDIDO)"
rm -rf "$T/salida"
( cd "$NINT_LORA" && exec taskpolicy -b nice -n 15 caffeinate -i .venv/bin/python nint_rsi_entrenar.py \
    --modelo-mlx "$MLX" --lecciones "$T/lecciones.jsonl" --salida "$T/salida" \
    --config "$T/rsi.json" --max-segundos 5400 ) >> "$LOG" 2>&1 &
PID=$!
while kill -0 $PID 2>/dev/null; do
  sleep 20
  L=$(libre); if [[ -n "$L" ]] && (( L < 15 )); then kill $PID; log "PARADO: memoria libre $L %"; fi
  B=$(bateria); if ! enchufado && [[ -n "$B" ]] && (( B < 40 )); then kill $PID; log "PARADO: batería $B %"; fi
  if prestando; then kill $PID; log "PARADO: el Mac empieza a prestar memoria"; fi
done
wait $PID; R=$?
(( R == 0 )) || { log "el entrenamiento falló ($R)"; touch "$MARCA"; exit 0; }
G=$(ls "$T/salida"/*.gguf 2>/dev/null | head -1); J="${G%.gguf}.json"
[[ -f "$G" && -f "$J" ]] || { log "sin adaptador"; exit 0; }
N=$(basename "$G")
# primero el adaptador y después su .json: el servidor solo coge los que tienen .json
"$NINT_REMOTE" "mkdir -p '$NINT_RSI_DIR/entrantes' && cat > '$NINT_RSI_DIR/entrantes/$N.parte' && mv '$NINT_RSI_DIR/entrantes/$N.parte' '$NINT_RSI_DIR/entrantes/$N'" < "$G" \
  && "$NINT_REMOTE" "cat > '$NINT_RSI_DIR/entrantes/${N%.gguf}.json'" < "$J" \
  && { touch "$MARCA"; log "adaptador subido: $N"; } || log "no se pudo subir el adaptador"
