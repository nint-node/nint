"""Trabajo continuo (19 dic, Sebastian: «las pruebas no pueden parar nunca»): el ciclo no se para en un número fijo
de pruebas; sigue hasta acabar las de la época o hasta segundos_ciclo."""
import tempfile, time, unittest
from pathlib import Path

import nint_nodo as nn


def nodo(cfg):
    n = object.__new__(nn.Nodo)
    n.nombre, n.dir, n.estado, n.cfg = "yo", Path(tempfile.mkdtemp()), {}, cfg
    return n


class TestTiempo(unittest.TestCase):
    def test_sin_limite_si_no_es_continuo(self):
        n = nodo({"continuo": False})
        self.assertFalse(n.sin_tiempo())   # hasta = None

    def test_se_acaba_el_tiempo(self):
        n = nodo({})
        n.hasta = time.time() - 1
        self.assertTrue(n.sin_tiempo())
        n.hasta = time.time() + 60
        self.assertFalse(n.sin_tiempo())

    def test_en_mac_el_ciclo_cabe_en_el_turno_del_lanzador(self):
        viejo = nn.sys.platform
        self.addCleanup(setattr, nn.sys, "platform", viejo)
        nn.sys.platform = "darwin"
        self.assertEqual(nn.segundos_ciclo({}), 900)
        self.assertEqual(nn.segundos_ciclo({"segundos_ciclo": 600}), 600)
        nn.sys.platform = "linux"
        self.assertEqual(nn.segundos_ciclo({}), 1080)

    def test_generar_para_al_acabar_el_tiempo(self):
        n = nodo({})
        n.hasta = time.time() - 1
        n.memoria_corta = lambda: False
        n.orden_casos = lambda: [{"id": "x"}]
        n.casos_generados = lambda clave, m: ([{"gen": {"j": 0}}] * 50, f"{m}|1")
        self.assertEqual(n.generar_propias(None, [{"nombre": "m"}], 10**6, "ov", "cpu"), 0)


if __name__ == "__main__":
    unittest.main()
