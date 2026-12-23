# Firmar el código de NINT (Sebastian solo, o Miguel y Liv juntos)

Los nodos de Mac y Linux solo instalan código nuevo si la lista de huellas (`SHA256SUMS`) va firmada.
Para que publicar no dependa de una sola persona ni de una sola computadora, la firma se reparte:
**tres personas tienen cada una su llave**. La de Sebastian (la histórica) basta sola; si él no está, hacen
falta las otras dos juntas (`UMBRAL = 2`, `PESO_HISTORICA = 2` en `nint_codigo_firmado.py`; decisión de
Sebastian del 23 dic para no frenar las mejoras). Así su Mac deja de ser imprescindible.

## Lo normal: desde la app (botón «Firmar versión»)

1. El servidor prepara solo cada versión nueva a partir de la rama `main` de GitHub
   (`nint_publicar.py preparar`, con la lista de ficheros de `nodo/DISTRIBUCION.json`).
2. En la app, **Votar → Firmar versión**. La app baja ella misma los ficheros de GitHub y los compara byte a
   byte con lo que preparó el servidor; también comprueba que el cambio ya está unido en `main`.
   - Si coincide: «Hay una versión nueva esperando. Coincide con GitHub», con la lista de cambios. Pulsas **Firmar**.
   - Si no coincide: «No firmes», y la app no deja firmar.
   - Si además cambian datos de la red que no están en GitHub (`red.json`, `nodos-inicio.json`), la app enseña
     qué partes cambian y pide marcar «estoy de acuerdo» antes de firmar.
3. Con las firmas que hacen falta, el servidor publica la versión (guarda la anterior en `anteriores/`) y los
   nodos la reciben en minutos. El servidor nunca tiene ninguna llave de firma.

La llave de firma de la app sale de la llave del nodo (camino de un solo sentido), así que la copia normal del
nodo la guarda también. La misma pantalla enseña la **parte pública** con un botón «Copiar»: es lo que hay
que pasar para entrar en `LLAVES_PUBLICAS`. El comprobador (`nint_cofirma.py`) va dentro del paquete de la
app (firmado por Apple o Microsoft), no en el código que baja de la red.

## A mano (sin app)

### 1. Crear tu llave (una sola vez)

Necesitas Python 3 con `cryptography` (`pip3 install cryptography`).

```sh
python3 nint_codigo_firmado.py crear-llave
```

Guarda la llave privada en `~/Library/NINT-firma/codigo/llave-codigo.pem` (en Linux, pasa `--llave RUTA`).
Escribe en pantalla tu **llave pública**: envíala a quien mantiene el proyecto para que entre en
`LLAVES_PUBLICAS`. La llave privada no se envía nunca, no se sube a GitHub ni a ninguna nube.
Haz una copia en un USB que guardes tú.

### 2. Firmar una versión

Recibirás dos ficheros: `SHA256SUMS` (la lista de huellas) y `SHA256SUMS.firma` (las firmas que ya lleva).

1. **Revisa** que el código es el publicado en GitHub (con una copia actualizada del repositorio):
   ```sh
   python3 nint_codigo_firmado.py revisar SHA256SUMS --repo nint/nodo nint/nodo/app-mac
   ```
   Firma solo si todos los ficheros de código salen en `"igual"`. Si alguno sale en `"distinto"`, pregunta antes.
2. **Firma** (añade tu firma a las que ya hay, con la misma serie):
   ```sh
   python3 nint_codigo_firmado.py firmar SHA256SUMS
   ```
3. **Comprueba** cuántas faltan y devuelve `SHA256SUMS.firma`:
   ```sh
   python3 nint_codigo_firmado.py estado SHA256SUMS
   ```

`SHA256SUMS.firma` no contiene nada secreto: se puede enviar por correo o adjuntar a una issue.

O, con el servidor que prepara versiones: `python3 nint_cofirma.py revisar|firmar --datos CARPETA --url https://nint.ch [--llave RUTA]`.

## Cómo se pasa de 1 a 2 firmas sin cortar la red

- El verificador nuevo acepta los ficheros de firma de siempre y los nuevos (`"firmas": [...]`).
- El campo `"firma"` de siempre sigue llevando la firma de la llave histórica, así que las apps que aún
  tienen el verificador viejo siguen actualizándose.
- Los instaladores (`instalar-nodo.sh`, `instalar-firmante.sh`) aceptan durante el cambio el verificador viejo
  y el nuevo (`VERIF_SHA`); la huella vieja se quita cuando el buzón sirva el nuevo.
- Con la histórica pesando 2, `UMBRAL = 2` ya está puesto: con una sola llave en la lista no cambia nada.

### Pasos, en orden (cada paso en el servidor o en la web necesita el sí de Sebastian)

1. **Unir este cambio en `main`.** No cambia nada para nadie: solo está la llave histórica, y basta sola.
2. **Servidor:** poner `"codigo": "/var/lib/nint-codigo"` y `"exigir_historica": true` en la configuración del
   buzón, poner el buzón nuevo y un temporizador que ejecute `nint_publicar.py preparar --conf …` cada 10 min.
   Desde aquí lo publicado sale siempre de GitHub. Sebastian sigue firmando solo.
3. **Apps nuevas** (Mac y Windows) con el botón «Firmar versión». Miguel y Liv la instalan, abren la pantalla
   y pasan su llave pública a Sebastian.
4. **Tres llaves:** cambio en GitHub con las llaves de Miguel y Liv en `LLAVES_PUBLICAS` (el peso y el
   umbral ya están puestos). Se publica como siempre: la firma Sebastian.
5. **Periodo de cambio:** el servidor exige que entre las firmas esté la histórica (`exigir_historica`), o
   sea, sigue publicando Sebastian. Así siguen actualizándose las apps con el verificador viejo: las de Mac lo llevan en el
   paquete y las de la Store también. Una app de Windows vieja que no actualiza no se rompe: sigue con la última
   lista de modelos buena, trabajando y cobrando.
6. **Sin el Mac:** cuando casi todas las apps lleven el verificador nuevo (se ve en el registro de versiones
   del buzón), `"exigir_historica": false`. Desde ahí publica Sebastian solo, o Miguel y Liv juntos.

Lo que sigue dependiendo de una persona: cambiar el propio servidor (el buzón y sus servicios) por ssh. Para
eso hace falta una segunda persona con acceso al servidor; es otro paso.
