"""python test_atacante_memoria.py: el atacante grande pide memoria prestada y espera por ella al renovarse (nint_coordinador),
y el reparto se la guarda mientras la pide (nint_reparto)."""
import copy, json, sys, tempfile, time, unittest
from pathlib import Path
from unittest import mock
A = Path(__file__).resolve().parent; sys.path.insert(0, str(A))
import nint_coordinador as NC, nint_reparto as R, nint_rsi as RSI
import test_carga as TC

GGUF4 = "/no/existe/4b.gguf"


def base_con_rsi(t: Path, prestamo: dict | None = None) -> Path:
    (t / "conf").mkdir(parents=True)
    (t / "presta.json").write_text(json.dumps(prestamo or {"hasta": 0, "trozos": []}))
    (t / "conf" / "rsi.json").write_text(json.dumps({
        "auditado_b": 4.0, "prestamo_json": str(t / "presta.json"),
        "bases": [{"modelo": "qwen3:1.7b", "tamano_b": 1.7},
                  {"modelo": "qwen3:4b-instruct-2507", "tamano_b": 4.0, "ram_gb": 3, "gguf": GGUF4}]}))
    return t


class Coordinador(unittest.TestCase):
    def test_pide_y_espera_y_al_final_escribe_con_lo_que_quepa(self):
        t = base_con_rsi(Path(tempfile.mkdtemp()))
        red = {"atacante_espera_memoria_s": 900, "atacante_max_s": 1200}
        g = NC.grande_que_falta(t)
        self.assertEqual((g["modelo"], g["cabe"]), ("qwen3:4b-instruct-2507", False))
        self.assertTrue(NC.esperar_memoria(t, red, 30, ahora=1000))
        p = json.loads((t / NC.PIDE_MEMORIA).read_text())
        self.assertEqual((p["modelo"], p["gb"]), ("qwen3:4b-instruct-2507", 3.0))
        self.assertGreater(p["hasta"], 1000 + 900 + 1200)
        self.assertTrue(NC.esperar_memoria(t, red, 30, ahora=1600))
        self.assertFalse(NC.esperar_memoria(t, red, 30, ahora=1950))      # 15 min: escribe el pequeño

    def test_con_memoria_no_espera(self):
        t = base_con_rsi(Path(tempfile.mkdtemp()))
        with mock.patch.object(RSI, "cabe", return_value=(True, ["127.0.0.1:50800"])):
            self.assertFalse(NC.esperar_memoria(t, {}, 30, ahora=1000))
        self.assertTrue((t / NC.PIDE_MEMORIA).exists())                   # la sigue pidiendo mientras escribe

    def test_sin_atacante_grande_no_pide(self):
        t = Path(tempfile.mkdtemp())
        self.assertFalse(NC.esperar_memoria(t, {}, 30, ahora=1000))       # sin rsi.json
        t = base_con_rsi(Path(tempfile.mkdtemp()))
        c = json.loads((t / "conf" / "rsi.json").read_text()); c["auditado_b"] = 1.5
        (t / "conf" / "rsi.json").write_text(json.dumps(c))
        self.assertIsNone(NC.grande_que_falta(t))                        # el pequeño basta y corre en el servidor
        NC.pedir_memoria(t, {"modelo": "x", "ram_gb": 3}, 9e9); NC.pedir_memoria(t, None, 0)
        self.assertFalse((t / NC.PIDE_MEMORIA).exists())


