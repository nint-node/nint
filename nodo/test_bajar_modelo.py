import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

import nint_nodo as nn


class Ollama:
    def __init__(self, tiene=()):
        self.tiene, self.pulls = set(tiene), []

    def llamar(self, ruta, datos, timeout=0):
        assert ruta == "/api/pull"
        self.pulls.append(datos["model"])
        self.tiene.add(datos["model"])
        return {}


def nodo(d, ollama):
    n = nn.Nodo.__new__(nn.Nodo)
    n.dir, n.estado, n.motor_local, n.ollama = d, {}, False, ollama
    n.registrar = lambda t: None
    return n


M = {"nombre": "qwen3:4b-instruct-2507-q4_K_M", "config": {"H": 2560, "L": 36, "I": 9728, "V": 151936}}


class BajarModelo(unittest.TestCase):
    def test_baja_una_vez_cada_6_horas(self):
        with tempfile.TemporaryDirectory() as t:
            o = Ollama()
            n = nodo(Path(t), o)
            with mock.patch("shutil.disk_usage", return_value=mock.Mock(free=100e9)):
                self.assertTrue(n.bajar_ollama(M))
                self.assertFalse(n.bajar_ollama(M))   # otro intento enseguida: no
                n.estado["bajadas_ollama"][M["nombre"]] = time.time() - 7 * 3600
                self.assertTrue(n.bajar_ollama(M))
            self.assertEqual(o.pulls, [M["nombre"]] * 2)

    def test_sin_disco_no_baja(self):
        with tempfile.TemporaryDirectory() as t:
            o = Ollama()
            n = nodo(Path(t), o)
            with mock.patch("shutil.disk_usage", return_value=mock.Mock(free=6e9)):
                self.assertFalse(n.bajar_ollama(M))
            self.assertEqual(o.pulls, [])


if __name__ == "__main__":
    unittest.main()
