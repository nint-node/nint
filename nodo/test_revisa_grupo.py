"""Segundo grupo del modelo partido, el que revisa las respuestas del primero (24 dic) (python3 -m unittest test_revisa_grupo)."""
import json, tempfile, time, unittest
from pathlib import Path
import nint_reparto as n

D = json.load(open("real_margen.json")); N = dict(D["nodos"]); K = lambda p: next(k for k in N if k.startswith(p))
LIV, KAY, MIG, F, G = map(K, ("9bd49ac7", "df0a5c19", "ed72c7fb", "fcce2ee6", "253a9f09"))
BIG, W32 = "58" * 32, "47" * 32      # un Linux de 31 GB con mucho disco y un Windows de 32 GB
N[BIG] = {"ram_gb": 31, "disco_gb": 820, "presta": {"rpc": True, "llama": True}}
N[W32] = {"ram_gb": 32, "disco_gb": 300, "win": True, "app_nueva": True, "presta": {"rpc": True, "llama": True}}


class T(unittest.TestCase):
    def setUp(s):
        s.d = Path(tempfile.mkdtemp()); s.t = time.time(); s.hay = {LIV, F, MIG, G, KAY, BIG, W32}; s.uso = set(); s.n = 0
        s.c = json.loads(json.dumps(dict(D["conf"], atacante={"gb": 3.3, "min_ram_gb": 8, "horas": 3, "salida": str(s.d / "a.json")},
                                         revisa={"activo": True})))
        (s.d / "e.json").write_text(json.dumps({"completos": D["est"]["completos"], "caidos": {}}))

    def pub(s, c): n.publicar(c, s.d / "l", s.d / "p.json", s.d / "co"); s.n += 1
    def o(s): return json.loads((s.d / "p.json").read_text())["prestamistas"]
    def g1(s): return {k: v for k, v in s.o().items() if not v.get("atacante") and not v.get("grupo")}
    def g2(s): return {k: v for k, v in s.o().items() if v.get("grupo") == 2}
    def e2(s): return json.loads((s.d / "e-revisa.json").read_text())

    def pasa(s, mas=120):
        s.t += mas; o = s.o() if (s.d / "p.json").exists() else {}; de = {v["puerto"]: k for k, v in o.items() if "puerto" in v}
        return n.auto(s.c, simulacro=False, nodos={k: dict(d, ultima=s.t if k in s.hay else 0) for k, d in N.items()}, ahora=s.t,
                      estado_f=s.d / "e.json", registro_f=s.d / "r", publicar_fn=s.pub, vivo_fn=lambda p: de.get(p) in s.hay,
                      avisar_fn=lambda *a: None, completos_fn=lambda *a: [], en_uso_fn=lambda p: p in s.uso, escucha_fn=lambda p: False)

    def test_dos_grupos_sin_nadie_en_comun(s):
        r = s.pasa()
        g1, g2 = s.g1(), s.g2()
        s.assertEqual(g1[LIV].get("papel"), "coordinador")
        c2 = [k for k, v in g2.items() if v.get("papel") == "coordinador"]
        s.assertEqual(c2, [BIG], r)                                      # ni Liv (el otro grupo) ni el Windows dirigen
        s.assertFalse(set(g1) & set(g2))
        p1 = {v["puerto"] for v in g1.values() if "puerto" in v}; p2 = {v["puerto"] for v in g2.values() if "puerto" in v}
        s.assertFalse(p1 & p2)
        s.assertEqual({t["puerto"] for t in g2[BIG]["trozos"]}, p2)       # quien dirige el segundo solo usa los suyos
        s.assertEqual({t["puerto"] for t in g1[LIV]["trozos"]}, p1)
        s.assertEqual(r["revisa"]["accion"], "publicar")
        llaves = (s.d / "co").read_text()
        s.assertIn(f"nint-coord-{BIG[:8]}", llaves); s.assertIn(f"nint-coord-{LIV[:8]}", llaves)

    def test_el_atacante_no_toma_los_del_segundo(s):
        s.pasa(); s.pasa()
        at = {k for k, v in s.o().items() if v.get("atacante")}
        s.assertFalse(at & set(s.g2())); s.assertFalse(at & set(s.g1()))

    def test_estable_y_el_primero_vuelve_a_publicar_al_segundo(s):
        s.pasa(); g2 = s.g2(); m = s.n
        s.uso = {v["puerto"] for v in s.o().values() if "puerto" in v and not v.get("atacante")}   # los dos grupos responden
        for _ in range(5):
            s.pasa()
        s.assertEqual(s.g2().keys(), g2.keys())
        s.assertEqual(s.n, m)

    def test_si_el_primero_se_para_el_segundo_se_retira(s):
        s.pasa(); s.assertTrue(s.g2())
        s.uso = {v["puerto"] for v in s.g2().values() if "puerto" in v}     # el segundo está respondiendo
        s.hay -= {F, MIG, G, KAY, W32}
        for _ in range(4):
            s.pasa(2500)
        s.assertEqual(s.g2(), {})
        s.assertFalse(s.e2()["publicado"]["activo"])

    def test_sin_revisa_igual_que_antes(s):
        s.c.pop("revisa"); s.pasa(); s.assertEqual(s.g2(), {}); s.assertFalse((s.d / "e-revisa.json").exists())

    def test_apagar_el_interruptor_retira_el_segundo(s):
        s.pasa(); s.assertTrue(s.g2())
        s.c["revisa"]["activo"] = False; s.pasa()
        s.assertEqual(s.g2(), {}); s.assertTrue(s.g1())

    def test_mismo_dueno_que_el_primero_no_dirige(s):
        orig = n.duenos_red
        n.duenos_red = lambda conf, abrir=None: {LIV: "cosmos1liv", BIG: "cosmos1liv"}
        try:
            s.pasa()
        finally:
            n.duenos_red = orig
        s.assertNotIn(BIG, [k for k, v in s.g2().items() if v.get("papel") == "coordinador"])

    def test_cada_grupo_su_asignacion_de_pago(s):
        hechas = []
        orig, od = n._pagar, n.duenos_red
        n._pagar = lambda conf, orden, coord, pend: hechas.append((coord, pend.name))
        n.duenos_red = lambda conf, abrir=None: {}
        try:
            s.c["pago_partido"] = {"red": "x", "firmante": "/no", "buzon": "https://b", "pendiente": str(s.d / "asig.json")}
            s.pasa()
        finally:
            n._pagar, n.duenos_red = orig, od
        s.assertIn((LIV, "asig.json"), hechas); s.assertIn((BIG, "asig-revisa.json"), hechas)


if __name__ == "__main__":
    unittest.main()
