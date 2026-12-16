"""Ensayo del lanzamiento en un solo equipo: 2 validadores (o 4 con NINT_VALIDADORES=4) con la política
de la red definitiva y dos épocas reales con pagos, depósito automático, invitaciones y un reclamo.

Uso: python3 ensayo_lanzamiento.py ruta/a/nintred [carpeta]
Con 2 validadores el comité de pagos son solo sus 2 firmantes (sin el servidor) y firman los dos.

Usa la misma política que red-definitiva.json (ver politica_definitiva()):
  - saldos a cero, tesorería 7 % gobernada por cuenta, fondo puente 70.000 NINT, depósito 1.500, 29 %;
  - auto_deposit: la cadena da el depósito sola a cada nodo (PR 43);
  - min_inviter_epochs 0: las invitaciones de la primera semana valen;
  - validator_reward_bps 500: el 5 % de cada época, a partes iguales, a los validadores que firman;
  - en "nodes" solo el servidor de NINT; los fundadores cobran en su cuenta de nodo y sus invitaciones
    del piloto van por esa misma cuenta (genesis_referrals), así el 5 % nunca cae en una cuenta sin llave.
Comprueba:
  1. todos hacen bloques con todas las firmas; con 2, una época con 1 sola firma no se paga;
  2. época 1 firmada por la mayoría del comité: el invitado de un fundador cobra con el 29 % apartado
     (depósito automático) y el fundador recibe su 5 % en su cuenta de nodo;
  3. época 2: un nodo nuevo se invita desde la app (invitador sin horas aún) y cobra; el invitador
     recibe su 5 %; otro nodo reclama su cartera y su saldo pasa entero;
  4. con 4, 1 validador apagado no para nada; con 2, la red se para y sigue al volver, sin perder nada.
"""
import datetime, hashlib, json, os, shutil, signal, subprocess, sys, time, urllib.request

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives import serialization as ser

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from crear_red_definitiva import crear  # noqa: E402

# NINT_VALIDADORES=2: arranque con 2 validadores y comité de pagos = solo sus 2 firmantes (los dos firman).
N = int(os.environ.get("NINT_VALIDADORES", "2"))
DOS = N < 4
RPC, P2P, API = 28200, 28300, 28400
CHAIN, NETWORK = "nint-ensayo-lanzamiento", "ensayo-lanzamiento"
NINT = 1_000_000  # unint por NINT

_C = "qpzry9x8gf2tvdw0s3jn54khce6mua7l"


def _polymod(v):
    g = [0x3b6a57b2, 0x26508e6d, 0x1ea119fa, 0x3d4233dd, 0x2a1462b3]
    c = 1
    for x in v:
        b = c >> 25
        c = (c & 0x1ffffff) << 5 ^ x
        for i in range(5):
            c ^= g[i] if (b >> i) & 1 else 0
    return c


def bech32(data: bytes, hrp="cosmos") -> str:
    acc, bits, five = 0, 0, []
    for b in data:
        acc, bits = (acc << 8) | b, bits + 8
        while bits >= 5:
            bits -= 5
            five.append((acc >> bits) & 31)
    if bits:
        five.append((acc << (5 - bits)) & 31)
    exp = [ord(x) >> 5 for x in hrp] + [0] + [ord(x) & 31 for x in hrp]
    pm = _polymod(exp + five + [0] * 6) ^ 1
    return hrp + "1" + "".join(_C[d] for d in five + [(pm >> 5 * (5 - i)) & 31 for i in range(6)])


def cuenta_nodo(clave: str) -> str:
    return bech32(hashlib.sha256(("NINT-NODO-CUENTA-1\x00" + clave).encode()).digest()[:20])


class Llave:
    def __init__(self):
        self.k = Ed25519PrivateKey.generate()
        self.pub = self.k.public_key().public_bytes(ser.Encoding.Raw, ser.PublicFormat.Raw).hex()

    def firma(self, msg: bytes) -> str:
        return self.k.sign(msg).hex()


