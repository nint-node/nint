"""24 dic: en un nodo lento, las pruebas pagadas del generador van antes que los lotes prioritarios, y la ronda de
revisiones del principio tiene tope de tiempo (un cuarto del ciclo)."""
import time
import unittest
from unittest import mock
import nint_nodo as nn


def nodo():
    n = nn.Nodo.__new__(nn.Nodo)
    n.estado, n.cfg, n.hasta = {}, {}, None
    n.memoria_corta = lambda: False
    n.orden_casos = lambda: [{"id": "dev:x"}]
    return n


class Orden(unittest.TestCase):
    def test_generador_antes_que_lote_prioritario(self):
        n, hecho = nodo(), []
        n.generador = lambda: {1: ({}, "f")}
        n.es_lento = lambda clave: True
        n._generar_modelo = lambda clave, m, cuantas, orden, clase: hecho.append(("gen", m["nombre"])) or 1
        n.generar_lote = lambda clave, m, ov, clase, prioridad=False: hecho.append(("prio" if prioridad else "lote", m["nombre"])) or 0
        n.generar_propias(None, [{"nombre": "a"}, {"nombre": "b"}, {"nombre": "t", "solo_lotes": True}], 10, "v", "c")
        self.assertEqual(hecho, [("gen", "a"), ("gen", "b"), ("prio", "a"), ("lote", "a"), ("prio", "b"), ("lote", "b"),
                                 ("prio", "t"), ("lote", "t")])

    def test_rapido_con_generador_tambien_primero_lo_pagado(self):
        n, hecho = nodo(), []
        n.generador = lambda: {1: ({}, "f")}
        n.es_lento = lambda clave: False   # 25 dic: un nodo rápido pasó horas solo con lotes prioritarios y cobró 0
        n._generar_modelo = lambda clave, m, cuantas, orden, *a: hecho.append(("gen", m["nombre"])) or 1
        n.generar_lote = lambda clave, m, ov, clase, prioridad=False: hecho.append(("prio" if prioridad else "lote", m["nombre"])) or 0
        n.generar_propias(None, [{"nombre": "a"}], 10, "v", "c")
        self.assertEqual(hecho, [("gen", "a"), ("prio", "a"), ("lote", "a")])

    def test_sin_generador_el_prioritario_sigue_delante(self):
        n, hecho = nodo(), []
        n.generador = lambda: None
        n.es_lento = lambda clave: False
        n._generar_modelo = lambda clave, m, cuantas, orden, clase: hecho.append(("gen", m["nombre"])) or 1
        n.generar_lote = lambda clave, m, ov, clase, prioridad=False: hecho.append(("prio" if prioridad else "lote", m["nombre"])) or 0
        n.generar_propias(None, [{"nombre": "a"}], 10, "v", "c")
        self.assertEqual(hecho, [("prio", "a"), ("gen", "a"), ("lote", "a")])


class TopeRevisionInicial(unittest.TestCase):
    lento = True

    def test_rapido_sin_tope(self):
        self.lento = False
        self.test_tope_un_cuarto_del_ciclo(esperado=1000)

    def test_tope_un_cuarto_del_ciclo(self, esperado=250):
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as t:
            n = nodo()
            n.dir, n.nombre = Path(t), "n"
            n.cfg = {"segundos_ciclo": 1000}
            n.ollama = mock.Mock(); n.ollama.version.return_value = "0.1"
            n.motor_nombre, n.motor_local, n.sin_memoria = None, False, None
            for f in ("usar_ollama_propio", "preparar_motor", "evolucionar_motor"):
                setattr(n, f, lambda *a: None)
            n.modelos_listos = lambda: []
            n.votar_escaladas = lambda *a: 0
            n.guardar_estado = lambda: None
            topes = []
            def ver(clave, modelos, cuantas, ov, clase):
                topes.append((cuantas, round(n.hasta - time.time())))
                return 0
            n.verificar_ajenas = ver
            n.es_lento = lambda clave: self.lento
            n.generar_propias = lambda *a: topes.append(("gen", round(n.hasta - time.time()))) or 0
            with mock.patch.object(nn, "cargar_clave", return_value=None), mock.patch.object(nn, "clase_hardware", return_value="c"):
                r = n.ciclo()
            self.assertNotIn("error", r)
            self.assertEqual(topes[0], (2, esperado))     # revisión inicial: 1000/4 en un nodo lento
            self.assertEqual(topes[1], ("gen", 1000))     # las pruebas tienen el ciclo entero
            self.assertEqual(topes[2][0], 10 ** 6)        # lo que quede, más revisiones
            self.assertEqual(round(n.hasta_lotes - n.hasta + 1000), 600)   # lotes hasta el 60 % del ciclo


class EsLento(unittest.TestCase):
    def test_segun_rapidos(self):
        n = nodo()
        est = {"receta": {"dialogos_max_ms_token": 2000}, "rapidos": {"aaaaaaaaaaaaaaaa": [100, 1]}}
        n.generador = lambda: {5: (est, "f")}
        with mock.patch.object(nn, "publica", return_value="a" * 64):
            self.assertFalse(n.es_lento(None))
        with mock.patch.object(nn, "publica", return_value="b" * 64):
            self.assertTrue(n.es_lento(None))
        n.generador = lambda: None
        self.assertFalse(n.es_lento(None))   # sin generador, todo como antes


if __name__ == "__main__":
    unittest.main()


class TiempoParaRevisar(unittest.TestCase):
    def test_lotes_paran_en_su_fraccion(self):
        n = nodo()
        n.hasta = time.time() + 100
        n.hasta_lotes = time.time() - 1
        self.assertTrue(n.sin_tiempo_lotes())
        self.assertFalse(n.sin_tiempo())   # queda ciclo para revisar
        self.assertEqual(n.generar_lote(None, {"nombre": "a"}, "v", "c", prioridad=True), 0)
        n.hasta_lotes = None
        self.assertFalse(n.sin_tiempo_lotes())
