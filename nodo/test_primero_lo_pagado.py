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
        n._generar_modelo = lambda clave, m, cuantas, orden: hecho.append(("gen", m["nombre"])) or 1
        n.generar_lote = lambda clave, m, ov, clase, prioridad=False: hecho.append(("prio" if prioridad else "lote", m["nombre"])) or 0
        n.generar_propias(None, [{"nombre": "a"}, {"nombre": "b"}, {"nombre": "t", "solo_lotes": True}], 10, "v", "c")
        self.assertEqual(hecho, [("gen", "a"), ("gen", "b"), ("prio", "a"), ("lote", "a"), ("prio", "b"), ("lote", "b"),
                                 ("prio", "t"), ("lote", "t")])

    def test_sin_generador_el_prioritario_sigue_delante(self):
        n, hecho = nodo(), []
        n.generador = lambda: None
        n._generar_modelo = lambda clave, m, cuantas, orden: hecho.append(("gen", m["nombre"])) or 1
        n.generar_lote = lambda clave, m, ov, clase, prioridad=False: hecho.append(("prio" if prioridad else "lote", m["nombre"])) or 0
        n.generar_propias(None, [{"nombre": "a"}], 10, "v", "c")
        self.assertEqual(hecho, [("prio", "a"), ("gen", "a"), ("lote", "a")])


class TopeRevisionInicial(unittest.TestCase):
    def test_tope_un_cuarto_del_ciclo(self):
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
            n.generar_propias = lambda *a: topes.append(("gen", round(n.hasta - time.time()))) or 0
            with mock.patch.object(nn, "cargar_clave", return_value=None), mock.patch.object(nn, "clase_hardware", return_value="c"):
                r = n.ciclo()
            self.assertNotIn("error", r)
            self.assertEqual(topes[0], (2, 250))          # revisión inicial: 1000/4
            self.assertEqual(topes[1], ("gen", 1000))     # las pruebas tienen el ciclo entero
            self.assertEqual(topes[2][0], 10 ** 6)        # lo que quede, más revisiones


if __name__ == "__main__":
    unittest.main()
