#!/bin/sh
# Restaurar en una máquina NUEVA. Uso: restaurar-def.sh COPIA.nint1 TROZO_A TROZO_B DESTINO
# La llave del validador NUNCA se deja lista para arrancar: va a DESTINO/llaves-NO-ARRANCAR/.
set -eu
[ $# -eq 4 ] || { echo "uso: $0 copia.nint1 trozo-a.txt trozo-b.txt destino"; exit 2; }
mkdir -p "$4"
python3 -I "$(dirname "$0")/nint_copia_def.py" abrir "$2" "$3" < "$1" | gzip -d | tar -C "$4" -xf -
mkdir -p "$4/llaves-NO-ARRANCAR"
for f in "$4"/var/lib/nint-red-def/config/priv_validator_key.json "$4"/var/lib/nint-red-def/config/node_key.json; do
  [ -f "$f" ] && mv "$f" "$4/llaves-NO-ARRANCAR/"
done
cat <<TXT
Restaurado en $4. La llave del validador está en $4/llaves-NO-ARRANCAR/.
ANTES de ponerla en marcha: confirma que el servidor viejo está APAGADO DE VERDAD (Hetzner: Power off) y que
no volverá a encenderse con su disco. Dos validadores con la misma llave firman doble y la red los multa y veta.
Pon además en priv_validator_state.json la altura actual de la cadena (la del validador de Miguel), para que
nunca firme alturas ya firmadas.
TXT
