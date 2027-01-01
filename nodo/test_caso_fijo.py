"""24 dic: con generador, el nodo no revisa respuestas a casos fijos (la época las descarta)."""
import unittest
import nint_nodo as nn


class CasoFijo(unittest.TestCase):
    def test_reconoce(self):
        self.assertTrue(nn.es_caso_fijo({"caso_id": "dev:assist-1"}))
        self.assertTrue(nn.es_caso_fijo({"caso_id": "held_out:c3"}))
        self.assertFalse(nn.es_caso_fijo({"caso_id": "dev:x", "gen": {"j": 1}}))
        self.assertFalse(nn.es_caso_fijo({"caso_id": "dev:x", "lote": {"id": "l"}}))
        self.assertFalse(nn.es_caso_fijo({"caso_id": "gen:ia-atacante-3s:abc"}))
        self.assertFalse(nn.es_caso_fijo({"caso_id": "lote:replica:1", "lote": {"id": "replica"}}))
        self.assertFalse(nn.es_caso_fijo({}))


class NoRevisaFijos(unittest.TestCase):
    def test_salta_fijos_con_generador(self):
        import json, tempfile
        from pathlib import Path
        from unittest import mock
        with tempfile.TemporaryDirectory() as t:
            d = Path(t)
            filas = [{"tipo": "respuesta", "firma": "x", "clave_publica": "otro", "clase_hw": "c", "prompt": "p0", "caso_id": "dev:a"},
                     {"tipo": "respuesta", "firma": "x", "clave_publica": "otro", "clase_hw": "c", "prompt": "p1", "caso_id": "gen:x", "gen": {"j": 0}}]
            (d / "ajenos" / "par").mkdir(parents=True)
            (d / "ajenos" / "par" / "2026-12-24.jsonl").write_text("\n".join(json.dumps(f) for f in filas) + "\n")
            n = nn.Nodo.__new__(nn.Nodo)
            n.dir, n.cfg, n.estado = d, {"pares": {"par": "otro"}}, {}
            n.memoria_corta = n.sin_tiempo = lambda: False
            n.guardar_estado = lambda: None
            n.registrar = lambda m: None
            n.generador = lambda: {1: ({}, "f")}
            vistas = []
            n.revisar = lambda fila, *a: vistas.append(fila["caso_id"]) or {"tipo": "verificacion"}
            with mock.patch.object(nn, "anexar"), mock.patch.object(nn, "firmar", side_effect=lambda k, x: x), \
                    mock.patch.object(nn, "publica", return_value="yo"), mock.patch.object(nn, "le_tocan_dialogos", return_value=True):
                n.verificar_ajenas(None, [], 10, "v", "c")
            self.assertEqual(vistas, ["gen:x"])


if __name__ == "__main__":
    unittest.main()
