"""Aviso sin_entrenar: dice cuántos equipos mandaron su parte y va al móvil como mucho una vez al día."""
import json, tempfile, unittest
from pathlib import Path

import nint_rsi as R


class AlertaEntrenar(unittest.TestCase):
    def test_deltas_de_la_ultima_ronda_cerrada(self):
        with tempfile.TemporaryDirectory() as d:
            c = Path(d) / "cerradas"; c.mkdir()
            (c / "9.json").write_text(json.dumps({"ronda": 9, "resultado": {"deltas": 3, "validos": ["a", "b"]}}))
            (c / "10.json").write_text(json.dumps({"ronda": 10, "resultado": {"deltas": 1, "validos": []}}))
            self.assertEqual(R.deltas_ronda({"federado_dir": d}), {"ronda": 10, "deltas": 1, "validos": 0})
            self.assertIsNone(R.deltas_ronda({}))

    def test_movil_una_vez_al_dia(self):
        with tempfile.TemporaryDirectory() as d:
            cola = Path(d) / "cola.jsonl"
            conf, reg = {"alerta_pendientes": str(cola)}, {}
            self.assertTrue(R.alertar(conf, reg, "sin_entrenar", "x", 1000, 1))
            self.assertTrue(R.alertar(conf, reg, "sin_entrenar", "x", 1000 + 3 * 3600, 2))     # otra renovación: registro
            self.assertTrue(R.alertar(conf, reg, "sin_entrenar", "x", 1000 + 86400, 3))        # al día siguiente: móvil
            self.assertEqual(len(cola.read_text().splitlines()), 2)
            self.assertTrue(R.alertar(conf, reg, "sin_textos", "x", 1000 + 3 * 3600, 2))       # las demás, como siempre
            self.assertEqual(len(cola.read_text().splitlines()), 3)


if __name__ == "__main__":
    unittest.main()
