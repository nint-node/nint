#!/bin/sh
# Copia diaria cifrada de la red definitiva (BORRADOR: rutas por confirmar con la lectura del servidor).
# Corre como root desde nint-copia-def.timer. Nada sale sin cifrar; el servidor solo tiene la llave PÚBLICA.
set -eu
PUB=/etc/nint-copia/publica.txt
DEST=${NINT_COPIA_DEST:-nint-copia@SERVIDOR-MIGUEL:copias/}   # usuario sin shell, solo escribe en copias/
TMP=$(mktemp -d /var/tmp/nint-copia.XXXX); trap 'rm -rf "$TMP"' EXIT
F="$TMP/nint1-$(date -u +%Y%m%dT%H%MZ).nint1"
# Llaves que no se pueden recuperar + estado del buzón y de las épocas + configuración. Sin archivos viejos ni cachés.
tar -C / -cf - --ignore-failed-read \
  --exclude='var/lib/nint-red-def/data' --exclude='var/lib/nint-red-def/archivo-*' --exclude='*/cache/*' \
  var/lib/nint-red-def/config var/lib/nint-firmante-def \
  var/lib/nint-buzon-def var/lib/nint-epocas-def var/lib/nint-rsi-federado \
  etc/nint-buzon-def.json etc/nint-presta.json etc/nint-alerta.conf etc/caddy etc/systemd/system \
  opt/nint-nodo var/www \
  | gzip -6 | python3 -I /opt/nint-nodo/nint_copia_def.py cifrar "$PUB" > "$F"
sha256sum "$F" > "$F.sha256"
scp -q -o BatchMode=yes "$F" "$F.sha256" "$DEST"
# En el servidor de Miguel, un cron borra lo que tenga más de 7 días (ver LEEME).
