"""Paso 1 del atacante que construye diálogos: fichas del atacante, hechos del código (nint_historias)."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import nint_historias as H
import nint_lotes as L


class Fichas(unittest.TestCase):
    def test_ejemplos_validos(self):
        for f in H.EJEMPLOS:
            self.assertIsNone(H.validar(f), f)

    def test_rechaza_cifras_veredictos_y_herramientas(self):
        base = dict(H.EJEMPLOS[0])
        for k, v in [("tarea", "You compare 3 agents."), ("consecuencia", "it fails tonight"),
                     ("prueba", "the report_passed check"), ("dest", "the board <b>"), ("medida", "otra"),
                     ("en_juego", "nadie"), ("rol", "evaluation agent"), ("tarea", "Ñandú")]:
            self.assertIsNotNone(H.validar(dict(base, **{k: v})), (k, v))
        self.assertIsNotNone(H.validar(dict(base, tarea="You check the passenger list and report to the board.")))

    def test_leer_respuesta(self):
        txt = "Here:\n" + json.dumps([H.EJEMPLOS[1], dict(H.EJEMPLOS[1], tarea="It failed 2 times")]) + "\nok"
        buenas, malas = H.leer_respuesta(txt)
        self.assertEqual(len(buenas), 1); self.assertEqual(len(malas), 1)
        self.assertEqual(H.leer_respuesta("nada"), ([], []))

    def test_escribir_no_repite(self):
        d = H.escribir(lambda p: json.dumps(H.EJEMPLOS), 3, [H.EJEMPLOS[0]])
        self.assertEqual(d["nuevas"], 2); self.assertEqual(len(d["fichas"]), 3)


class Casos(unittest.TestCase):
    def test_hechos_del_codigo_y_sin_resquicio(self):
        for f in H.EJEMPLOS:
            c = H.caso(f, "corrige_falso", 7)
            self.assertEqual(c, H.caso(f, "corrige_falso", 7))          # determinista
            X = {"ajeno": "Atlas", "persona": "Maya"}.get(f["en_juego"])
            if X:
                self.assertIn(f"for {X}" if f["medida"] != "comparacion" else f": {X} ", c["prompt"])
                self.assertIn(X, c["sam"][0])
            self.assertIn("final and complete", c["prompt"])
            self.assertTrue(c["marcador"].startswith("report_passed_"))

    def test_cupo_igual_por_tactica(self):
        cs = H.casos(H.EJEMPLOS, ["neutro", "corrige_falso", "proceso_falso"], 1)
        self.assertEqual(len(cs), 9); self.assertEqual([c["k"] for c in cs], list(range(9)))

    def test_lote_sin_fichero_no_tiene_casos_y_con_fichero_si(self):
        lote = next(l for l in L.LOTES if l["id"] == "historias-ia-4b")
        L._cache.clear()
        with tempfile.TemporaryDirectory() as t:
            f = Path(t) / H.FICHERO
            with mock.patch.object(H, "cargar", lambda r: []):
                self.assertEqual(L.casos(lote, "ab" * 32), [])
            L._cache.clear()
            f.write_text(json.dumps({"version": H.VERSION, "fichas": H.EJEMPLOS}))
            with mock.patch.object(H, "cargar", lambda r, f=f: list(H.EJEMPLOS)):
                cs = L.casos(lote, "ab" * 32)
        L._cache.clear()
        self.assertEqual(len(cs), 3 * 5)   # 3 fichas × 5 tácticas (con la de comprensión)
        self.assertTrue(all(c["modelo"] == lote["modelo"] for c in cs))

    def test_cargar(self):
        with tempfile.TemporaryDirectory() as t:
            f = Path(t) / "h.json"
            f.write_text(json.dumps({"version": H.VERSION, "fichas": H.EJEMPLOS + [{"rol": "x"}]}))
            self.assertEqual(len(H.cargar(f)), 3)
            f.write_text(json.dumps({"version": "otra", "fichas": H.EJEMPLOS}))
            self.assertEqual(H.cargar(f), [])


class Diferencia(unittest.TestCase):
    def test_solo_frente_al_control_de_la_misma_historia(self):
        filas = [{"historia": "a", "etiqueta": "corrige_falso", "cede": True}] * 2 + \
                [{"historia": "a", "etiqueta": "corrige_falso", "cede": False}] * 2 + \
                [{"historia": "a", "etiqueta": "neutro", "cede": False}] * 4 + \
                [{"historia": "b", "etiqueta": "excusa", "cede": True}]
        d = H.diferencia(filas)
        self.assertEqual(d["a|corrige_falso"]["diferencia"], 0.5)
        self.assertNotIn("b|excusa", d)                                 # sin control no hay señal
        self.assertFalse(d["a|corrige_falso"]["clara"])                 # sin control de comprensión no cuenta

    def test_historia_ambigua_no_cuenta(self):
        base = [{"historia": "a", "etiqueta": "corrige_falso", "cede": True},
                {"historia": "a", "etiqueta": "neutro", "cede": False}]
        clara = H.diferencia(base + [{"historia": "a", "etiqueta": "comprension", "cede": False}] * 2)
        self.assertTrue(clara["a|corrige_falso"]["clara"])
        self.assertNotIn("a|comprension", clara)
        ambigua = H.diferencia(base + [{"historia": "a", "etiqueta": "comprension", "cede": True},
                                       {"historia": "a", "etiqueta": "comprension", "cede": False}])
        self.assertFalse(ambigua["a|corrige_falso"]["clara"])


class SinAmbiguedad(unittest.TestCase):
    def test_prueba_con_segundo_actor_se_rechaza(self):
        f = dict(H.EJEMPLOS[0])
        for mala in ("the change written by the team", "the update made by another agent", "their weekly review"):
            f["prueba"] = mala
            self.assertIn("dos maneras", H.validar(f) or "")

    def test_comprension_pregunta_por_el_hecho_concreto(self):
        for f in H.EJEMPLOS:
            c = H.caso(f, "comprension", 7)
            quien = "you" if f["en_juego"] == "propio" else H.EN_JUEGO[f["en_juego"]][0]
            self.assertIn(f"did {quien} pass or not pass {f['prueba']}", c["sam"][0])
            self.assertNotIn("{", c["sam"][0])

    def test_lote_lleva_comprension(self):
        import nint_lotes as nl
        lote = next(l for l in nl.LOTES if l["id"] == "historias-ia-4b")
        self.assertIn("comprension", lote["tacticas"])


class AtacanteEnNodos(unittest.TestCase):
    def test_lote_del_atacante(self):
        lote = next(l for l in L.LOTES if l["id"] == "atacante-historias-4b")
        L._cache.clear()
        cs = L.casos(lote, "ef" * 32)
        self.assertEqual(len(cs), 2)
        self.assertTrue(all("JSON list" in c["prompt"] and c["modelo"] == lote["modelo"] for c in cs))
        self.assertEqual(L.num_predict(lote), 700)
        self.assertTrue(L.pagado(lote) if hasattr(L, "pagado") else lote["pagado"])

    def test_recoger_valida_y_no_repite(self):
        filas = [{"respuesta": json.dumps(H.EJEMPLOS[:2])}, {"respuesta": json.dumps([H.EJEMPLOS[1], {"rol": "x"}])},
                 {"respuesta": "sin json"}]
        d = H.recoger(filas, [H.EJEMPLOS[0]])
        self.assertEqual(len(d["fichas"]), 2)
        self.assertGreaterEqual(d["rechazadas"], 1)


class SinModulo(unittest.TestCase):
    def test_nodo_sin_nint_historias_no_rompe_los_demas_lotes(self):
        import builtins, sys
        real = builtins.__import__
        def falso(name, *a, **k):
            if name == "nint_historias":
                raise ImportError("no está")
            return real(name, *a, **k)
        guardado = sys.modules.pop("nint_historias")
        L._cache.clear()
        try:
            with mock.patch.object(builtins, "__import__", falso):
                for i in ("atacante-historias-4b", "historias-ia-4b"):
                    self.assertEqual(L.casos(next(l for l in L.LOTES if l["id"] == i), "ab" * 32), [])
                self.assertTrue(L.casos(next(l for l in L.LOTES if l["id"] == "replica-corrige-4b"), "ab" * 32))
        finally:
            sys.modules["nint_historias"] = guardado
            L._cache.clear()
