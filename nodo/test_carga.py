"""python test_carga.py: nint_carga (tope por equipo, reparto entre todos, turnos, cadenas cortas) y su uso en nint_reparto."""
import copy, json, sys, tempfile, time, unittest
from pathlib import Path
A = Path(__file__).resolve().parent; sys.path.insert(0, str(A)); import nint_reparto as R, nint_carga as C, nint_trozos as nt
def k(p): return (p + "0" * 64)[:64]
LIV, KAY, L1, L2, L3, L4, L5 = map(k, ("9bd49ac7", "df0a5c19", "a1", "a2", "a3", "a4", "a5")); RL = {"rpc": True, "llama": True}

class Modulo(unittest.TestCase):
    def test_tope(s):
        s.assertEqual([C.tope_gb(r) for r in (32, 16, 12, 8, 6, 4)], [16, 8, 6, 4, 2, 0])
        s.assertEqual(C.tope_gb(16, 2), 2)
    def test_comprometido_suma_todo_menos_lo_suyo_y_lo_caducado(s):
        t = {"qwen4": {KAY: {"gb": 5, "hasta": 2e9}}, "atacante": {KAY: {"gb": 2, "hasta": 2e9}, L1: {"gb": 9, "hasta": 2e9}},
             "viejo": {KAY: {"gb": 9, "hasta": 1}}}
        dec = [{"tipo": "entrena", "gb": 3.7, "hasta": 2e9}, {"tipo": "juez", "gb": 4, "hasta": 1}, "basura"]
        s.assertEqual(C.comprometido(KAY, t, "qwen4", dec, ahora=1e9), 5.7)
        s.assertEqual(C.libre_gb(KAY, {"ram_gb": 16, "trabajos": dec}, t, "qwen4", ahora=1e9), 2.3)
        s.assertEqual(C.libre_gb(KAY, {"ram_gb": 16, "trabajos": dec}, t, "atacante", ahora=1e9), 0)   # ya está en su tope
    def test_ayuda_en_todas_hasta_su_tope(s):
        # 16 GB: tope 8. Presta 4 a Qwen 4, entrena 3,7 y sus rondas 1: aún cabe; el atacante ya solo puede 0 (8 − 8,7 < 0)
        t = {"qwen4": {KAY: {"gb": 4, "hasta": 2e9}}}
        dec = [{"tipo": "entrena", "gb": 3.7, "hasta": 2e9}, {"tipo": "rondas", "gb": 1, "hasta": 2e9}]
        s.assertEqual(C.libre_gb(KAY, {"ram_gb": 16, "trabajos": dec[:1]}, t, "atacante", ahora=1e9), 0.3)
        s.assertEqual(C.libre_gb(KAY, {"ram_gb": 16, "trabajos": dec}, t, "atacante", ahora=1e9), 0)
        s.assertEqual(C.libre_gb(KAY, {"ram_gb": 16, "trabajos": dec}, t, "qwen4", ahora=1e9), 3.3)
    def test_reparte_entre_mas_y_nadie_pasa_del_60(s):
        caps = {KAY: 8, L1: 7.5, L2: 3, L3: 3, L4: 1.2}
        g = C.elegir_grupo(22, caps, local=16); r = C.reparto(22, {x: caps[x] for x in g}, 16)
        s.assertGreaterEqual(len(g), 3); s.assertNotIn(L4, g)              # el de 1,2 GB solo alargaría la cadena
        s.assertTrue(all(r[x] <= caps[x] * C.CARGA_OBJETIVO + 1e-6 for x in g))
    def test_turnos_el_que_mas_trabajo_va_al_final(s):
        T = 1.8e9; t = C.turnos_al_dia(None, {}, T); t = C.turnos_al_dia(t, {KAY: 5, L1: 5}, T + 3600)
        g = C.elegir_grupo(10, {KAY: 8, L1: 8, L2: 8, L3: 8}, t, local=4)
        s.assertEqual(g[:2], [L2, L3])
        t2 = C.turnos_al_dia(t, {}, T + 3600 + 48 * 3600)                    # dos días después ya casi no pesa
        s.assertLess(t2["gbh"][KAY], 1)
    def test_cadena_corta_salvo_que_haga_falta(s):
        caps = {k(f"b{i}"): 3 for i in range(10)}
        s.assertEqual(len(C.elegir_grupo(10, caps, local=2)), C.MAX_PRESTADORES)
        s.assertEqual(len(C.elegir_grupo(20, caps, local=2)), 6)             # sin más no llega: se alarga
        s.assertIsNone(C.elegir_grupo(40, caps, local=2))
    def test_grupos_en_paralelo(s):
        caps = {KAY: 8, L1: 8, L2: 8, L3: 8, L4: 8, L5: 8}
        gs = C.grupos(12, caps, locales={KAY: 8, L1: 8, L2: 8, L3: 8, L4: 8, L5: 8})
        s.assertEqual(len(gs), 2); s.assertFalse(set(gs[0][1] + [gs[0][0]]) & set(gs[1][1] + [gs[1][0]]))
    def test_registro_comun(s):
        f = Path(tempfile.mkdtemp()) / "carga.json"
        C.apuntar("qwen4", {KAY: {"gb": 5, "hasta": 2e9}}, f); C.apuntar("atacante", {L1: {"gb": 2, "hasta": 2e9}}, f)
        C.apuntar("qwen4", {}, f)
        s.assertEqual(set(C.leer(f)["trabajos"]), {"atacante"})