def politica_definitiva(tesoreria: str, referidos: dict) -> dict:
    return {"treasury_bps": 700, "treasury_account": tesoreria, "bridge_debt_unint": 70_000 * NINT,
            "bridge_fund_unint": 70_000 * NINT, "loan_unint": 1_500 * NINT, "phi_bps": 2900,
            "auto_deposit": True, "open_validators": True, "validator_reward_bps": 500, "min_inviter_epochs": 0, "max_referral_depth": 2,
            "genesis_referrals": referidos}


def main():
    nintred = os.path.abspath(sys.argv[1])
    base = os.path.abspath(sys.argv[2] if len(sys.argv) > 2 else "/tmp/nint-ensayo-lanzamiento")
    shutil.rmtree(base, ignore_errors=True)
    ids, firmantes, nodos_val = [], [], []
    for i in range(N):
        h = f"{base}/v{i}"
        os.makedirs(h)
        d = json.loads(subprocess.check_output([nintred, "identidad", "--home", h]))
        f = Llave()
        firmantes.append(f)
        nodos_val.append(Llave())
        d.update(ip="127.0.0.1", nombre=f"val{i}", firmante=f.pub, nodo=nodos_val[i].pub)
        ids.append(d)
    servidor_comite, servidor_nodo = Llave(), Llave()
    comite = {f.pub: f for f in firmantes} if DOS else {servidor_comite.pub: servidor_comite, **{f.pub: f for f in firmantes}}
    # Fundadores del piloto: A invitó a B (como el Mac a Miguel). Cobran en su cuenta de nodo.
    A, B, C, D = Llave(), Llave(), Llave(), Llave()  # C entra por la app invitado por B; D reclama
    referidos = {cuenta_nodo(B.pub): cuenta_nodo(A.pub)}
    cuentas = {"relayer": ids[0]["cuenta_relayer"], "servidor": ids[1]["cuenta_relayer"]}
    tesoreria = bech32(os.urandom(20))  # cuenta propia de la tesorería
    plantilla = {"chain_id": CHAIN, "network": NETWORK, "committee": [servidor_comite.pub], "threshold": 1,
                 "nodes": {servidor_nodo.pub: "servidor"}, "accounts": cuentas,
                 "policy": politica_definitiva(tesoreria, referidos)}
    hora = (datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(seconds=15)).strftime("%Y-%m-%dT%H:%M:%SZ")
    red = crear(plantilla, ids, hora, minimo=N, solo_validadores=DOS)
    json.dump(red, open(f"{base}/red-definitiva.json", "w"), indent=1)
    umbral = red["threshold"]
    procs = {}

    def arrancar(i):
        c = dict(red, p2p_listen=f"tcp://127.0.0.1:{P2P + i}",
                 peers=[p.replace(":26656", f":{P2P + j}") for j, p in enumerate(red["peers"])])
        json.dump(c, open(f"{base}/red{i}.json", "w"))
        extra = ["--api-port", str(API)] if i == 0 else []
        procs[i] = subprocess.Popen([nintred, "run", "--home", f"{base}/v{i}", "--config", f"{base}/red{i}.json",
                                     "--rpc-port", str(RPC + i)] + extra,
                                    stdout=open(f"{base}/log{i}.txt", "a"), stderr=subprocess.STDOUT)

    def bloque(i=0):
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{RPC + i}/block", timeout=2) as r:
                b = json.load(r)["result"]["block"]
            return int(b["header"]["height"]), sum(s["block_id_flag"] == 2 for s in b["last_commit"]["signatures"])
        except Exception:
            return None

    def saldo(cuenta):
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{API}/cosmos/bank/v1beta1/balances/{cuenta}", timeout=5) as r:
                return sum(int(c["amount"]) for c in json.load(r)["balances"] if c["denom"] == "unint")
        except Exception as e:
            return f"error {e}"

    tips = ["genesis"]

    def epoca(n, creditos, casos, claims=(), referrals=(), n_firmas=None):
        tip = f"ensayo-epoca-{n}"
        chain = json.dumps({
            "epochs": [{"manifest": {"epoch": n, "network": NETWORK, "previous": tips[-1],
                                     "asset_id": "nint-test-credit-v1", "credit_cap": sum(creditos.values()),
                                     "model_cases": [{"node": c} for c in casos]}}],
            "result": {"chain_tip": tip, "epochs": [{"epoch": n, "history_sha256": tip, "credits": creditos,
                                                     "claims": list(claims), "referrals": list(referrals)}]}},
            separators=(",", ":")).encode()
        cp = json.dumps({"height": n, "tip": tip, "network": NETWORK,
                         "export_sha256": hashlib.sha256(chain).hexdigest()}, separators=(",", ":")).encode()
        msg = b"NINT:CHECKPOINT:1\x00" + cp
        firmas = [{"signer": k, "signature": comite[k].firma(msg)} for k in sorted(comite)[:n_firmas or umbral]]
        paquete = {"signatures": firmas, "checkpoint": json.loads(cp), "chain": json.loads(chain)}
        # checkpoint y chain van como JSON crudo: hay que conservar los bytes exactos.
        crudo = (b'{"signatures":' + json.dumps(firmas, separators=(",", ":")).encode() + b',"checkpoint":' + cp
                 + b',"signature":"","chain":' + chain + b"}")
        ruta = f"{base}/epoca{n}.json"
        open(ruta, "wb").write(crudo)
        r = subprocess.run([nintred, "settle", "--home", f"{base}/v0", "--packet", ruta, "--rpc-port", str(RPC)],
                           capture_output=True, text=True)
        time.sleep(6)
        if n_firmas is None:
            tips.append(tip)
        return r.returncode == 0, (r.stdout + r.stderr).strip()[-300:], paquete

    fallos = []

    def comprobar(nombre, ok, detalle=""):
        print(("OK   " if ok else "MAL  ") + nombre + (f"  [{detalle}]" if detalle and not ok else ""), flush=True)
        if not ok:
            fallos.append(nombre)

    def neto(c, a_invitador=False):
        c = c - c * 500 // 10000  # el 5 % de la época va a los validadores
        tras_tesoreria = c - c * 700 // 10000
        invitador = tras_tesoreria * 500 // 10000
        propio = tras_tesoreria - invitador
        x = invitador if a_invitador else propio
        return x - x * 2900 // 10000

    try:
        for i in range(N):
            arrancar(i)
        time.sleep(40)
        e = [bloque(i) for i in range(N)]
        comprobar(f"los {N} validadores hacen bloques", all(x and x[0] > 3 for x in e), e)
        comprobar(f"cada bloque lleva las {N} firmas", bool(e[0]) and e[0][1] == N, e[0])
        if DOS:
            comprobar(f"comité = solo los {N} firmantes de los validadores, sin el servidor; firman todos",
                      sorted(red["committee"]) == sorted(f.pub for f in firmantes) and umbral == N
                      and servidor_comite.pub not in red["committee"])
        else:
            comprobar("comité = servidor + 4 firmantes, umbral de mayoría", len(red["committee"]) == 5 and umbral == 3)

        # Época 1: B (fundador invitado por A) y D trabajan; el servidor también.
        cb, cd, cs = 100 * NINT, 50 * NINT, 80 * NINT
        if DOS:
            # Una sola firma no basta: nadie paga épocas solo.
            epoca(1, {B.pub: cb, D.pub: cd, servidor_nodo.pub: cs}, [B.pub, D.pub, servidor_nodo.pub], n_firmas=umbral - 1)
            comprobar(f"una época con {umbral - 1} de {umbral} firmas NO se paga", saldo(cuenta_nodo(B.pub)) == 0,
                      saldo(cuenta_nodo(B.pub)))
        ok, out, _ = epoca(1, {B.pub: cb, D.pub: cd, servidor_nodo.pub: cs}, [B.pub, D.pub, servidor_nodo.pub])
        comprobar(f"época 1 liquidada con {umbral} de {len(comite)} firmas", ok, out)
        comprobar("B cobra con el 29 % apartado (depósito automático)",
                  saldo(cuenta_nodo(B.pub)) == neto(cb), (saldo(cuenta_nodo(B.pub)), neto(cb)))
        # A aún no ha trabajado en la red nueva (sin depósito): su 5 % le llega entero.
        cb5 = cb - cb * 500 // 10000
        cinco = (cb5 - cb5 * 700 // 10000) * 500 // 10000
        comprobar("A recibe el 5 % de B en su cuenta de nodo (invitación del piloto)",
                  saldo(cuenta_nodo(A.pub)) == cinco, (saldo(cuenta_nodo(A.pub)), cinco))
        cs5 = cs - cs * 500 // 10000
        t = cs5 - cs5 * 700 // 10000
        comprobar("el servidor cobra en su cuenta con el 29 % apartado", saldo(cuentas["servidor"]) == t - t * 2900 // 10000,
                  (saldo(cuentas["servidor"]), t - t * 2900 // 10000))
        comprobar("la tesorería no se acuña mientras hay deuda del fondo", saldo(tesoreria) == 0, saldo(tesoreria))
        pago_val = [saldo(cuenta_nodo(v.pub)) for v in nodos_val]
        comprobar(f"los {N} validadores cobran su parte del 5 % en su nodo", all(isinstance(x, int) and x > 0 for x in pago_val)
                  and max(pago_val) - min(pago_val) <= 1, pago_val)

        # Época 2: C se apunta en la app como invitado de B (B lleva 1 hora: con min_inviter_epochs 0 vale);
        # D reclama su cartera W; 1 validador apagado.
        ultimo = N - 1
        procs[ultimo].send_signal(signal.SIGTERM)
        procs[ultimo].wait(30)
        if DOS:
            # Con 2 validadores, 1 apagado para la red; al volver sigue donde estaba, sin perder nada.
            time.sleep(8)
            h1 = (bloque(0) or (0,))[0]
            time.sleep(15)
            h2 = (bloque(0) or (0,))[0]
            comprobar("con 1 de 2 validadores apagado la red se para (no hace bloques)", h2 == h1, (h1, h2))
            arrancar(ultimo)
            time.sleep(30)
            h3 = (bloque(0) or (0,))[0]
            comprobar("al volver el validador la red sigue donde estaba", h3 > h2, (h2, h3))
        W = bech32(os.urandom(20))
        d_antes = saldo(cuenta_nodo(D.pub))
        claim = {"node": D.pub, "account": W, "proof": D.firma(f"NINT:AUDITOR-ACCOUNT:1\x00{CHAIN}\x00{D.pub}\x00{W}".encode())}
        ref = {"node": C.pub, "inviter": B.pub, "sig": C.firma(f"NINT:REFERIDO:1\x00{CHAIN}\x00{C.pub}\x00{B.pub}".encode())}
        cc = 40 * NINT
        b_antes = saldo(cuenta_nodo(B.pub))
        ok, out, _ = epoca(2, {C.pub: cc}, [C.pub], claims=[claim], referrals=[ref])
        comprobar("época 2 liquidada " + ("tras volver el validador" if DOS else "con 1 validador apagado"), ok, out)
        comprobar("C cobra con el 29 % apartado", saldo(cuenta_nodo(C.pub)) == neto(cc), (saldo(cuenta_nodo(C.pub)), neto(cc)))
        b_gana = saldo(cuenta_nodo(B.pub)) - b_antes if isinstance(b_antes, int) else None
        # B recibe el 5 % de C y, a 2.º nivel, A recibe una parte de lo de B (la regla de 2 niveles).
        comprobar("B recibe su 5 % por invitar a C desde la app (primer día)", bool(b_gana) and b_gana > 0, b_gana)
        comprobar("el reclamo de D pasa su saldo entero a su cartera", saldo(W) == d_antes and saldo(cuenta_nodo(D.pub)) == 0,
                  (saldo(W), d_antes, saldo(cuenta_nodo(D.pub))))
    finally:
        for p in procs.values():
            if p.poll() is None:
                p.send_signal(signal.SIGTERM)
        for p in procs.values():
            try:
                p.wait(30)
            except Exception:
                p.kill()
    print("RESULTADO:", "todo OK" if not fallos else f"{len(fallos)} fallos", flush=True)
    sys.exit(1 if fallos else 0)


if __name__ == "__main__":
    main()
