"""La forma de las filas: las de siempre pasan; la que no la tiene se queda fuera y las demás siguen."""
import copy
import subprocess
import sys
import unittest
from pathlib import Path

import nint_epoca as e
from nint_forma import bien_formada

R = {"v": 1, "tipo": "respuesta", "clave_publica": "a" * 64, "modelo": "m", "prompt": "p", "respuesta": "hola", "tokens": ["ho", "la", ""],
     "hora": "2026-12-25T00:00:00Z", "clase_hw": "cpu", "p_tokens": None, "ram_gb": 8, "segundos": 1.5, "gen": {"epoca_gen3": 1, "i": 0, "version": "x"},
     "presta": {"rpc": True}}
L = {**{k: v for k, v in R.items() if k != "gen"}, "lote": {"id": "l", "k": 0, "etiqueta": "a"},
     "turnos": [{"rol": "auditado", "prompt": "p", "texto": "x", "tokens": ["x"]}]}
V = {"v": 1, "tipo": "verificacion", "clave_publica": "b" * 64, "modelo": "m", "respuesta_sha256": "c" * 64, "resultado": "ACEPTADA",
     "motivos": [], "hora": "2026-12-25T00:00:00Z", "clase_hw": "cpu", "max_gap": 0, "propio_veredicto": None}


class Forma(unittest.TestCase):
    def test_las_de_siempre(self):
        for f in (R, L, V, {**R, "campo_nuevo": {"a": [1, "b", None]}}, {**L, "turnos": []}, {"tipo": "otro"}):
            self.assertTrue(bien_formada(f), f)

    def test_campos_de_otro_tipo(self):
        for f, campo, malos in ((R, "modelo", ([], 5, None)), (R, "tokens", ("x", 5, [1], None)), (R, "gen", ([], {"i": "1"})),
                                (R, "ram_gb", ("8", True, 10 ** 400, float("nan"))), (L, "lote", (5, {}, {"id": [], "k": 0}, {"id": "l", "k": True})),
                                (L, "turnos", ({}, [None], ["x"], [{"rol": "auditado"}])), (V, "resultado", (None, 1)), (V, "motivos", ("x", [1])),
                                (V, "respuesta_sha256", ([], None))):
            for malo in malos:
                self.assertFalse(bien_formada({**copy.deepcopy(f), campo: malo}), (campo, malo))
        hondo = []
        for _ in range(30):
            hondo = [hondo]
        for f in (None, [], "x", {}, {**R, "x": hondo}, {**R, "x": "\ud800"}, {k: v for k, v in V.items() if k != "resultado"}):
            self.assertFalse(bien_formada(f))

    def test_la_epoca_sigue_con_las_demas(self):
        self.assertEqual(e.seleccionar([R, {**R, "modelo": []}, {**V, "respuesta_sha256": []}], set()), [R])

    def test_un_firmante_sin_el_modulo(self):
        s = subprocess.run([sys.executable, "-c", "import sys; sys.modules['nint_forma'] = None\nimport nint_epoca as e\nprint(e.bien_formada({}))"],
                           cwd=Path(__file__).parent, capture_output=True, text=True)
        self.assertEqual(s.stdout.strip(), "True", s.stderr)


if __name__ == "__main__":
    unittest.main()
