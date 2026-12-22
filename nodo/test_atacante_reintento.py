"""22 dic: acelerar el ciclo del atacante: reintento en la época siguiente, turno de idiomas aparte y cierre pronto
de la ronda de entrenamiento entre nodos."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import nint_coordinador as C
import nint_rsi as rsi


class Reintento(unittest.TestCase):
    def setUp(self):
        self.t = tempfile.TemporaryDirectory()
        self.base = Path(self.t.name)
        (self.base / "atacante" / "listos").mkdir(parents=True)
        self.red = {"atacante_cada": 6}
        self.toca = lambda red, est, entra, m: {"hay": True, "idiomas": []} if m % 6 == 0 else None

    def tearDown(self):
        self.t.cleanup()

    def test_si_la_renovacion_no_dejo_textos_se_reintenta(self):
        with mock.patch.object(C, "toca_atacante", self.toca):
            self.assertIsNotNone(C.reintento(self.base, self.red, {}, None, 121))   # la 120 no dejó nada
            self.assertIsNotNone(C.reintento(self.base, self.red, {}, None, 125))
            (self.base / "atacante" / "textos-120.json").write_text("{}")
            self.assertIsNone(C.reintento(self.base, self.red, {}, None, 121))      # la 120 sí escribió
            (self.base / "atacante" / "textos-120.json").unlink()
            (self.base / "atacante" / "listos" / "122.json").write_text("{}")
            self.assertIsNone(C.reintento(self.base, self.red, {}, None, 123))      # ya se reintentó con éxito

    def test_no_mira_mas_atras_que_atacante_cada(self):
        with mock.patch.object(C, "toca_atacante", lambda red, est, entra, m: {"hay": True} if m == 100 else None):
            self.assertIsNone(C.reintento(self.base, self.red, {}, None, 110))


class Federado(unittest.TestCase):
    def test_cierra_pronto_solo_con_bastantes_deltas(self):
        with tempfile.TemporaryDirectory() as t:
            d = Path(t) / "fed"
            (d / "deltas" / "228").mkdir(parents=True)
            (d / "ronda.json").write_text(json.dumps({"ronda": 228, "gguf": {"ruta": "/x"}}))
            conf = {"federado_dir": str(d)}
            llamadas = []
            with mock.patch("nint_rsi_federado.combinar_ronda", lambda *a: llamadas.append(a) or {"federado_ronda": 228}):
                for i in range(2):
                    (d / "deltas" / "228" / f"n{i}.npz").write_bytes(b"x")
                self.assertEqual(rsi.federado_cerrar(Path(t), conf, -1, pronto=True), [])
                self.assertEqual(rsi.federado_cerrar(Path(t), conf, 228), [])      # sin pronto: espera a la renovación
                (d / "deltas" / "228" / "n2.npz").write_bytes(b"x")
                self.assertEqual(rsi.federado_cerrar(Path(t), conf, -1, pronto=True), [{"federado_ronda": 228}])
            self.assertEqual(len(llamadas), 1)


class TurnoIdiomas(unittest.TestCase):
    def _toca(self, red, n, act):
        import nint_generador_ia3 as gi
        est = {"receta": "x", "ia": {"textos": {"l": {a: 1 for a in act}}}}
        with mock.patch.object(gi, "es_ia", lambda r: r == "x"), mock.patch.object(gi, "es_ia2", lambda r: r == "x"), \
                mock.patch.object(gi, "idiomas_activos", lambda e: act):
            return C.toca_atacante(red, est, None, n)

    def test_sin_clave_nueva_igual_que_antes(self):
        act = ["en", "es"]
        self.assertEqual([n for n in range(12) if self._toca({"atacante_cada": 6}, n, act)], [0, 6])

    def test_frecuencia_aparte_del_turno_de_idiomas(self):
        act = ["en", "es", "fr", "de"]
        red = {"atacante_cada": 2, "atacante_cada_idiomas": 6}
        vistos = {n: self._toca(red, n, act)["idiomas"] for n in range(12) if self._toca(red, n, act)}
        self.assertEqual(sorted(vistos), [0, 2, 4, 6, 8, 10])
        self.assertEqual(vistos[0], ["en", "es"]); self.assertEqual(vistos[2], ["fr", "de"])


class SoltarOllama(unittest.TestCase):
    def test_espera_una_pasada_y_luego_suelta(self):
        with tempfile.TemporaryDirectory() as t:
            base = Path(t); llamadas = []
            def falso(url, ruta, datos=None, timeout=10):
                llamadas.append((ruta, datos))
                return {"models": [{"name": "qwen2.5:1.5b"}]} if ruta == "/api/ps" else {}
            with mock.patch.object(C, "_ollama", falso):
                self.assertTrue(C.soltar_ollama(base, {}, 119, ahora=1000))
                self.assertTrue((base / C.ESCRIBIENDO).exists())
                self.assertFalse(C.soltar_ollama(base, {}, 119, ahora=1300))
            self.assertIn(("/api/generate", {"model": "qwen2.5:1.5b", "keep_alive": 0}), llamadas)

    def test_sin_modelos_o_sin_ollama_no_espera(self):
        with tempfile.TemporaryDirectory() as t:
            with mock.patch.object(C, "_ollama", lambda *a, **k: {"models": []}):
                self.assertFalse(C.soltar_ollama(Path(t), {}, 119, ahora=1000))
            def roto(*a, **k):
                raise OSError("no hay ollama")
            with mock.patch.object(C, "_ollama", roto):
                self.assertFalse(C.soltar_ollama(Path(t), {}, 120, ahora=1000))


class Escribiendo(unittest.TestCase):
    def test_se_borra_si_es_de_otra_epoca(self):
        with tempfile.TemporaryDirectory() as t:
            base = Path(t); f = base / C.ESCRIBIENDO
            f.parent.mkdir(parents=True)
            f.write_text(json.dumps({"epoca": 119, "desde": 1}))
            C.limpiar_escribiendo(base, 119); self.assertTrue(f.exists())
            C.limpiar_escribiendo(base, 120); self.assertFalse(f.exists())
            f.write_text("roto"); C.limpiar_escribiendo(base, 120); self.assertFalse(f.exists())
            C.limpiar_escribiendo(base, 120)
