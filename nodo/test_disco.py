"""python test_disco.py: prestar desde el disco (conf["disco"] + conf["rpc_disco"]): el reparto pide capas según el disco a
Mac/Linux, se lo dice en la orden, y el nodo baja el trozo que lee del disco y lo arranca con GGML_RPC_MMAP_CACHE=1."""
import copy, hashlib, io, json, sys, tarfile, tempfile, time, unittest
from pathlib import Path
from unittest import mock
A = Path(__file__).resolve().parent; sys.path.insert(0, str(A)); import nint_reparto as R, nint_presta as P
import test_reparto_trozos as TT

SHA = "a" * 64
RPC_DISCO = {"version": "rpc-disco-b12977-1", "binarios": {
    p: {"url": f"https://github.com/nint-node/nint/releases/download/rpc-disco-b12977-1/ggml-rpc-server-disco-{p}.tar.gz", "sha256": SHA}
    for p in P.PLATAFORMAS_DISCO}}


class Reparto(TT.T):
    def conf_disco(s, **x):
        return dict(s.conf, disco={"max_gb": 12, "margen_gb": 10}, rpc_disco=RPC_DISCO, **x)

    def test_mac_linux_prestan_su_disco(s):
        n = copy.deepcopy(s.n); n[TT.L3] = dict(n[TT.L3], ram_gb=8, disco_gb=40, presta={"rpc": True, "llama": True, "disco": True})
        q = R.elegir(s.conf_disco(), n, ahora=s.ah)
        p = q["prestamistas"][TT.L3]
        s.assertTrue(p.get("disco")); s.assertEqual(p["memoria_gb"], 7)       # RAM − 1, no RAM − 5
        sin = R.elegir(s.conf, n, ahora=s.ah)["prestamistas"][TT.L3]
        s.assertNotIn("disco", sin); s.assertEqual(sin["memoria_gb"], 3)

    def test_codigo_viejo_no_presta_disco(s):
        """Un equipo cuyo nint_presta aún no sabe leer del disco (no dice "disco") presta solo su memoria, como siempre:
        si no, cargaría en memoria lo que se le pidió para el disco."""
        n = copy.deepcopy(s.n); n[TT.L3] = dict(n[TT.L3], ram_gb=8, disco_gb=40, presta={"rpc": True, "llama": True})
        p = R.elegir(s.conf_disco(), n, ahora=s.ah)["prestamistas"][TT.L3]
        s.assertNotIn("disco", p); s.assertEqual(p["memoria_gb"], 3)

    def test_windows_y_poco_disco_como_siempre(s):
        n = copy.deepcopy(s.n)
        n[TT.L2] = dict(n[TT.L2], win=True); n[TT.L3] = dict(n[TT.L3], ram_gb=8, disco_gb=12)
        q = R.elegir(s.conf_disco(), n, ahora=s.ah)
        s.assertNotIn("disco", q["prestamistas"][TT.L2])
        s.assertNotIn("disco", q["prestamistas"][TT.L3])                     # 12 − 10 = 2 GB: con su memoria aporta 3
        n[TT.L3]["disco_gb"] = 10
        s.assertNotIn("disco", R.elegir(s.conf_disco(), n, ahora=s.ah)["prestamistas"][TT.L3])

    def test_la_orden_lleva_disco_y_el_programa(s):
        c = s.conf_disco(prestamistas={TT.L1: {"puerto": 50101, "memoria_gb": 7, "hasta": s.ah + 99, "disco": True}})
        R.publicar(c, s.t / "l", s.t / "p", s.t / "lc")
        o = json.loads((s.t / "p").read_text())
        s.assertTrue(o["prestamistas"][TT.L1]["disco"]); s.assertEqual(o["rpc_disco"], RPC_DISCO)
        R.publicar(s.conf | {"prestamistas": c["prestamistas"]}, s.t / "l", s.t / "p", s.t / "lc")
        s.assertNotIn("rpc_disco", json.loads((s.t / "p").read_text()))

    def test_carga_cuenta_poca_memoria(s):
        est = {"publicado": {"activo": True, "coordinador": {"clave": TT.KAY, "memoria_local_gb": 11, "hasta": s.ah + 99},
                             "prestamistas": {TT.L1: {"memoria_gb": 7, "disco": True, "hasta": s.ah + 99},
                                              TT.L2: {"memoria_gb": 9, "hasta": s.ah + 99}}}}
        (s.t / "e.json").write_text(json.dumps(est))
        R.carga_al_dia({"carga": True, "carga_registro": str(s.t / "carga.json")}, s.t / "e.json", s.ah)
        t = json.loads((s.t / "carga.json").read_text())["trabajos"]
        gb = {k: v["gb"] for k, v in t["qwen4"].items()}
        s.assertEqual(gb[TT.L1], R.DISCO_RAM_GB); s.assertEqual(gb[TT.L2], 9)


