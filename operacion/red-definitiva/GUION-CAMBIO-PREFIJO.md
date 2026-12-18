# Cambio de direcciones cosmos1… → nint1… en nint-1 (guion)

Rama `prefijo-nint` (commit b52ef96 en nint-node/nint). Ensayo local `operacion/red-definitiva/ensayo_prefijo.py`: 20/20 OK.
Ensayo con una copia de los datos reales (18 dic, por RC, solo lectura): altura 59594; el app_hash exportado coincide con el del bloque 59595; 0 direcciones cosmos1 sin pasar; estado de 17 KB (acc 26, bank 22, ibc 6, nint 85, transfer 2).

## Qué no cambia
- chain_id sigue siendo `nint-1`. La altura sigue (de N a N+1). Las épocas siguen su numeración.
- Llaves, saldos, depósitos, invitaciones y reclamos: los mismos 20 bytes por cuenta.
- Códigos de reclamo viejos (firmados con `cosmos1…`) siguen valiendo en la cadena y en el buzón.

## Antes (sin parar nada)
1. Compilar nintred de `prefijo-nint` (estático, linux/amd64) y publicarlo en `https://nint.ch/descargas/red-definitiva/nintred-linux-amd64-nint1` con su sha256.
2. Ficheros servidos del buzón: `python3 parchear_servido.py <copia de /archivos>` sobre nint_epoca, nint_buzon, nint_clientes, nint_tesoreria y nint_enlace. Preparar SHA256SUMS + firma (sin publicar aún).
3. Web (fuente en el Mac): keplr-prueba con `bech32Config` nint/nintpub/nintvaloper…; nint.ch/claim acepta `nint1…` (y `cosmos1…` por si acaso); textos «cosmos1…» → «nint1…».

## El cambio (unos 15 minutos de red parada)
1. Parar `nint-validador-def` en el servidor. Con 2 validadores, la cadena se queda en la altura N.
2. `nintred-nint1 exportar --home /var/lib/nint-red-def --config /var/lib/nint-red-def/config/red.json --salida estado-N.json`. Publicarlo en `https://nint.ch/descargas/red-definitiva/estado-N.json`.
3. red-definitiva.json nuevo: `python3 prefijo_nint.py json viejo.json nuevo.json`, más estos campos:
   - `genesis_time` = ahora + 10 min;
   - `initial_height` = N+1;
   - `estado_inicial` = {url, sha256};
   - `nintred` = {url, sha256} del binario nuevo.
   Publicarlo (copia del viejo).
4. Servidor: poner el binario nuevo en el servicio, copiar el red.json nuevo y arrancar. Aparta la cadena vieja en `archivo-<hora>/` y no borra nada.
5. Miguel: «Reiniciar» su servidor en la consola de Hetzner, con un solo botón. Su script baja red-definitiva.json y el binario nuevo, aparta lo viejo y arranca. Hay bloques cuando los dos están arriba.
6. Publicar los 5 ficheros parcheados y firmar SHA256SUMS. Los firmantes (servidor y Miguel) se ponen al día solos. Reiniciar `nint-buzon-def` y `nint-epocas-def`. Antes, convertir también el red.json de las épocas (`/var/lib/nint-epocas-def/red/config/red.json`) con `prefijo_nint.py json`: si se queda con `cosmos1…`, el pago de la hora falla con «falta la cuenta de relayer» (pasó el 18 dic).
7. Subir la web. Cambiar nint-api (Keplr) al binario nuevo y reiniciarla. Actualizar el PR 1627 de Keplr a `nint`.

## Vuelta atrás
Antes del paso 5: volver a publicar el red-definitiva.json viejo y arrancar el validador del servidor con el binario viejo y su data (sin tocar archivo-*). Después, mover `archivo-<hora>/data` y `genesis.json` a su sitio en los dos validadores.

## Pendiente menor (después)
- Los ficheros del buzón con `cosmos1…` guardados para mostrar (Mi nodo) se ven con el prefijo viejo hasta pasarlos: solo afecta a cómo se ven.
- En nint_sorteo, dueños por cuenta: una cuenta vieja y la nueva de la misma persona cuentan como dos. Hay que normalizar a bytes.
- Apps: el texto «cosmos1…» en Proponer y en reclamar por Terminal va en la próxima versión.