class Reparto(TC.EnReparto):
    def conf_at(s, pide_hasta=None):
        f = s.t / "pide.json"
        if pide_hasta:
            f.write_text(json.dumps({"modelo": "qwen3:4b-instruct-2507", "gb": 3, "hasta": pide_hasta}))
        return {"gb": 3.3, "salida": str(s.t / "at.json"), "min_ram_gb": 4, "horas": 3, "pide": str(f)}

    def test_pide_vigente(s):
        s.assertIsNone(R.pide_atacante({"atacante": s.conf_at()}, s.ah))
        s.assertTrue(R.pide_atacante({"atacante": s.conf_at(s.ah + 60)}, s.ah))
        s.assertIsNone(R.pide_atacante({"atacante": s.conf_at(s.ah - 1)}, s.ah))

    def test_con_peticion_usa_tambien_los_que_podrian_dirigir(s):
        n = {TC.L1: dict(s.n[TC.L1])}
        (s.t / "est.json").write_text(json.dumps({"completos": {s.mod: [TC.L1]}}))
        sin = s.pasa(dict(s.conf, activo=False, atacante=s.conf_at()), nodos=n, pub=lambda c: None)
        s.assertEqual(sin.get("atacante"), [])                            # sin petición: se guarda para el modelo partido
        con = s.pasa(dict(s.conf, activo=False, atacante=s.conf_at(s.ah + 3600)), nodos=n, pub=lambda c: None)
        s.assertEqual(con.get("atacante"), [TC.L1[:16]]); s.assertEqual(con.get("atacante_pide"), "qwen3:4b-instruct-2507")

    def test_con_peticion_no_le_da_un_nodo_que_le_falla_al_modelo_partido(s):
        n = {TC.L1: dict(s.n[TC.L1])}
        (s.t / "est.json").write_text(json.dumps({"caidos": {TC.L1: s.ah + 1000}}))
        r = s.pasa(dict(s.conf, activo=False, atacante=s.conf_at(s.ah + 3600)), nodos=n, pub=lambda c: None)
        s.assertEqual(r.get("atacante"), [])

    def _con_l1_del_atacante(s, pide: bool):
        n = {TC.LIV: dict(s.n[TC.LIV]), TC.L1: dict(s.n[TC.L1])}      # el modelo partido necesita a L1
        est = json.loads((s.t / "est.json").read_text())
        est["atacante"] = {TC.L1: {"puerto": 50800, "memoria_gb": 11, "hasta": s.ah + 9000, "min_ram_gb": 4, "desde": s.ah - 60}}
        (s.t / "est.json").write_text(json.dumps(est))
        return s.pasa(dict(s.conf, atacante=s.conf_at(s.ah + 3600 if pide else None)), nodos=n, pub=lambda c: None)

    def test_sin_peticion_el_modelo_partido_le_quita_el_nodo(s):
        r = s._con_l1_del_atacante(False)
        s.assertEqual((r["accion"], r["espera_a"], r["atacante"]), ("espera", [TC.L1[:16]], []))

    def test_con_peticion_el_modelo_partido_no_le_quita_sus_nodos(s):
        r = s._con_l1_del_atacante(True)
        s.assertNotEqual(r["accion"], "espera"); s.assertEqual(r["atacante"], [TC.L1[:16]])

    def test_con_peticion_el_modelo_partido_si_recupera_a_quien_dirige(s):
        # 20 dic: el atacante retenía a Liv (la única con el modelo entero) en su renovación y Qwen 4 no se formaba
        est = json.loads((s.t / "est.json").read_text()); est["completos"] = {s.mod: [TC.L1]}
        (s.t / "est.json").write_text(json.dumps(est))
        r = s._con_l1_del_atacante(True)
        s.assertEqual((r["accion"], r["espera_a"], r["atacante"]), ("espera", [TC.L1[:16]], []))

    def _liv_del_atacante(s, pide: bool, **cambio):
        n = {TC.KAY: dict(s.n[TC.KAY]), TC.L1: dict(s.n[TC.L1], **cambio)}
        est = json.loads((s.t / "est.json").read_text())
        est["atacante"] = {TC.L1: {"puerto": 50800, "memoria_gb": 11, "hasta": s.ah + 9000, "min_ram_gb": 4, "desde": s.ah - 600}}
        est["puerto_de"] = {TC.KAY: 50800}                                 # el otro tuvo ese puerto otro día
        (s.t / "est.json").write_text(json.dumps(est))
        r = s.pasa(dict(s.conf, activo=False, atacante=s.conf_at(s.ah + 3600 if pide else None)), nodos=n, pub=lambda c: None)
        return r, json.loads((s.t / "est.json").read_text())

    def test_en_la_renovacion_no_le_cambia_el_prestamista_aunque_pierda_la_senal(s):
        # 19 dic 03:32 y 09:42: Liv prestaba al atacante, con su túnel vivo, y el reparto la cambió justo al arrancar
        r, est = s._liv_del_atacante(True, ultima=s.ah - 5 * 3600)
        s.assertEqual(r["atacante"], [TC.L1[:16]])
        s.assertEqual(est["atacante"][TC.L1]["puerto"], 50800)

    def test_si_lo_cambia_no_le_da_el_puerto_que_aun_ocupa_el_anterior(s):
        r, est = s._liv_del_atacante(False, ultima=s.ah - 5 * 3600)       # sin petición: sin señal, sale
        s.assertEqual(r["atacante"], [TC.KAY[:16]])
        s.assertNotEqual(est["atacante"][TC.KAY]["puerto"], 50800)


del TC.EnReparto   # no repetir aquí sus pruebas


class PuertoFijo(unittest.TestCase):
    """Un nodo que ya tuvo puerto (del modelo partido o del atacante) recibe ese mismo si está libre."""
    conf = {"atacante": {"gb": 3, "min_ram_gb": 4, "horas": 3}}
    nodos = {"a" * 64: {"ram_gb": 16, "presta": {"rpc": True}}}

    def test_reusa_su_puerto_de_antes(self):
        import nint_presta_atacante as pa
        e = pa.elegir(self.conf, self.nodos, ahora=1000, previos={"a" * 64: 50101})
        self.assertEqual(e["a" * 64]["puerto"], 50101)

    def test_si_esta_ocupado_toma_uno_nuevo(self):
        import nint_presta_atacante as pa
        e = pa.elegir(self.conf, self.nodos, ahora=1000, previos={"a" * 64: 50101}, puertos_ocupados={50101})
        self.assertEqual(e["a" * 64]["puerto"], 50800)

    def test_puerto_raro_no_se_reusa(self):
        import nint_presta_atacante as pa
        e = pa.elegir(self.conf, self.nodos, ahora=1000, previos={"a" * 64: 22})
        self.assertEqual(e["a" * 64]["puerto"], 50800)


    def test_del_atacante_al_modelo_partido_conserva_su_puerto(self):
        import test_presta as TP
        nodos = {"a" * 64: {"ram_gb": 32, "disco_gb": 80, "ultima": 1, "presta": {"rpc": True, "llama": True}},
                 "b" * 64: {"ram_gb": 16, "disco_gb": 10, "ultima": 1, "presta": {"rpc": True, "llama": True}},
                 "c" * 64: {"ram_gb": 16, "disco_gb": 10, "ultima": 1, "presta": {"rpc": True, "llama": True}}}
        conf = {"modelo": TP.MODELO, "ssh": TP.SSH, "motor": TP.MOTOR, "_puertos_de": {"b" * 64: 50801}}
        pr = R.elegir(conf, nodos)["prestamistas"]
        self.assertEqual(pr["b" * 64]["puerto"], 50801)
        self.assertNotEqual(pr["c" * 64]["puerto"], 50801)
        conf["_puertos_atacante"] = [50801]                     # si el atacante lo sigue usando, uno nuevo
        self.assertNotEqual(R.elegir(conf, nodos)["prestamistas"]["b" * 64]["puerto"], 50801)

if __name__ == "__main__":
    unittest.main()
