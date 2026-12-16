#!/bin/bash
# Validador de la red definitiva EN EL SERVIDOR DE NINT (el que ya sirve nint.ch y el piloto).
# Hace lo mismo que nint-validador.yaml en un servidor nuevo, pero sin chocar con lo que ya corre:
#   - programa, datos y servicio propios (nintred-def, /var/lib/nint-red-def, nint-validador-def);
#   - puertos distintos de los del piloto: P2P 26756 (abierto a internet) y RPC 27857 (solo local);
#   - firmante del comité en su propia carpeta y SIN programar: se enciende al cambiar el buzón a la
#     red definitiva (no toca la línea de cron ni la clave de ningún firmante que ya exista).
# No para ni cambia el piloto, el buzón, la API ni Caddy. Se ejecuta como root, una vez:
#   NODO=<clave hex del nodo «mac» de Sebastian> bash instalar-validador-servidor.sh
# Al final escribe la parte pública en /root/identidad-validador-nint.json (pub_key, node_id, ip,
# puerto, firmante, nodo): es lo que va a crear_red_definitiva.py junto a la identidad de Miguel.
# Deshacer: systemctl disable --now nint-validador-def; rm -rf /var/lib/nint-red-def /var/lib/nint-firmante-def
#           /usr/local/bin/nintred-def /usr/local/sbin/nint-validador-def.sh /etc/systemd/system/nint-validador-def.*
set -euo pipefail
P2P=26756
RPC=27857
BIN=/usr/local/bin/nintred-def
HOME_RED=/var/lib/nint-red-def
FHOME=/var/lib/nint-firmante-def
FIRM="$FHOME/.local/share/nint-firmante"
SHA_ID=ec4a16d46cef78949d6bf86163b4463ab4f0e58e1a82d38e5e2e6c516eff77f1   # el mismo del kit v3 (solo para «identidad»)
URL_ID=https://nint.ch/descargas/nintred-linux-amd64
falla() { echo "NO INSTALADO: $*" >&2; exit 1; }

[ "$(id -u)" = 0 ] || falla "hay que ejecutarlo como root"
for p in $P2P $RPC; do
  ss -ltnH "( sport = :$p )" | grep -q . && falla "el puerto $p ya está en uso"
done
[ -e "$HOME_RED/config/priv_validator_key.json" ] && falla "ya hay un validador en $HOME_RED (no se pisa)"
if [ -n "${NODO:-}" ] && ! [[ "$NODO" =~ ^[0-9a-f]{64}$ ]]; then falla "NODO debe ser la clave hex (64) del nodo"; fi

echo "1/5 programa (solo para crear la identidad)"
if ! echo "$SHA_ID  $BIN" | sha256sum -c --status 2>/dev/null; then
  curl -fsSL --proto =https "$URL_ID" -o "$BIN.nuevo"
  echo "$SHA_ID  $BIN.nuevo" | sha256sum -c --status || falla "huella de nintred distinta"
  install -m 0755 "$BIN.nuevo" "$BIN"; rm -f "$BIN.nuevo"
fi

echo "2/5 claves del validador (se quedan en $HOME_RED)"
mkdir -p "$HOME_RED"; chmod 700 "$HOME_RED"
"$BIN" identidad --home "$HOME_RED" > "$HOME_RED/identidad.json"

echo "3/5 firmante del comité (carpeta propia, sin programar todavía)"
mkdir -p "$FHOME"
curl -fsSL --proto =https https://nint.ch/instalar-firmante.sh -o "$FHOME/instalar-firmante.sh"
HOME="$FHOME" XDG_DATA_HOME="$FHOME/.local/share" NINT_URL=https://nint.ch NINT_SIN_PROGRAMAR=1 bash "$FHOME/instalar-firmante.sh"
FPUB=$("$FIRM/venv/bin/python" -c "import sys; sys.path.insert(0, sys.argv[1]); import nint_epoca as E; from pathlib import Path; print(E.publica_hex(E.cargar_clave(Path(sys.argv[1]) / 'clave.pem')))" "$FIRM")

