"""Una respuesta pendiente que un nodo se saltó (pasó de su tiempo, o el modelo no estaba listo) se vuelve a intentar, hasta
tres veces y hasta que una vuelva a fallar en el ciclo; lo que ya tiene veredicto firmado no se repite."""
import json, tempfile, unittest
from pathlib import Path
from unittest import mock

import nint_nodo as nn

M = {"nombre": "m", "pesos_sha256": "p", "plantilla_sha256": "t"}


class Saltadas(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.d = Path(t.name)
        (self.d / "ajenos" / "par").mkdir(parents=True)
        self.filas = []
        self.n = nn.Nodo.__new__(nn.Nodo)
        self.n.nombre, self.n.dir, self.n.cfg = "yo", self.d, {"pares": {"par": "otro"}, "modelos": [M]}
        self.n.estado, self.n.estado_path = {}, self.d / "estado.json"
        self.n.memoria_corta = self.n.sin_tiempo = lambda: False
        self.vistas, self.pasa = [], lambda i, vez: True
        self.n.revisar = self.revisar
        for p in (mock.patch.object(nn, "firmar", side_effect=lambda k, x: x), mock.patch.object(nn, "publica", return_value="yo"),
                  mock.patch.object(nn, "_lotes_prioritarios", return_value=({"antes"}, {"antes", "prio"}))):
            p.start()
            self.addCleanup(p.stop)

    def llegan(self, *ies, lote=None):
        self.filas += [{"tipo": "respuesta", "firma": "x", "clave_publica": "otro", "clase_hw": "c", "modelo": "m", "pesos_sha256": "p",
                        "plantilla_sha256": "t", "prompt": f"p{i}", "i": i, **({"lote": {"id": lote}} if lote else {})} for i in ies]
        (self.d / "ajenos" / "par" / "a.jsonl").write_text("".join(json.dumps(f) + "\n" for f in self.filas))
        self.pendientes(*[f["i"] for f in self.filas])

    def h(self, i):
        return nn.sha(nn.canon(next(f for f in self.filas if f["i"] == i)))

    def pendientes(self, *ies):
        (self.d / "pendientes-red.json").write_text(json.dumps({"epoca": 1, "ids": [self.h(i) for i in ies]}))

    def revisar(self, fila, clave, pub, por_nombre, *a):
        i = fila["i"]
        self.vistas.append(i)
        if "m" not in por_nombre:
            return None
        if not self.pasa(i, self.vistas.count(i)):
            raise nn.FueraDePlazo
        return {"tipo": "verificacion", "respuesta_sha256": nn.sha(nn.canon(fila)), "resultado": "ACEPTADA"}

    def ciclo(self, modelos=(M,), rondas=2):
        """Lo que se revisa en un ciclo, que llama varias veces a verificar_ajenas."""
        antes, self.n.reintentada = len(self.vistas), False
        self.n.saltadas_ciclo = set()
        for _ in range(rondas):
            self.n.verificar_ajenas(None, list(modelos), 10**6, "v", "c", True)
        return self.vistas[antes:]

    def test_falla_dos_veces_y_sale_a_la_tercera(self):
        self.llegan(1)
        self.pasa = lambda i, vez: vez == 3
        self.assertEqual([self.ciclo(rondas=1) for _ in range(5)], [[1], [1], [1], [], []])
        self.assertIn(self.h(1), self.n.con_veredicto())
        self.assertEqual(self.n.estado["sin_veredicto"], {self.h(1): 0})

    def test_la_que_nunca_sale_para_a_los_tres(self):
        self.llegan(1)
        self.pasa = lambda i, vez: False
        for _ in range(6):
            self.ciclo()
        self.assertEqual(self.vistas, [1, 1, 1])

    def test_sin_prioridad_detras_de_las_nuevas(self):
        self.llegan(1, 2, 3)
        self.pasa = lambda i, vez: False
        self.assertEqual(sorted(self.ciclo(rondas=1)), [1, 2, 3])
        self.llegan(4)
        self.pasa = lambda i, vez: True
        v = self.ciclo(rondas=3)
        self.assertEqual((v[0], sorted(v)), (4, [1, 2, 3, 4]))   # la nueva primero; si salen bien, todas las saltadas detrás
        self.assertEqual(self.ciclo(), [])

    def test_si_una_vuelve_a_fallar_se_para(self):
        self.llegan(1, 2, 3)
        self.pasa = lambda i, vez: False
        self.ciclo(rondas=1)
        self.assertEqual(len(self.ciclo(rondas=3)), 1)

    def test_con_prioridad_delante_de_las_nuevas(self):
        """El caso del 2 ene: una cola de nuevas que no se acaba nunca y las saltadas detrás."""
        self.llegan(1, 2, lote="prio")
        self.pasa = lambda i, vez: False
        self.ciclo(rondas=1)
        self.pasa = lambda i, vez: True
        self.llegan(3, lote="antes")
        self.llegan(4, lote="prio")
        self.llegan(5)
        v = self.ciclo(rondas=1)
        self.assertEqual((v[0], sorted(v[1:3]), v[3:]), (3, [1, 2], [4, 5]))

    def test_apuntadas_antes_del_cambio(self):
        self.llegan(1, 2)
        self.n.estado = {"verificadas": [self.h(1), self.h(2)], "reverificadas": [self.h(1), self.h(2)]}
        (self.d / "verificaciones").mkdir()
        (self.d / "verificaciones" / "a.jsonl").write_text(json.dumps({"respuesta_sha256": self.h(1), "resultado": "RECHAZADA"}) + "\n")
        self.pasa = lambda i, vez: False
        for _ in range(5):
            self.ciclo()
        self.assertEqual(self.vistas, [2, 2])                # la 1 ya tenía veredicto; la 2 llevaba un intento

    def test_modelo_no_listo_no_la_da_por_saltada(self):
        self.llegan(1)
        for _ in range(4):
            self.assertEqual(self.ciclo(modelos=()), [])
        self.assertEqual(self.n.estado.get("sin_veredicto"), {})
        self.assertEqual(self.ciclo(), [1])
        self.assertEqual(self.ciclo(), [])

    def test_una_sola_lectura(self):
        self.llegan(1, 2, 3)
        self.pasa = lambda i, vez: False
        self.ciclo(rondas=1)
        self.llegan(4)
        leidas, leer = [], nn.leer_jsonl
        with mock.patch.object(nn, "leer_jsonl", side_effect=lambda f: leidas.append(Path(f).parent.name) or leer(f)), \
                mock.patch.object(self.n, "con_veredicto", wraps=self.n.con_veredicto) as firmadas:
            self.assertEqual(len(self.ciclo(rondas=1)), 2)       # la nueva y una saltada (que falla), con una pasada por «ajenos»
            self.assertEqual((leidas.count("par"), firmadas.call_count), (1, 1))
            self.n.verificar_ajenas(None, [M], 10**6, "v", "c", True)
            self.assertEqual((leidas.count("par"), firmadas.call_count), (2, 1))   # ya se reintentó una: no mira las firmas

    def test_se_olvida_al_dejar_de_estar_pendiente(self):
        self.llegan(1, 2)
        self.pasa = lambda i, vez: False
        self.ciclo(rondas=1)
        self.pendientes(2)
        self.ciclo()
        self.assertEqual(list(self.n.estado["sin_veredicto"]), [self.h(2)])


if __name__ == "__main__":
    unittest.main()