del TT.T


class Nodo(unittest.TestCase):
    def test_valido(s):
        s.assertTrue(P.disco_valido(RPC_DISCO))
        malo = json.loads(json.dumps(RPC_DISCO)); malo["binarios"]["darwin-arm64"]["url"] = "https://example.com/x.tar.gz"
        s.assertFalse(P.disco_valido(malo))
        s.assertFalse(P.disco_valido({"version": "x", "binarios": {"windows-x86_64": RPC_DISCO["binarios"]["linux-x86_64"]}}))
        s.assertFalse(P.disco_valido(None))

    def test_sabe_disco_segun_plataforma(s):
        with mock.patch("nint_motor.plataforma", return_value="linux-x86_64"):
            s.assertTrue(P.sabe_disco({"rpc_disco": RPC_DISCO}))
            s.assertFalse(P.sabe_disco({}))
        with mock.patch("nint_motor.plataforma", return_value="windows-x86_64"):
            s.assertFalse(P.sabe_disco({"rpc_disco": RPC_DISCO}))

    def test_baja_y_comprueba_el_programa(s):
        b = io.BytesIO()
        with tarfile.open(fileobj=b, mode="w:gz") as tf:
            datos = b"#!/bin/sh\n"; ti = tarfile.TarInfo("ggml-rpc-server"); ti.size = len(datos); tf.addfile(ti, io.BytesIO(datos))
        tgz = b.getvalue(); sha = hashlib.sha256(tgz).hexdigest()
        man = json.loads(json.dumps(RPC_DISCO)); man["binarios"]["linux-x86_64"]["sha256"] = sha
        t = Path(tempfile.mkdtemp()); (t / "config.json").write_text("{}")
        with mock.patch("nint_motor.plataforma", return_value="linux-x86_64"):
            exe = P.buscar_rpc_disco(t / "config.json", {"rpc_disco": man}, bajar_fn=lambda u: tgz)
            s.assertEqual(exe.name, "ggml-rpc-server"); s.assertEqual(exe.read_bytes(), datos)
            man["binarios"]["linux-x86_64"]["sha256"] = "b" * 64
            with s.assertRaises(ValueError):
                P.buscar_rpc_disco(t / "config.json", {"rpc_disco": man}, bajar_fn=lambda u: tgz)


class Dispositivo(unittest.TestCase):
    def test_en_mac_el_trozo_del_disco_calcula_en_la_cpu(s):
        s.assertEqual(P.dispositivo_disco(True, "darwin-arm64"), ["-d", "CPU"])
        s.assertEqual(P.dispositivo_disco(True, "darwin-x86_64"), ["-d", "CPU"])
        s.assertEqual(P.dispositivo_disco(True, "linux-x86_64"), [])
        s.assertEqual(P.dispositivo_disco(False, "darwin-arm64"), [])          # el trozo de siempre sigue con Metal
        P.dispositivo_disco(True)                                                # la plataforma de este equipo


if __name__ == "__main__":
    unittest.main()
