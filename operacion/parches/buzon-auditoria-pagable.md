# Buzón de la red definitiva: respuestas partidas pagables

El buzón que sirve nint.ch (`/opt/nint-nodo/nint_buzon.py`, 699d1d09) no es el de `nodo/nint_buzon.py` de main:
tiene la ruta `POST /v1/auditoria-partida`, que main no tiene. Por eso el cambio va aquí como parche y no como
cambio en `nodo/`.

Qué hace: el auditor de Qwen 4 (`nodo/nint_auditoria_partida.py`, 9c0971d6) firma cada caso como
`"tipo": "respuesta", "partido": true` cuando `/v1/red` trae `"pago_partido": true`, y lo sube a
`/v1/auditoria-partida`. Ese manejador solo admitía `auditoria_partida` y `auditoria_preprint` y lo guardaba aparte,
fuera de las épocas. Con el parche, si la red paga el modelo partido, esas filas pasan por `registros()`, igual que
`/v1/registros`, y quedan en `publico/`, donde las lee la época. El resto, como antes. Sin `pago_partido`, nada cambia.

Probado el 19-12-2026, con una copia y filas falsas: sin pago, igual que el servido; con pago, la respuesta va a
`publico/`; un cuerpo mixto reparte cada fila a su sitio; una repetida cuenta como repetida.
Instalado el 19-12-2026 a las 08:31 UTC (fa012a4f), con copia previa en `/root/respaldo-buzon-pagable-20261219`.
