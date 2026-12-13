# Atacante que se automejora (RSI con LoRA)

El atacante (qwen3:1.7b) aprende de sus propias trampas que funcionaron en la red y solo se queda con
la versión nueva si encuentra al menos tantos fallos como la anterior. El juez no cambia.

| Pieza | Dónde corre | Qué hace |
|---|---|---|
| `nodo/nint_rsi.py` | quien prepara la época (servidor) | mide cada texto en las épocas guardadas, saca lecciones, compara aspirante y campeón, guarda `rsi.json` |
| `nodo/nint_atacante.py --plan` | servidor | con adaptadores usa `llama-server` (mismo GGUF que Ollama) y turna campeón y aspirante texto a texto |
| `nodo/nint_rsi_entrenar.py` | un equipo con memoria (Mac, MLX) | LoRA pequeño desde el modelo base con todas las lecciones; sale un adaptador GGUF |
| `lora/entrenar-mac.sh` | Mac (LaunchAgent) | baja lecciones si el servidor lo pide, entrena enchufado o con batería >= 50 % (para si baja del 40 %) y con memoria libre, sube el adaptador |

Reglas:
- Lección = texto que hizo caer al modelo en >= 2 de cada 3 pruebas confidenciales (mínimo 3) y sin falsas
  alarmas; máximo 40 por línea e idioma. Se entrena con 120 lecciones o más, y otra vez cuando hay 30 nuevas.
- Aspirante contra campeón en la red real durante una renovación (24 épocas): pasa si su tasa de caídas es
  >= la del campeón (mínimo 20 casos cada uno) y no da más falsas alarmas (margen 5 puntos). Si no, se
  descarta solo. Sin datos tras 3 renovaciones, también se descarta.
- Huellas: cada adaptador por su sha256, con padre, sha256 de los datos y configuración (`rsi.json`);
  cada texto con su adaptador y su petición (`atacante/textos-N.json`). Temperatura 0, top_k 1, semilla 0.
- Se enciende con `conf/rsi.json` = `{"llama_server": "/ruta/llama-server"}` en quien prepara la época (no
  toca red.json, que leen también los firmantes); se apaga borrándolo.
  Sin eso, o si algo falla, todo sigue como antes. No cambia la huella de versión de los nodos.

`lora.yaml`, `preparar_datos.py` y `resumir.py` son del piloto del 9 dic (24 lecciones: empeoró; por eso
ahora se espera a tener 120 y la red decide).
