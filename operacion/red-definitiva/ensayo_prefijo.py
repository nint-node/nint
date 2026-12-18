"""Ensayo del cambio de prefijo (cosmos1… -> nint1…) en un solo equipo, sin perder nada.

Uso: python3 ensayo_prefijo.py nintred-viejo nintred-nuevo [carpeta]

1. Arranca 2 validadores con el programa VIEJO (direcciones cosmos1…) y la política de la red definitiva;
   liquida la época 1 (B, invitado de A en el génesis, cobra; D reclama su cartera W) y otra con un
   validador menos para que haya historia.
2. Para los dos, exporta el estado con el programa NUEVO en cada validador (deben salir iguales) y
   escribe el red.json nuevo: las direcciones pasadas a nint1…, hora de génesis nueva, altura de
   partida = la exportada + 1 y el estado exportado.
3. Arranca los dos con el programa nuevo EN LAS MISMAS CARPETAS (aparta la cadena vieja solo).
Comprueba: la altura sigue, cada cuenta tiene el mismo saldo con nint1…, la cadena ya no admite
cosmos1… fuera de los reclamos, la época 2 se liquida (con un invitado nuevo y dos reclamos: uno firmado
con la dirección nint1… y otro con un código viejo firmado con cosmos1…), y un reinicio no aparta nada.
"""
import datetime, glob, hashlib, json, os, shutil, signal, subprocess, sys, time, urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from crear_red_definitiva import crear  # noqa: E402
from ensayo_lanzamiento import Llave, NINT, bech32, politica_definitiva  # noqa: E402
import prefijo_nint as P  # noqa: E402

RPC, P2P, API = 28500, 28600, 28700
CHAIN, NETWORK = "nint-ensayo-prefijo", "ensayo-prefijo"


def cuenta_nodo(clave, hrp="cosmos"):
    return bech32(hashlib.sha256(("NINT-NODO-CUENTA-1\x00" + clave).encode()).digest()[:20], hrp)


