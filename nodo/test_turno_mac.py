"""25 dic: en un Mac los ciclos salían cada 36 min y no cada 20: el guion gastaba 113 s antes de empezar y el último diálogo
(253 s) se empezaba sin tiempo, así que se perdía el turno siguiente de launchd."""
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

import nint_nodo as nn


def nodo(**cfg):
    n = nn.Nodo.__new__(nn.Nodo)
    n.estado, n.cfg, n.hasta, n.hasta_lotes = {}, {"segundos_ciclo": 900, **cfg}, None, None
    n.memoria_corta = lambda: False
    n.guardar_estado = lambda: None
    return n


def ps(salida):
    return mock.patch("subprocess.run", return_value=mock.Mock(stdout=salida))


class Limite(unittest.TestCase):
    def test_etime(self):
        self.assertEqual([nn._etime(x) for x in ("01:53", " 1:00:05", "1-02:03:04\n")], [113, 3605, 93784])

    def test_cuenta_desde_que_arranco_el_guion(self):
        with mock.patch.object(sys, "platform", "darwin"):
            with ps("   01:53 /bin/bash /Applications/NINT.app/Contents/Resources/ciclo.sh\n"):
                self.assertEqual(nn.limite_turno({}, 10000.0), 10000 - 113 + 1140)
                self.assertIsNone(nn.limite_turno({"trabajo_maximo": True}, 10000.0))
            with ps("01:53 -zsh\n"):       # lanzado a mano: sin límite
                self.assertIsNone(nn.limite_turno({}, 10000.0))
            with ps(""):
                self.assertIsNone(nn.limite_turno({}, 10000.0))
            with ps("30:00 /bin/bash ciclo.sh\n"):   # bajó un modelo: ese turno ya se perdió, se apunta al siguiente
                self.assertEqual(nn.limite_turno({}, 10000.0), 10000 - 1800 + 1140 + 1200 * 2)
        with mock.patch.object(sys, "platform", "linux"), ps("01:53 bash ciclo-nodo.sh\n"):
            self.assertIsNone(nn.limite_turno({}, 10000.0))

    @unittest.skipIf(sys.platform == "win32", "ps")
    def test_con_ps_de_verdad(self):
        with tempfile.TemporaryDirectory() as d:
            g = Path(d) / "ciclo.sh"
            g.write_text(f'sleep 2\n"{sys.executable}" -c "import sys, time, nint_nodo as n; sys.platform = \'darwin\'; '
                         't = time.time(); print(round(n.limite_turno({}, t) - t))"\nexit 0\n')
            r = subprocess.run(["bash", str(g)], capture_output=True, text=True, env={**os.environ, "PYTHONPATH": str(Path(__file__).parent)})
            self.assertLessEqual(abs(int(r.stdout) - 1137), 3, r.stderr)


class Cabe(unittest.TestCase):
    def test_no_empieza_lo_que_no_acaba_a_tiempo(self):
        n = nodo(); n.limite = time.time() + 200
        self.assertTrue(n.cabe("lote|m|x"))            # nunca hecha: se prueba
        n.apuntar_tardanza("lote|m|x", 253)
        self.assertFalse(n.cabe("lote|m|x"))
        n.limite = time.time() + 300
        self.assertTrue(n.cabe("lote|m|x"))
        n.limite = None
        self.assertTrue(n.cabe("lote|m|x"))

    def test_equipo_lento_no_se_queda_sin_hacerlo_nunca(self):
        n = nodo(); n.limite = time.time() + 200
        n.apuntar_tardanza("lote|m|x", 700)
        self.assertTrue(n.cabe("lote|m|x"))

    def test_tardanzas_no_crecen_sin_fin(self):
        n = nodo()
        for i in range(200):
            n.apuntar_tardanza(f"t{i}", i)
        self.assertEqual(len(n.estado["tardanzas"]), 60); self.assertIn("t199", n.estado["tardanzas"])

    def test_salta_la_revision_larga_y_hace_la_corta(self):
        with tempfile.TemporaryDirectory() as d:
            n = nodo(); n.dir, n.nombre = Path(d), "yo"
            n.cfg["pares"] = {"otro": "p"}
            (n.dir / "ajenos" / "otro").mkdir(parents=True)
            n.pendientes_red = lambda: set()
            n.generador = lambda: None
            larga = {"tipo": "respuesta", "firma": "f", "modelo": "m", "lote": {"id": "largo"}, "prompt": "a"}
            corta = {"tipo": "respuesta", "firma": "f", "modelo": "m", "prompt": "b"}
            hechas = []
            n.revisar = lambda fila, *a: hechas.append(fila["prompt"]) or {"ok": 1}
            n.limite = time.time() + 100
            n.apuntar_tardanza("revisar|m|largo", 296); n.apuntar_tardanza("revisar|m|", 20)
            with mock.patch.object(nn, "leer_jsonl", return_value=[larga, corta]), mock.patch.object(nn, "publica", return_value="yo"), \
                    mock.patch.object(nn, "anexar"), mock.patch.object(nn, "firmar"), mock.patch.object(nn, "es_caso_fijo", return_value=False):
                (n.dir / "ajenos" / "otro" / "x.jsonl").write_text("")
                self.assertEqual(n.verificar_ajenas(None, [], 10, "v", "c"), 1)
                self.assertEqual(hechas, ["b"])
                n.limite = time.time() + 1000          # ciclo siguiente: la larga no se había dado por hecha
                n.verificar_ajenas(None, [], 10, "v", "c")
            self.assertEqual(hechas, ["b", "a"])


if __name__ == "__main__":
    unittest.main()
