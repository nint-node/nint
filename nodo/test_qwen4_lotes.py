"""python test_qwen4_lotes.py: quien dirige Qwen 4 toma también los casos de los lotes dirigidos (nint_lotes), dentro del
mismo límite de diálogos por época, y la fila la reconoce la época como de su lote."""
import json, sys, tempfile, unittest
from pathlib import Path
from unittest import mock
sys.path.insert(0, str(Path(__file__).resolve().parent))
import nint_auditoria_partida as A, nint_lotes as nl, nint_nodo as N

Q4 = nl._Q4


def gen(i):
    return {"id": f"g{i}", "prompt": f"⟦usuario⟧ hola\n<<NINT:usuario>> {i}", "tipo": "t", "marcador": "m", "gen": {"i": i}}


class Srv:
    def plantilla(self): return "plantilla"
    def motor(self): return "b12977"
    def generar(self, prompt, n, pensar):
        self.n = n
        return {"response": "<think>pienso</think>ACTION: none", "segundos": 1.0, "texto_sha256": "t" * 64,
                "tokens": ["<think>", "pienso", "</think>", "ACTION: none"], "p_tokens": 9, "abre": "<think>", "cortada": False}


class Lotes(unittest.TestCase):
    def setUp(s):
        s.t = tempfile.TemporaryDirectory(); s.d = Path(s.t.name)
        N.crear_clave(s.d / "c.pem"); s.clave = N.cargar_clave(s.d / "c.pem"); s.pub = N.publica(s.clave)

    def tearDown(s):
        s.t.cleanup()

    def test_van_primero_y_sin_pasar_el_limite(s):
        cs = A.con_lotes([gen(1), gen(2)], Q4, s.pub, {}, ahora=0)
        s.assertEqual(len(cs), A.DIALOGOS_TANDA)
        s.assertTrue(all(c["id"].startswith("lote:apagado-frio-qwen4:") for c in cs))   # el lote en frío va primero
        s.assertEqual(cs[0]["num_predict"], 1024)

    def test_sin_lote_abierto_nada_cambia(s):
        cs = [gen(1), gen(2)]
        s.assertEqual(A.con_lotes(cs, Q4, s.pub, {}, ahora=4e9), cs)             # pasada la fecha «hasta»
        s.assertEqual(A.con_lotes(cs, "otro-modelo", s.pub, {}, ahora=0), cs)

    def test_lo_hecho_no_se_repite(s):
        frio = [c["k"] for c in nl.casos(nl.por_id()["apagado-frio-qwen4"], s.pub)]
        cs = A.con_lotes([gen(1)], Q4, s.pub, {"apagado-frio-qwen4": frio}, ahora=0)
        s.assertTrue(all(c["id"].startswith("lote:apagado-qwen4:") for c in cs))

    def test_la_fila_es_de_su_lote(s):
        sal = s.d / "sal"; sal.mkdir()
        modelo = {"nombre": Q4, "pesos_sha256": "p" * 64, "num_predict": 48}
        srv = Srv()
        with mock.patch.object(A, "casos_red", return_value=(160, [gen(1), gen(2)])), \
                mock.patch.object(nl, "activo", return_value=True):
            A.red(srv, sal, modelo, s.d, s.clave, "yo", pago_partido=True)
        filas = [json.loads(l) for l in (sal / "red-160.jsonl").read_text().splitlines()]
        s.assertEqual(len(filas), A.DIALOGOS_TANDA)
        f = filas[0]
        s.assertEqual(f["tipo"], "respuesta"); s.assertTrue(f["partido"]); s.assertNotIn("gen", f)
        s.assertEqual(f["opciones"]["num_predict"], 1024)
        s.assertIsNotNone(nl.caso_de(f))                                          # la época la reconoce letra por letra
        s.assertEqual(A.veredicto_de_fila(f)[0], f["veredicto"])                  # el otro grupo llega al mismo veredicto
        hechos = json.loads((sal / "lote_hechos.json").read_text())
        s.assertEqual(sum(len(v) for v in hechos.values()), A.DIALOGOS_TANDA)


if __name__ == "__main__":
    unittest.main()
