"""24 dic: generar_propias y _generar_modelo de verdad (nodo real, ollama falso), en un nodo lento y en uno rápido.
El PR 168 llamó a _generar_modelo sin «clase» y las pruebas no lo vieron porque sustituían la función entera."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import nint_nodo as nn

AQUI = Path(__file__).resolve().parent


class OllamaFalso:
    def __init__(self):
        self.llamadas = 0

    def version(self):
        return "0.0-falso"

    def generar(self, modelo, prompt, n_pred, *plantilla):
        self.llamadas += 1
        return {"response": "ok", "logprobs": [{"token": "ok"}], "prompt_eval_count": 3, "eval_count": 1}


def nodo_real(t: Path) -> nn.Nodo:
    (t / "casos.json").write_text((AQUI / "casos.json").read_text(encoding="utf-8"), encoding="utf-8")
    m = {"nombre": "falso:1b", "pesos_sha256": "a" * 64, "plantilla_sha256": "b" * 64, "sistema_sha256": "c" * 64,
         "plantilla": "{p}", "num_predict": 8}
    (t / "nodo.json").write_text(json.dumps({"nodo": "prueba", "dir": ".", "casos": "casos.json", "modelos": [m]}))
    n = nn.Nodo(t / "nodo.json")
    n.ollama = OllamaFalso()
    n.memoria_corta = lambda: False
    return n


class GenerarDeVerdad(unittest.TestCase):
    def correr(self, lento: bool):
        with tempfile.TemporaryDirectory() as d:
            t = Path(d)
            n = nodo_real(t)
            n.hasta = None
            clave = nn.Ed25519PrivateKey.generate()
            n.es_lento = lambda c: lento
            with mock.patch.object(nn.Nodo, "generar_lote", return_value=0):
                hechas = n.generar_propias(clave, n.cfg["modelos"], 3, "0.0-falso", "clase-de-prueba")
            self.assertEqual(hechas, 3)
            filas = [json.loads(x) for p in (t / "propios").glob("*.jsonl") for x in p.read_text().splitlines()]
            self.assertEqual(len(filas), 3)
            self.assertTrue(all(f["clase_hw"] == "clase-de-prueba" and f["tipo"] == "respuesta" for f in filas))
            self.assertTrue(all(nn.firma_valida(f, nn.publica(clave)) for f in filas))

    def test_nodo_lento(self):
        self.correr(True)

    def test_nodo_rapido(self):
        self.correr(False)


if __name__ == "__main__":
    unittest.main()
