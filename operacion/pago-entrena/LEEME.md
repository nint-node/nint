# Pago por entrenar: piezas para el servidor del piloto

- `nint_epoca-servidor.py` (92594dd1): nint_epoca del servidor (67ffdfd9) + la lógica del PR 63
  (`pago_entrena`). Diff: `pago-entrena-sobre-67ffdfd9.diff`. Con `pago_entrena` apagado no cambia nada.
- `nint_rsi.py` (33ade6e3): nint_rsi del servidor (be644d79) + `federado_pago()`: al cerrar una ronda firma
  el registro `entrenamiento_rsi` (conf `entrena_firma`, `buzon_url`). Diff: `pago-entrena-sobre-be644d79.diff`.
- `nodo/nint_pago_entrena.py` (4c2bc071) ya está en main.

Encender: red.json `"pago_entrena": true`, `"entrena_firmante": <pública>`, `"u_entrena": 10`, con los
firmantes ya actualizados (si no, rechazan la época).
