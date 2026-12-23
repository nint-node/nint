# Copia cifrada de la red definitiva (nint-1). BORRADOR, sin instalar

Hoy la copia diaria (operacion/recuperacion/nint_respaldo.py) solo cubre /var/lib/nint, el banco de pruebas de antes
del piloto. De nint-1 solo hay fuera del servidor la cadena, que también tiene el validador de Miguel.

## Qué se perdería si el servidor muere
1. Las llaves del validador y del firmante del servidor. Con 2 validadores, perderlas para la red para siempre.
2. El buzón: altas, registros, reclamos, fichas y pendientes.
3. Las épocas: pendientes, generador, red.json y lo aprendido por el atacante.
4. La configuración: /etc, /opt/nint-nodo (lo servido) y la web.

## Cómo funciona
- `nint_copia_def.py llave DIR`, una sola vez, en el Mac. Crea la llave pública (va al servidor) y 3 trozos para
  Sebastian, Miguel y Liv. Hacen falta 2 para abrir una copia. La llave privada entera no queda guardada.
  La carpeta se borra después de repartir los trozos.
- `respaldo-def.sh`, cada día por temporizador: tar + gzip + cifrado con la llave pública, y copia al servidor de
  Miguel (usuario sin shell). Se guardan 7 días. Ni el servidor ni el de Miguel ni Sebastian solo pueden leerla.
- `restaurar-def.sh COPIA TROZO TROZO DESTINO`: deja la llave del validador aparte, en llaves-NO-ARRANCAR/, con
  los pasos para no firmar doble (apagar de verdad el viejo y poner la altura actual en priv_validator_state.json).
- Ensayo: `python3 nint_copia_def.py probar`, y el de punta a punta con carpetas falsas. Los dos OK el 23 dic.

## Falta
- Confirmar las rutas en el servidor (lectura) y el tamaño.
- Usuario de copias en el servidor de Miguel, con su permiso.
- Instalar, con el sí de Sebastian.
- Primero, aparte: copia de las dos llaves que no se pueden recuperar, con el mismo cifrado.
