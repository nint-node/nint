# Tesorería directa en nint-1 (guion)

Decisión de Sebastian (19 dic): el 7 % de cada pago va a la tesorería desde ya. El fondo de arranque lo devuelve el 29 % de cada nodo. Los 70.000 NINT que se crearon para ese fondo se restan al final de la emisión: desde el tramo 48 ya no hay tramos (`nint_emision.ULTIMO_TRAMO = 47`). Los topes 1 a 47 suman unos 9.929.000 NINT, así que el total se queda por debajo de 10 millones.

## Por qué hace falta parar la cadena
La deuda (`bridge_debt_unint` del génesis) está guardada en el estado de la cadena, en el almacén `nint` con la clave `0x09`. `treasuryCut` (cadena/referrals.go) salda esa deuda con el 7 % y, mientras quede algo, a la tesorería no le llega nada. No hay ningún mensaje que la borre. Se sigue el mismo camino que en el cambio de prefijo (GUION-CAMBIO-PREFIJO.md): se exporta el estado, se quita la deuda y se sigue la cadena desde N+1.

Hay que compilar un binario nuevo desde esta rama. El 7 % se cobraba también sobre la parte de los validadores, porque el 5 % se suma al nodo del validador antes de la tesorería. Así, la tesorería se llevaba el 7 % del total (4,27 de 60,94 en la época 46) y no el 7 % de lo que queda tras los validadores (4,05). Con este cambio, la parte de validador no paga ni tesorería ni invitación, y solo se le aparta el 29 % (`payRewardsVal`, test `TestValidatorShareSinTesoreria`). Es el orden que se describe en la web: 5 % a los validadores, luego el 7 % de lo que queda, el 5 % para quien invitó y el 29 % de depósito.

## Ensayo (sin parar nada)
1. Hacer una copia de `/var/lib/nint-red-def` y ejecutar `nintred exportar --prefijo-viejo qqqzz` sobre la copia. El exportador comprueba que no quede ninguna dirección del prefijo viejo: con el que trae por defecto, el ya pasado a nint, no exporta. Un prefijo inventado lo exporta tal cual. `tesoreria_directa.py estado.json estado-t.json` dice cuánta deuda queda.
2. Arrancar un nodo suelto con `estado_inicial` = estado-t.json e `initial_height` = N+1, y liquidar una época de prueba: la cuenta de tesorería (`nint1r7thtz9…`) tiene que recibir el 7 %, y el resto de pagos no cambia.
3. `nint_emision`: re-firmar la última época cerrada con el `nint_emision` nuevo debe dar lo mismo, porque solo cambia a partir del tramo 48. Si el fichero servido difiere de main, aplicar solo el cambio de `ULTIMO_TRAMO`.

## El cambio (unos 15 minutos)
Igual que el del prefijo, en sus pasos 1 a 5:
- parar `nint-validador-def`;
- `exportar` → `tesoreria_directa.py` → publicar `estado-N-tesoreria.json`;
- red-definitiva.json nuevo, con `genesis_time` dentro de 10 minutos, `initial_height` N+1, `estado_inicial` {url, sha256}, `nintred` {url, sha256} del binario NUEVO publicado en /descargas/red-definitiva/ y en la policy `"bridge_debt_unint": 0`;
- arrancar el servidor; Miguel pulsa «Reiniciar» en Hetzner.

Después: publicar `nint_emision.py`, firmar SHA256SUMS, añadir una entrada a NOVEDADES y comprobar que la siguiente época sale 2/2 y que la tesorería recibe el 7 %.

## Vuelta atrás
La misma que en el cambio de prefijo: volver a publicar el red-definitiva.json anterior y devolver `archivo-<hora>/data` y `genesis.json` a su sitio en los dos validadores.

## Después
- Página de recompensas: ya dice que el 7 % va a la tesorería, así que no cambia.
- FAQ: quitar «la red lo compensa con su parte de tesorería» y poner «se resta al final de la emisión». Necesita la orden de Sebastian para publicar en la web.