def main():
    viejo, nuevo = os.path.abspath(sys.argv[1]), os.path.abspath(sys.argv[2])
    base = os.path.abspath(sys.argv[3] if len(sys.argv) > 3 else "/tmp/nint-ensayo-prefijo")
    shutil.rmtree(base, ignore_errors=True)
    ids, firmantes = [], []
    for i in range(2):
        h = f"{base}/v{i}"
        os.makedirs(h)
        d = json.loads(subprocess.check_output([viejo, "identidad", "--home", h]))
        f = Llave()
        firmantes.append(f)
        d.update(ip="127.0.0.1", nombre=f"val{i}", firmante=f.pub, nodo=Llave().pub)
        ids.append(d)
    comite = {f.pub: f for f in firmantes}
    servidor = Llave()
    A, B, C, D, E = Llave(), Llave(), Llave(), Llave(), Llave()
    tesoreria = bech32(os.urandom(20))
    plantilla = {"chain_id": CHAIN, "network": NETWORK, "committee": [], "threshold": 1,
                 "nodes": {servidor.pub: "servidor"},
                 "accounts": {"relayer": ids[0]["cuenta_relayer"], "servidor": ids[1]["cuenta_relayer"]},
                 "policy": politica_definitiva(tesoreria, {cuenta_nodo(B.pub): cuenta_nodo(A.pub)})}
    hora = (datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(seconds=12)).strftime("%Y-%m-%dT%H:%M:%SZ")
    red = crear(plantilla, ids, hora, minimo=2, solo_validadores=True)
    procs = {}

    def arrancar(i, prog, r):
        c = dict(r, p2p_listen=f"tcp://127.0.0.1:{P2P + i}",
                 peers=[p.replace(":26656", f":{P2P + j}") for j, p in enumerate(r["peers"])])
        json.dump(c, open(f"{base}/red{i}.json", "w"))
        extra = ["--api-port", str(API)] if i == 0 else []
        procs[i] = subprocess.Popen([prog, "run", "--home", f"{base}/v{i}", "--config", f"{base}/red{i}.json",
                                     "--rpc-port", str(RPC + i)] + extra,
                                    stdout=open(f"{base}/log{i}.txt", "a"), stderr=subprocess.STDOUT)

    def parar():
        for p in procs.values():
            if p.poll() is None:
                p.send_signal(signal.SIGTERM)
        for p in procs.values():
            try:
                p.wait(30)
            except Exception:
                p.kill()

    def altura(i=0):
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{RPC + i}/status", timeout=2) as r:
                return int(json.load(r)["result"]["sync_info"]["latest_block_height"])
        except Exception:
            return None

    def saldo(cuenta):
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{API}/cosmos/bank/v1beta1/balances/{cuenta}", timeout=5) as r:
                return sum(int(c["amount"]) for c in json.load(r)["balances"] if c["denom"] == "unint")
        except Exception as e:
            return f"error {e}"

    tips = ["genesis"]

    def epoca(prog, n, creditos, claims=(), referrals=()):
        tip = f"ensayo-epoca-{n}"
        chain = json.dumps({
            "epochs": [{"manifest": {"epoch": n, "network": NETWORK, "previous": tips[-1],
                                     "asset_id": "nint-test-credit-v1", "credit_cap": sum(creditos.values()),
                                     "model_cases": [{"node": c} for c in creditos]}}],
            "result": {"chain_tip": tip, "epochs": [{"epoch": n, "history_sha256": tip, "credits": creditos,
                                                     "claims": list(claims), "referrals": list(referrals)}]}},
            separators=(",", ":")).encode()
        cp = json.dumps({"height": n, "tip": tip, "network": NETWORK,
                         "export_sha256": hashlib.sha256(chain).hexdigest()}, separators=(",", ":")).encode()
        msg = b"NINT:CHECKPOINT:1\x00" + cp
        firmas = [{"signer": k, "signature": comite[k].firma(msg)} for k in sorted(comite)]
        crudo = (b'{"signatures":' + json.dumps(firmas, separators=(",", ":")).encode() + b',"checkpoint":' + cp
                 + b',"signature":"","chain":' + chain + b"}")
        ruta = f"{base}/epoca{n}.json"
        open(ruta, "wb").write(crudo)
        r = subprocess.run([prog, "settle", "--home", f"{base}/v0", "--packet", ruta, "--rpc-port", str(RPC)],
                           capture_output=True, text=True)
        time.sleep(6)
        tips.append(tip)
        return r.returncode == 0, (r.stdout + r.stderr).strip()[-300:]

    fallos = []

    def comprobar(nombre, ok, detalle=""):
        print(("OK   " if ok else "MAL  ") + nombre + (f"  [{detalle}]" if detalle and not ok else ""), flush=True)
        if not ok:
            fallos.append(nombre)

    W = bech32(os.urandom(20))
    try:
        # 1. Cadena vieja (cosmos1…).
        for i in range(2):
            arrancar(i, viejo, red)
        time.sleep(30)
        comprobar("cadena vieja: hace bloques", (altura() or 0) > 3, altura())
        claim = {"node": D.pub, "account": W,
                 "proof": D.firma(f"NINT:AUDITOR-ACCOUNT:1\x00{CHAIN}\x00{D.pub}\x00{W}".encode())}
        ok, out = epoca(viejo, 1, {B.pub: 100 * NINT, D.pub: 50 * NINT, servidor.pub: 80 * NINT}, claims=[claim])
        comprobar("cadena vieja: época 1 liquidada (con el reclamo de D)", ok, out)
        cuentas = [cuenta_nodo(x.pub) for x in (A, B, C, D, E)] + [W, tesoreria, ids[0]["cuenta_relayer"],
                                                                     ids[1]["cuenta_relayer"]]
        antes = {c: saldo(c) for c in cuentas}
        comprobar("cadena vieja: B, A y W tienen saldo", all(isinstance(antes[c], int) and antes[c] > 0
                                                            for c in (cuenta_nodo(B.pub), cuenta_nodo(A.pub), W)), antes)
        # Unos bloques más, sin nada que hacer.
        time.sleep(35)
        parar()
        alt = None

        # 2. Exportar con el programa nuevo en los dos validadores.
        estados = []
        for i in range(2):
            r = subprocess.run([nuevo, "exportar", "--home", f"{base}/v{i}", "--config", f"{base}/red{i}.json",
                                "--salida", f"{base}/estado{i}.json"], capture_output=True, text=True)
            comprobar(f"exportar en el validador {i}", r.returncode == 0, r.stderr[-300:])
            estados.append(json.loads(r.stdout) if r.returncode == 0 else {})
        comprobar("los dos validadores exportan el mismo estado (misma huella)",
                  estados[0].get("sha256") and estados[0] == estados[1], estados)
        alt = estados[0].get("altura")
        texto = open(f"{base}/estado0.json").read()
        comprobar("el estado exportado no tiene ninguna dirección cosmos1…", "cosmos1" not in texto)

        # 3. red.json nuevo: direcciones a nint1…, hora nueva, altura de partida y estado.
        hora2 = (datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(seconds=12)).strftime("%Y-%m-%dT%H:%M:%SZ")
        red2 = P.convertir_json(red)
        red2.update(genesis_time=hora2, initial_height=alt + 1,
                    estado_inicial={"url": f"{base}/estado0.json", "sha256": estados[0]["sha256"]})
        comprobar("red.json nuevo sin cosmos1…", "cosmos1" not in json.dumps(red2))
        for i in range(2):
            arrancar(i, nuevo, red2)
        time.sleep(35)
        h = altura()
        comprobar("cadena nueva: sigue desde la altura exportada", isinstance(h, int) and h > alt + 1, (alt, h))
        comprobar("la cadena vieja quedó apartada (no borrada) en los dos",
                  all(glob.glob(f"{base}/v{i}/archivo-*/data") for i in range(2)))
        despues = {c: saldo(P.convertir(c)) for c in cuentas}
        comprobar("cada cuenta tiene el mismo saldo, escrita nint1…",
                  all(despues[c] == antes[c] for c in cuentas), [(c[:12], antes[c], despues[c]) for c in cuentas])
        comprobar("una dirección cosmos1… ya no se admite en las consultas", not isinstance(saldo(W), int), saldo(W))

        # Época 2: C entra invitado por B; E reclama con nint1…; F reclama con un código viejo (cosmos1…).
        F = Llave()
        We, Wf = bech32(os.urandom(20), "nint"), bech32(os.urandom(20))
        ok0, _ = epoca(nuevo, 2, {E.pub: 30 * NINT, F.pub: 20 * NINT})  # E y F cobran algo antes de reclamar
        comprobar("cadena nueva: época 2 liquidada", ok0)
        e_antes, f_antes = saldo(cuenta_nodo(E.pub, "nint")), saldo(cuenta_nodo(F.pub, "nint"))
        b_antes = saldo(cuenta_nodo(B.pub, "nint"))
        claims = [{"node": E.pub, "account": We, "proof": E.firma(f"NINT:AUDITOR-ACCOUNT:1\x00{CHAIN}\x00{E.pub}\x00{We}".encode())},
                  {"node": F.pub, "account": Wf, "proof": F.firma(f"NINT:AUDITOR-ACCOUNT:1\x00{CHAIN}\x00{F.pub}\x00{Wf}".encode())}]
        ref = {"node": C.pub, "inviter": B.pub, "sig": C.firma(f"NINT:REFERIDO:1\x00{CHAIN}\x00{C.pub}\x00{B.pub}".encode())}
        ok, out = epoca(nuevo, 3, {C.pub: 40 * NINT}, claims=claims, referrals=[ref])
        comprobar("cadena nueva: época 3 liquidada (invitado nuevo y dos reclamos)", ok, out)
        comprobar("C cobra en nint1…", isinstance(saldo(cuenta_nodo(C.pub, "nint")), int) and saldo(cuenta_nodo(C.pub, "nint")) > 0)
        comprobar("B cobra su 5 % por invitar a C", isinstance(b_antes, int) and saldo(cuenta_nodo(B.pub, "nint")) > b_antes)
        comprobar("el reclamo firmado con nint1… pasa el saldo de E", saldo(We) == e_antes and e_antes > 0, (saldo(We), e_antes))
        comprobar("un código viejo firmado con cosmos1… también vale (misma cuenta)",
                  saldo(P.convertir(Wf)) == f_antes and f_antes > 0, (saldo(P.convertir(Wf)), f_antes))

        # Reinicio con el mismo red.json: no aparta nada más y sigue.
        h1 = altura()
        parar()
        for i in range(2):
            arrancar(i, nuevo, red2)
        time.sleep(25)
        comprobar("reiniciar no aparta nada más y la cadena sigue",
                  all(len(glob.glob(f"{base}/v{i}/archivo-*")) == 1 for i in range(2)) and (altura() or 0) > (h1 or 0),
                  (h1, altura()))
    finally:
        parar()
    print("RESULTADO:", "todo OK" if not fallos else f"{len(fallos)} fallos", flush=True)
    sys.exit(1 if fallos else 0)


if __name__ == "__main__":
    main()
