import json
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

import nint_nodo as nn


class Ollama:
    def __init__(self, tiene=(), falla=False, espera=None):
        self.tiene, self.pulls, self.falla, self.espera = set(tiene), [], falla, espera

    def huella(self, nombre):
        if nombre not in self.tiene:
            raise RuntimeError("404")
        return {}

    def llamar(self, ruta, datos, timeout=0):
        if ruta != "/api/pull":
            return {}
        self.pulls.append(datos["model"])
        if self.espera:
            self.espera.wait(10)
        if self.falla:
            raise OSError("cortado")
        self.tiene.add(datos["model"])
        return {}


def nodo(d, ollama):
    n = nn.Nodo.__new__(nn.Nodo)
    n.dir, n.estado, n.motor_local, n.ollama = d, {}, False, ollama
    n.registrar = lambda t: None
    return n


M = {"nombre": "qwen3:4b-instruct-2507-q4_K_M", "config": {"H": 2560, "L": 36, "I": 9728, "V": 151936}}


class BajarModelo(unittest.TestCase):
    def test_si_falla_no_insiste_en_6_horas(self):
        with tempfile.TemporaryDirectory() as t:
            o = Ollama(falla=True)
            n = nodo(Path(t), o)
            with mock.patch("shutil.disk_usage", return_value=mock.Mock(free=100e9)):
                self.assertFalse(n.bajar_ollama(M))
                self.assertFalse(n.bajar_ollama(M))   # otro intento enseguida: no
                self.assertEqual(len(o.pulls), 1)
                (Path(t) / "bajadas-fallidas.json").write_text(json.dumps({M["nombre"]: time.time() - 7 * 3600}))
                o.falla = False
                self.assertTrue(n.bajar_ollama(M))
            self.assertEqual(o.pulls, [M["nombre"]] * 2)

    def test_sin_disco_no_baja(self):
        with tempfile.TemporaryDirectory() as t:
            o = Ollama()
            n = nodo(Path(t), o)
            with mock.patch("shutil.disk_usage", return_value=mock.Mock(free=6e9)):
                self.assertFalse(n.bajar_ollama(M))
            self.assertEqual(o.pulls, [])

    def ciclo(self, t, o):
        n = nodo(Path(t), o)
        n.cfg = {"modelos": [{"nombre": "viejo"}, {"nombre": "nuevo"}]}
        n.hasta = time.time() + 5
        return n

    def test_trabaja_con_los_que_tiene_mientras_baja_el_nuevo(self):
        with tempfile.TemporaryDirectory() as t, mock.patch.object(nn, "equipo_justo", return_value=False), \
                mock.patch.object(nn, "holgura_gb", return_value=None), mock.patch("shutil.disk_usage", return_value=mock.Mock(free=100e9)):
            llega = threading.Event()
            n = self.ciclo(t, Ollama({"viejo"}, espera=llega))
            t0 = time.time()
            self.assertEqual([m["nombre"] for m in n.con_modelos()], ["viejo"])   # no espera a la descarga
            self.assertLess(time.time() - t0, 2)
            time.sleep(.1)
            self.assertIs(nn.leer_estado(Path(t) / "bajando.json")["espera"], False)
            llega.set(); n.rematar_bajada()
            self.assertFalse(n.bajada.is_alive())
            self.assertFalse((Path(t) / "bajando.json").exists())
            self.assertEqual([m["nombre"] for m in n.con_modelos()], ["viejo", "nuevo"])   # en el ciclo siguiente

    def test_sin_ninguno_espera_al_primero(self):
        with tempfile.TemporaryDirectory() as t, mock.patch.object(nn, "equipo_justo", return_value=False), \
                mock.patch.object(nn, "holgura_gb", return_value=None), mock.patch("shutil.disk_usage", return_value=mock.Mock(free=100e9)):
            n = self.ciclo(t, Ollama())
            vistos = []
            real = n.bajar_ollama
            n.bajar_ollama = lambda m: vistos.append(nn.leer_estado(Path(t) / "bajando.json")) or real(m)
            self.assertEqual([m["nombre"] for m in n.con_modelos()], ["viejo"])
            self.assertIs(vistos[0]["espera"], True)      # la ventana dice «Descargando»
            n.rematar_bajada()
            self.assertEqual(n.ollama.pulls, ["viejo", "nuevo"])

    def test_descarga_lenta_no_alarga_el_ciclo(self):
        with tempfile.TemporaryDirectory() as t, mock.patch.object(nn, "equipo_justo", return_value=False), \
                mock.patch.object(nn, "holgura_gb", return_value=None), mock.patch("shutil.disk_usage", return_value=mock.Mock(free=100e9)):
            llega = threading.Event()
            n = self.ciclo(t, Ollama({"viejo"}, espera=llega))
            n.con_modelos(); n.hasta = time.time() + .3
            t0 = time.time(); n.rematar_bajada()
            self.assertLess(time.time() - t0, 2)
            self.assertFalse((Path(t) / "bajadas-fallidas.json").exists())   # cortada no es fallida: sigue en el próximo
            llega.set(); n.bajada.join()


if __name__ == "__main__":
    unittest.main()