echo "4/5 parte pública"
IP=$(curl -fsS -4 https://api.ipify.org)
python3 - "$IP" "$P2P" "$FPUB" "${NODO:-}" "$HOME_RED/identidad.json" <<'PY'
import json, sys
ip, puerto, firmante, nodo, ruta = sys.argv[1:]
d = json.load(open(ruta))
d.update(ip=ip, puerto=int(puerto), firmante=firmante, nombre="servidor-nint")
if nodo:
    d["nodo"] = nodo
json.dump(d, open("/root/identidad-validador-nint.json", "w"), indent=1)
PY
chmod 644 /root/identidad-validador-nint.json

echo "5/5 servicio (espera a red-definitiva.json con este validador y arranca solo)"
cat > /usr/local/sbin/nint-validador-def.sh <<SH
#!/bin/bash
set -euo pipefail
BIN=$BIN
HOME_RED=$HOME_RED
PUB=\$(python3 -c 'import json;print(json.load(open("$HOME_RED/identidad.json"))["pub_key"])')
until curl -fsSL --proto =https https://nint.ch/descargas/red-definitiva.json -o "\$HOME_RED/red.json.nuevo" \\
      && grep -q "\$PUB" "\$HOME_RED/red.json.nuevo"; do sleep 120; done
# Misma configuración que los demás validadores; solo cambia dónde escucha este (el piloto usa 26656).
python3 - "\$HOME_RED/red.json.nuevo" "\$HOME_RED/red-config.json" <<'PY'
import json, sys
c = json.load(open(sys.argv[1])); c["p2p_listen"] = "tcp://0.0.0.0:$P2P"
json.dump(c, open(sys.argv[2], "w"))
PY
rm -f "\$HOME_RED/red.json.nuevo"
read -r URL2 SHA2 < <(python3 -c 'import json;n=json.load(open("$HOME_RED/red-config.json")).get("nintred") or {};print(n.get("url",""),n.get("sha256",""))')
if [ -n "\$SHA2" ] && ! echo "\$SHA2  \$BIN" | sha256sum -c --status 2>/dev/null; then
  case "\$URL2" in https://nint.ch/*) ;; *) echo "url de nintred no admitida"; exit 1;; esac
  curl -fsSL --proto =https "\$URL2" -o "\$BIN.nuevo"
  echo "\$SHA2  \$BIN.nuevo" | sha256sum -c --status || { echo "huella de nintred distinta"; exit 1; }
  install -m 0755 "\$BIN.nuevo" "\$BIN"; rm -f "\$BIN.nuevo"
fi
exec "\$BIN" run --home "\$HOME_RED" --config "\$HOME_RED/red-config.json" --rpc-port $RPC
SH
chmod 755 /usr/local/sbin/nint-validador-def.sh
cat > /etc/systemd/system/nint-validador-def.service <<UNIT
[Unit]
Description=NINT validador de la red definitiva (servidor de NINT)
After=network-online.target
Wants=network-online.target
[Service]
ExecStart=/usr/local/sbin/nint-validador-def.sh
Restart=always
RestartSec=30
Nice=-5
[Install]
WantedBy=multi-user.target
UNIT
# Firmante: servicio y temporizador listos pero APAGADOS (se encienden al pasar el buzón a la red definitiva).
cat > /etc/systemd/system/nint-firmante-def.service <<UNIT
[Unit]
Description=NINT firmante del comité de la red definitiva (servidor de NINT)
[Service]
Type=oneshot
Environment=HOME=$FHOME
ExecStart=/usr/bin/nice -n 10 $FIRM/venv/bin/python $FIRM/nint_firmante_red.py --dir $FIRM --url https://nint.ch --log $FIRM/firmante.log
UNIT
cat > /etc/systemd/system/nint-firmante-def.timer <<UNIT
[Unit]
Description=Firmante de la red definitiva cada 10 minutos
[Timer]
OnBootSec=2min
OnUnitActiveSec=10min
[Install]
WantedBy=timers.target
UNIT
systemctl daemon-reload
systemctl enable --now nint-validador-def.service
if command -v ufw >/dev/null && ufw status | grep -q "Status: active"; then ufw allow $P2P/tcp; fi

echo
echo "LISTO. Parte pública: /root/identidad-validador-nint.json"
cat /root/identidad-validador-nint.json
echo
echo "OJO: si hay un cortafuegos de Hetzner en este servidor, abrir también $P2P/tcp allí."
echo "Al pasar el buzón a la red definitiva: systemctl enable --now nint-firmante-def.timer"
