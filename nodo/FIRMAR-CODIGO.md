# Firmar el código de NINT (2 de 3)

Los nodos de Mac y Linux solo instalan código nuevo si la lista de huellas (`SHA256SUMS`) va firmada.
Para que publicar no dependa de una sola persona ni de una sola computadora, la firma se reparte:
**tres personas tienen cada una su llave y hacen falta dos firmas** (`UMBRAL` en `nint_codigo_firmado.py`).
Si una persona falta, las otras dos pueden publicar; nadie puede colar código sin otra persona.

## 1. Crear tu llave (una sola vez)

Necesitas Python 3 con `cryptography` (`pip3 install cryptography`).

```sh
python3 nint_codigo_firmado.py crear-llave
```

Guarda la llave privada en `~/Library/NINT-firma/codigo/llave-codigo.pem` (en Linux, pasa `--llave RUTA`).
Escribe en pantalla tu **llave pública**: envíala a quien mantiene el proyecto para que entre en
`LLAVES_PUBLICAS`. La llave privada no se envía nunca, no se sube a GitHub ni a ninguna nube.
Haz una copia en un USB que guardes tú.

## 2. Firmar una versión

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

## Cómo se pasa de 1 a 2 firmas sin cortar la red

- El verificador nuevo acepta los ficheros de firma de siempre y los nuevos (`"firmas": [...]`).
- El campo `"firma"` de siempre sigue llevando la firma de la llave histórica, así que las apps que aún
  tienen el verificador viejo siguen actualizándose.
- Los instaladores (`instalar-nodo.sh`, `instalar-firmante.sh`) aceptan durante el cambio el verificador viejo
  y el nuevo (`VERIF_SHA`); la huella vieja se quita cuando el buzón sirva el nuevo.
- Cuando las tres llaves estén en `LLAVES_PUBLICAS`, se sube `UMBRAL` a 2 y se publican apps nuevas.
