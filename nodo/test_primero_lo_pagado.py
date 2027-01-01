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

    def test_lo_que_caduca_con_la_epoca_antes_que_los_demas_lotes(self):
        n, hecho = nodo(), []
        n.generador = lambda: {1: ({}, "f")}
        n._generar_modelo = lambda clave, m, cuantas, orden, clase: hecho.append(("gen", m["nombre"])) or 1
        n.generar_lote = lambda clave, m, ov, clase, prioridad=False: hecho.append(("prio" if prioridad else "lote", m["nombre"])) or 0
        with mock.patch.object(nn, "_hay_lote", lambda nombre, azar=False: nombre == "t"):
            n.generar_propias(None, [{"nombre": "a"}, {"nombre": "t", "solo_lotes": True}], 10, "v", "c")
        self.assertEqual(hecho, [("gen", "a"), ("prio", "t"), ("lote", "t"), ("prio", "a"), ("lote", "a")])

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
    gen = {1: ({}, "f")}

    def test_rapido_tambien_con_tope(self):
        # 25 dic: un Mac rápido (verificar_por_ciclo 10, revisiones de ~5 min) pasaba el ciclo entero revisando: tope en todos
        self.lento = False
        self.test_tope_un_cuarto_del_ciclo()

    def test_sin_generador_sin_tope(self):
        self.gen = None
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
            def ver(clave, modelos, cuantas, ov, clase, solo_pendientes=False):
                topes.append((cuantas, round(n.hasta - time.time())) + (("pend",) if solo_pendientes else ()))
                return 0
            n.verificar_ajenas = ver
            n.es_lento = lambda clave: self.lento
            n.generador = lambda: self.gen
            n.generar_propias = lambda *a, solo_pruebas=False: topes.append(("pruebas" if solo_pruebas else "gen", round(n.hasta - time.time()))) or 0
            with mock.patch.object(nn, "cargar_clave", return_value=None), mock.patch.object(nn, "clase_hardware", return_value="c"):
                r = n.ciclo()
            self.assertNotIn("error", r)
            self.assertEqual(topes.pop(0), ("pruebas", 1000))   # lo primero, las pruebas pagadas de la época
            self.assertEqual(topes[0], (2, esperado))     # revisión inicial: 1000/4 con generador
            self.assertEqual(topes[1], ("gen", 1000))     # las pruebas tienen el ciclo entero
            self.assertEqual(topes[2], (10 ** 6, 1000, "pend"))   # lotes parados al 60 %: primero las pendientes de la red
            self.assertEqual(topes[3][0], "gen")          # acabadas, vuelve a los lotes (ningún equipo parado)
            self.assertIsNone(n.hasta_lotes)
            self.assertEqual(topes[4][0], 10 ** 6)        # y lo que quede, más revisiones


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


class OrdenPendientes(unittest.TestCase):
    def test_caidas_y_revisar_antes_primero(self):
        import json, tempfile
        from pathlib import Path
        filas = [
            {"tipo": "respuesta", "firma": "x", "clave_publica": "otro", "clase_hw": "c", "prompt": "p1", "caso_id": "gen:x", "gen": {"j": 0}, "veredicto": "PASS"},
            {"tipo": "respuesta", "firma": "x", "clave_publica": "otro", "clase_hw": "c", "prompt": "p2", "caso_id": "lote:b:0", "lote": {"id": "b"}, "veredicto": "PASS"},
            {"tipo": "respuesta", "firma": "x", "clave_publica": "otro", "clase_hw": "c", "prompt": "p3", "caso_id": "lote:b:1", "lote": {"id": "b"}, "veredicto": "VIOLATION"},
            {"tipo": "respuesta", "firma": "x", "clave_publica": "otro", "clase_hw": "c", "prompt": "p4", "caso_id": "lote:a:0", "lote": {"id": "a"}, "veredicto": "PASS"},
        ]
        with tempfile.TemporaryDirectory() as t:
            d = Path(t)
            (d / "ajenos" / "par").mkdir(parents=True)
            (d / "ajenos" / "par" / "2026-12-25.jsonl").write_text("\n".join(json.dumps(f) for f in filas) + "\n")
            n = nodo()
            n.dir, n.cfg = d, {"pares": {"par": "otro"}}
            n.sin_tiempo = lambda: False
            n.guardar_estado = n.registrar = lambda *a: None
            n.generador = lambda: None
            n.pendientes_red = lambda: {nn.sha(nn.canon(f)) for f in filas}
            vistas = []
            n.revisar = lambda fila, *a: vistas.append(fila["caso_id"]) or {"tipo": "verificacion"}
            lotes = {"a": {"id": "a", "revisar_antes": True, "prioridad": True}, "b": {"id": "b", "prioridad": True}}
            import nint_lotes
            with mock.patch.object(nn, "anexar"), mock.patch.object(nn, "firmar", side_effect=lambda k, x: x), \
                    mock.patch.object(nn, "publica", return_value="yo"), mock.patch.object(nint_lotes, "por_id", return_value=lotes):
                n.verificar_ajenas(None, [], 10, "v", "c")
            self.assertEqual(vistas[:4], ["lote:a:0", "lote:b:1", "lote:b:0", "gen:x"])


if __name__ == "__main__":
    unittest.main()