class EnReparto(unittest.TestCase):
    def setUp(s):
        s.t = Path(tempfile.mkdtemp()); s.ah = time.time(); m = json.loads((A / "pruebas-datos" / "qwen4-parcial.json").read_text())
        for x in m["tensores"]:
            if nt.remoto(x) and "f" not in x: x["f"] = "0" * 16
        (s.t / "man.json").write_text(json.dumps(m))
        mod = {"nombre": "q4", "partes": [{x: p[x] for x in ("gguf_url", "sha256", "tamaño")} for p in m["partes"]]}
        s.n = {a: {"ram_gb": r, "disco_gb": g, "presta": dict(RL), "ultima": s.ah} for a, r, g in
               ((LIV, 32, 200), (KAY, 16, 124), (L1, 16, 60), (L2, 8, 60), (L3, 8, 60), (L4, 8, 60))}
        s.conf = {"activo": True, "min_ram_gb": 8, "ssh": {"host": "nint.ch"}, "motor": {}, "modelo": mod, "prestamistas": {},
                  "precarga": {"url": "https://nint.ch/descargas/man.json", "fichero": str(s.t / "man.json")}, "por_trozos": True}
        s.mod = ",".join(p["sha256"] for p in mod["partes"])
        (s.t / "est.json").write_text(json.dumps({"completos": {s.mod: [LIV]}}))
    def pasa(s, conf, mas=120, nodos=None, pub=None):
        s.ah += mas
        return R.auto(conf, simulacro=False, nodos=copy.deepcopy(nodos or s.n), ahora=s.ah, estado_f=s.t / "est.json", registro_f=s.t / "log",
                      publicar_fn=pub or (lambda c: R.publicar(c, s.t / "l", s.t / "p", s.t / "lc")), vivo_fn=lambda p: True,
                      avisar_fn=lambda *a: None, completos_fn=lambda *a: {LIV}, en_uso_fn=lambda p: False, escucha_fn=lambda p: True)
    def presta(s):
        o = json.loads((s.t / "p").read_text())["prestamistas"]; pub = json.loads((s.t / "est.json").read_text())["publicado"]
        return {a: v["memoria_gb"] for a, v in pub["prestamistas"].items() if not v.get("repuesto")}, o
    def test_con_tope_nadie_pasa_y_se_reparte(s):
        conf = dict(s.conf, carga=True, carga_registro=str(s.t / "carga.json"))
        s.pasa(conf); pr, o = s.presta()
        for a, gb in pr.items():
            s.assertLessEqual(gb, C.tope_gb(s.n[a]["ram_gb"]) + 1e-6, a[:4])
        s.assertEqual(len(pr), 4); s.assertNotIn(L4, pr)                  # 4 en la cadena; el último queda libre
        tot = sum(pr.values()) + json.loads((s.t / "est.json").read_text())["publicado"]["coordinador"]["memoria_local_gb"]
        s.assertLessEqual(22 / tot, C.CARGA_OBJETIVO + 0.01)                # cada uno usa ≤ 60 % de su tope
        co = next(a for a, v in o.items() if v.get("papel") == "coordinador")
        s.assertLessEqual(o[co].get("memoria_local_gb", 0), C.tope_gb(s.n[co]["ram_gb"]) + 1e-6)
        reg = C.leer(s.t / "carga.json"); s.assertIn("qwen4", reg["trabajos"])
        s.assertIn("turnos", json.loads((s.t / "est.json").read_text()))
    def test_entrenar_declarado_resta(s):
        conf = dict(s.conf, carga=True, carga_registro=str(s.t / "carga.json"))
        n = copy.deepcopy(s.n); n[KAY]["trabajos"] = [{"tipo": "entrena", "gb": 7, "hasta": s.ah + 9999}]
        s.pasa(conf, nodos=n); pr, _ = s.presta()
        s.assertLessEqual(pr.get(KAY, 0), 1 + 1e-6)
    def test_otro_trabajo_del_servidor_resta_pero_el_atacante_no(s):
        f = s.t / "carga.json"; C.apuntar("juez", {L1: {"gb": 8, "hasta": s.ah + 9999}}, f)
        C.apuntar("atacante", {KAY: {"gb": 8, "hasta": s.ah + 9999}}, f)   # el modelo partido va primero: el atacante suelta
        s.pasa(dict(s.conf, carga=True, carga_registro=str(f))); pr, _ = s.presta()
        s.assertNotIn(L1, pr); s.assertIn(KAY, pr)
    def test_atacante_con_tope(s):
        f = s.t / "carga.json"; n = {L1: dict(s.n[L1]), L2: dict(s.n[L2])}
        conf = dict(s.conf, carga=True, carga_registro=str(f), activo=False,
                    atacante={"gb": 3.3, "salida": str(s.t / "at.json"), "min_ram_gb": 4, "horas": 3})
        r = s.pasa(conf, nodos=n, pub=lambda c: None); s.assertNotIn("atacante_error", r); at = json.loads((s.t / "est.json").read_text())["atacante"]
        s.assertTrue(at); s.assertTrue(all(v["memoria_gb"] <= C.tope_gb(n[k]["ram_gb"]) for k, v in at.items()))

if __name__ == "__main__":
    unittest.main()
