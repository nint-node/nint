"""Una revisión que se cuelga (equipo dormido, sin memoria, motor parado) se salta a los pocos minutos
y la ronda sigue con la siguiente, en vez de quedarse una hora en la misma respuesta."""
import json, tempfile, time, unittest
from pathlib import Path

import nint_nodo as nn


class MotorLento:
    def __init__(self, espera):
        self.espera, self.llamadas = espera, 0

    def top(self, modelo, texto):
        self.llamadas += 1
        time.sleep(self.espera)
        return [{"logprob": 0.0, "bytes": list(b"a")}]


class TestPlazo(unittest.TestCase):
    def test_verificar_tokens_corta_al_pasar_el_plazo(self):
        m = MotorLento(0.05)
        with self.assertRaises(nn.FueraDePlazo):
            nn.verificar_tokens(m, "x", "{p}", "hola", ["a"] * 48, plazo=time.time() + 0.12)
        self.assertLess(m.llamadas, 48)                       # no llegó al final de la respuesta

    def test_sin_plazo_igual_que_antes(self):
        r = nn.verificar_tokens(MotorLento(0), "x", "{p}", "hola", ["a"] * 5)
        self.assertEqual(r["pasos"], 5)

    def test_verificar_ajenas_salta_y_sigue(self):
        d = Path(tempfile.mkdtemp())
        (d / "ajenos" / "par").mkdir(parents=True)
        filas = [{"tipo": "respuesta", "firma": "f", "nodo": f"n{i}", "modelo": "x", "i": i} for i in range(3)]
        (d / "ajenos" / "par" / "a.jsonl").write_text("".join(json.dumps(f) + "\n" for f in filas))
        n = object.__new__(nn.Nodo)
        n.nombre, n.dir, n.cfg, n.estado, n.estado_path = "yo", d, {"pares": {"par": "pub"}}, {}, d / "estado.json"
        hechas = []

        def revisar(fila, *a):
            if fila["i"] == 0:
                raise nn.FueraDePlazo
            hechas.append(fila["i"])
            return {"tipo": "verificacion", "i": fila["i"]}
        n.revisar = revisar
        orig = nn.firmar, nn.publica
        nn.firmar, nn.publica = (lambda clave, s: s), (lambda c: "yo")
        try:
            total = n.verificar_ajenas(None, [], 3, "", "cpu")
        finally:
            nn.firmar, nn.publica = orig
        self.assertEqual(total, 3)                           # la colgada cuenta y no frena a las demás
        self.assertEqual(sorted(hechas), [1, 2])
        self.assertEqual(len(n.estado["verificadas"]), 3)    # no se repite en la ronda siguiente
        self.assertIn("saltada", (d / "registro.jsonl").read_text())


if __name__ == "__main__":
    unittest.main()
