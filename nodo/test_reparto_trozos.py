"""python test_reparto_trozos.py: dirigir por trozos (conf["por_trozos"]) cuando quien tiene el modelo entero no está."""
import copy, json, sys, tempfile, time, unittest
from pathlib import Path
A = Path(__file__).resolve().parent; sys.path.insert(0, str(A)); import nint_reparto as R, nint_presta as P, nint_trozos as nt
def k(p): return (p + "0" * 64)[:64]
LIV, KAY, L1, L2, L3, WV = map(k, ("9bd49ac7", "df0a5c19", "a1", "a2", "a3", "b1")); RL = {"rpc": True, "llama": True}
class T(unittest.TestCase):
    def setUp(s):
        s.t = Path(tempfile.mkdtemp()); s.ah = time.time(); m = json.loads((A / "pruebas-datos" / "qwen4-parcial.json").read_text())
        for x in m["tensores"]:
            if nt.remoto(x) and "f" not in x: x["f"] = "0" * 16
        (s.t / "man.json").write_text(json.dumps(m)); s.man = m
        mod = {"nombre": "q4", "partes": [{x: p[x] for x in ("gguf_url", "sha256", "tamaño")} for p in m["partes"]]}
        s.n = {a: {"ram_gb": r, "disco_gb": g, "presta": dict(RL), "ultima": s.ah} for a, r, g in
               ((KAY, 16, 124), (L1, 16, 60), (L2, 16, 60), (L3, 12, 60))}
        s.conf = {"activo": True, "min_ram_gb": 8, "ssh": {"host": "nint.ch"}, "motor": {}, "modelo": mod, "prestamistas": {},
                  "precarga": {"url": "https://nint.ch/descargas/man.json", "fichero": str(s.t / "man.json")}, "por_trozos": True}
        s.mod = ",".join(p["sha256"] for p in mod["partes"])
        (s.t / "est.json").write_text(json.dumps({"completos": {s.mod: [LIV]}}))
    def pasa(s, conf=None, mas=120):
        s.ah += mas
        return R.auto(conf or s.conf, simulacro=False, nodos=copy.deepcopy(s.n), ahora=s.ah, estado_f=s.t / "est.json", registro_f=s.t / "log",
                      publicar_fn=lambda c: R.publicar(c, s.t / "l", s.t / "p", s.t / "lc"), vivo_fn=lambda p: True,
                      avisar_fn=lambda *a: None, completos_fn=lambda *a: set(), en_uso_fn=lambda p: False, escucha_fn=lambda p: True)
    def o(s): return json.loads((s.t / "p").read_text())["prestamistas"]
    def cubre(s, co):
        """La misma comprobación que hace el nodo (nint_presta.args_trozos): capas contiguas de 0 al final, sin huecos."""
        tr = [P.capas_de(x) for x in co["trozos"]]; self_c = P.capas_de(co)
        s.assertTrue(all(tr) and self_c)
        fin = 0
        for a, b in sorted(tuple(c) for c in tr + [self_c] if c[1] > c[0]):
            s.assertEqual(a, fin); fin = b
        s.assertEqual(fin, s.man["capas"])
    def test_sin_liv_dirige_otro_por_trozos(s):
        r = s.pasa(); co = next(v for v in s.o().values() if v.get("papel") == "coordinador")
        s.assertEqual([x["puerto"] for x in co["trozos"]], [R.PUERTO_RESERVA]); s.assertTrue(P.capas_de(co))   # espera, pero ya baja su parte
        r = s.pasa(mas=R.ESPERA_PRE_TOTAL_S + 60)
        o = s.o(); co = next(v for v in o.values() if v.get("papel") == "coordinador"); quien = next(a for a, v in o.items() if v is co)
        s.assertNotEqual(quien, LIV); s.assertTrue(r.get("por_trozos"))
        s.assertTrue(P.por_trozos(co)); s.cubre(co)
        for a, v in o.items():
            if a != quien:
                s.assertTrue(P.por_trozos(v), a[:8]); s.assertNotIn("precarga", v)
                s.assertEqual(P.capas_de(v), next(P.capas_de(x) for x in co["trozos"] if x["puerto"] == v["puerto"]))
    def test_con_liv_dirige_liv_como_hoy(s):
        s.n[LIV] = {"ram_gb": 32, "disco_gb": 271, "presta": dict(RL), "ultima": s.ah, "win": True}
        s.pasa(); s.pasa(); o = s.o()
        s.assertEqual(o[LIV].get("papel"), "coordinador"); s.assertNotIn("manifiesto", o[LIV])
        s.assertTrue(all("manifiesto" not in v for v in o.values()))
    def test_windows_viejo_no_dirige_por_trozos(s):
        for a in s.n: s.n[a]["win"] = True
        r = s.pasa(); s.assertFalse((s.t / "p").exists() and any(v.get("papel") == "coordinador" for v in s.o().values()))
        s.n[KAY]["app_nueva"] = True; s.pasa(); s.assertEqual(s.o()[KAY].get("papel"), "coordinador")
    def test_sin_disco_no_dirige(s):
        for a in s.n: s.n[a]["disco_gb"] = 15
        s.pasa(); s.assertFalse((s.t / "p").exists() and any(v.get("papel") == "coordinador" for v in s.o().values()))
    def test_sin_interruptor_como_hoy(s):
        c = dict(s.conf); c.pop("por_trozos"); r = s.pasa(conf=c)
        s.assertNotIn("por_trozos", r)
        if (s.t / "p").exists():
            s.assertTrue(all("manifiesto" not in v for v in s.o().values()))
    def test_disco_que_pide(s):
        g0 = R.gb_dirigir_trozos(s.man, 0); g = R.gb_dirigir_trozos(s.man, 10)
        s.assertAlmostEqual(g0 - R.MARGEN_DISCO_TROZOS_GB, nt.bytes_coordinador(s.man, [0, 0]) / 2 ** 30, delta=0.05)
        s.assertGreater(g, g0 + 10)
if __name__ == "__main__":
    unittest.main()
