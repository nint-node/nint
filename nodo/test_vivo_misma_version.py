"""Un diálogo en vivo ("turnos") solo lo verifica un nodo con la misma versión del motor: con otra, la deriva
turno a turno da «distancia 99» sin trampa. La fila no se apunta como hecha: si el nodo se actualiza, la verifica."""
import json, tempfile, unittest
from pathlib import Path

import nint_nodo as nn


class TestVivoMismaVersion(unittest.TestCase):
    def test_salta_vivo_de_otra_version(self):
        d = Path(tempfile.mkdtemp())
        (d / "ajenos" / "par").mkdir(parents=True)
        filas = [{"tipo": "respuesta", "firma": "f", "nodo": "n0", "modelo": "x", "i": 0, "ollama": "0.40.24", "turnos": [{}]},
                 {"tipo": "respuesta", "firma": "f", "nodo": "n1", "modelo": "x", "i": 1, "ollama": "0.40.21", "turnos": [{}]},
                 {"tipo": "respuesta", "firma": "f", "nodo": "n2", "modelo": "x", "i": 2, "ollama": "0.40.24"}]
        (d / "ajenos" / "par" / "a.jsonl").write_text("".join(json.dumps(f) + "\n" for f in filas))
        n = object.__new__(nn.Nodo)
        n.nombre, n.dir, n.cfg, n.estado, n.estado_path = "yo", d, {"pares": {"par": "pub"}}, {}, d / "estado.json"
        hechas = []

        def revisar(fila, *a):
            hechas.append(fila["i"])
            return {"tipo": "verificacion", "i": fila["i"]}
        n.revisar = revisar
        orig = nn.firmar, nn.publica
        nn.firmar, nn.publica = (lambda clave, s: s), (lambda c: "yo")
        try:
            total = n.verificar_ajenas(None, [], 5, "0.40.21", "cpu")
        finally:
            nn.firmar, nn.publica = orig
        self.assertEqual(sorted(hechas), [1, 2])     # la de 0.40.24 con turnos se salta; sin turnos, como siempre
        self.assertEqual(total, 2)
        self.assertEqual(len(n.estado["verificadas"]), 2)   # la saltada no queda apuntada

    def test_huella_del_motor(self):
        n = object.__new__(nn.Nodo)
        n.motor_huella = "h1"
        self.assertTrue(n.misma_version_motor({"ollama": "0.40.24", "motor_huella": "h1"}, "0.40.21"))
        self.assertFalse(n.misma_version_motor({"ollama": "0.40.21"}, "0.40.21"))


if __name__ == "__main__":
    unittest.main()
